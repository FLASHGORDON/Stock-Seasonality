"""One filed document -> plain text in passages, each with the section it stands in.

A passage is what the model is given as a source, so it has to make sense on its own: tables keep their column headings
when they're split, and carry "(in millions)" from wherever the filing said it. Insider forms (3, 4, 5, 144) are XML with
numbers in fields, so rules turn those into a sentence.
"""
from __future__ import annotations

import re
from collections import defaultdict

from lxml import etree, html

PASSAGE = 1500         # characters; about 350 tokens, so eight fit in the model's context with room to answer
SKIP = {"script", "style", "head", "title", "ix:header", "noscript"}
INLINE = {"a", "abbr", "b", "big", "cite", "em", "font", "i", "ins", "label", "s", "small", "span", "strong", "sub", "sup", "u", "acronym"}

_ITEM = re.compile(r"^(?:part\s+[iv]+\W{0,4})?item\s*\d{1,2}(?:\.\d\d|[a-k])?\b", re.I)
_CONTENTS = re.compile(r"^(?:part\s+[iv]+|item\s*\d)", re.I)
_UNIT = re.compile(r"\bin (?:thousands|millions|billions)\b", re.I)
_JUNK = re.compile(r"^(?:\d{1,4}|table of contents|page \d+(?: of \d+)?|[-–—_*•\s]*)$", re.I)
_NUMBER = re.compile(r"^[($€£-]*\s*\d[\d,.]*\s*[)%]*$")
_YEAR = re.compile(r"^(?:19|20)\d\d$")
_LABEL = re.compile(r"^(?:(?:EX-[\d.]+|\d+-[KQF](?:/A)?|CORRESP|\S+\.(?:htm|html|txt))\s*)+$", re.I)
_HIDDEN = re.compile(r"display\s*:\s*none", re.I)


def _squash(text: str) -> str:
    return " ".join(text.replace("\u200b", "").split())


# ---------------------------------------------------------------- HTML -> blocks
def _row(tr) -> list[str]:
    """A table row's cells. Filings put "$", ")" and "%" in cells of their own; they're joined to their number."""
    out: list[str] = []
    for td in tr:
        if not isinstance(td.tag, str) or td.tag not in ("td", "th"):
            continue
        text = _squash(" ".join(td.itertext()))
        if not text:
            continue
        if out and (re.fullmatch(r"[)%]+|\)\s*%", text) or re.fullmatch(r"[-–(]?\s*[$€£]\s*\(?|\(", out[-1])):
            out[-1] += text
        else:
            out.append(text)
    return [re.sub(r"(?<=[$€£(])\s+(?=[\d(])|(?<=\d)\s+(?=[)%])", "", c) for c in out]


def blocks(doc: bytes) -> list[tuple[str, object]]:
    """[("text", str) | ("table", [[cell, ...], ...])] in reading order."""
    root = html.fromstring(doc, parser=html.HTMLParser(encoding=None if b"charset" in doc[:3000].lower() or b"encoding=" in doc[:200] else "utf-8",
                                                       huge_tree=True, remove_comments=True, remove_pis=True))
    out: list[tuple[str, object]] = []
    line: list[str] = []

    def flush():
        text = _squash("".join(line))
        line.clear()
        if text and not _JUNK.match(text):
            out.append(("text", text))

    walk = etree.iterwalk(root, events=("start", "end"))
    skipping = None
    for event, el in walk:
        tag = el.tag if isinstance(el.tag, str) else ""
        if event == "start":
            if skipping is not None:
                continue
            if tag in SKIP or _HIDDEN.search(el.get("style") or ""):
                skipping = el
                walk.skip_subtree()
                continue
            if tag == "table" and el.find(".//table") is None:
                flush()
                rows = [r for r in (_row(tr) for tr in el.iter("tr")) if r]
                if sum(bool(_NUMBER.match(c)) for r in rows for c in r[1:]) >= 2:
                    out.append(("table", rows))
                else:           # laid out as a table, but it's text: a bullet and its sentence, a heading, a signature
                    out.extend(("text", t) for t in (" ".join(r) for r in rows) if not _JUNK.match(t))
                skipping = el
                walk.skip_subtree()
                continue
            if tag not in INLINE and not tag.startswith("ix:"):
                flush()
            if el.text:
                line.append(el.text)
        else:
            if skipping is el:
                skipping = None
            elif skipping is not None:
                continue
            elif tag not in INLINE and not tag.startswith("ix:"):
                flush()
            if el.tail:
                line.append(el.tail)
    flush()
    while out and out[0][0] == "text" and _LABEL.match(out[0][1]):      # "EX-99.1 pressrelease.htm EX-99.1": SEC's own label
        out.pop(0)
    return out


# ---------------------------------------------------------------- blocks -> passages
def _heading(text: str) -> bool:
    return len(text) < 120 and not re.search(r"[.;,:]$", text)


def _sentences(text: str, limit: int) -> list[str]:
    """Cut a long paragraph at sentence ends into pieces of up to `limit` characters."""
    out, now = [], ""
    for s in re.split(r"(?<=[.;!?])\s+", text):
        while len(s) > limit:       # no sentence end in sight
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if now:
                out.append(now)
                now = ""
            out.append(s[:cut])
            s = s[cut:].strip()
        if now and len(now) + len(s) >= limit:
            out.append(now)
            now = s
        else:
            now = f"{now} {s}".strip()
    return out + [now] if now else out


def _tables(rows: list[list[str]], limit: int) -> list[str]:
    """A table as lines of "label | value | value", in pieces that each start with its column headings."""
    lines = [" | ".join(r) for r in rows]
    head = 0
    while head < min(4, len(rows) - 1) and not any(_NUMBER.match(c) and not _YEAR.match(c) for c in rows[head][1:]):
        head += 1
    top = "\n".join(lines[:head])
    top = top if len(top) < limit // 3 else ""
    body = [piece for x in lines[head if top else 0:] for piece in _sentences(x, limit - len(top) - 1)]
    out, now = [], []
    for x in body:
        if now and len(top) + sum(len(y) + 1 for y in now) + len(x) > limit:
            out.append("\n".join([top, *now] if top else now))
            now = []
        now.append(x)
    return out + ["\n".join([top, *now] if top else now)] if now else out or ([top] if top else [])


def passages(doc: bytes, section: str = "", cover: bool = False, event: bool = False) -> list[tuple[str, str]]:
    """[(section, text)] for one document. Item headings ("Item 2. Management's Discussion...") start a new section.
    `cover`: what comes before the first item is a cover page, to leave out. `event`: an 8-K, which ends at its signature."""
    out: list[tuple[str, str]] = []
    now: list[str] = []
    unit, items = "", False

    def size() -> int:
        return sum(len(x) + 1 for x in now)

    def flush(keep: bool = False):
        """Store what's gathered. `keep`: a heading at the end belongs to what comes next."""
        carry = []
        while keep and len(now) > 1 and len(carry) < 2 and _heading(now[-1]) and "\n" not in now[-1]:
            carry.insert(0, now.pop())
        text = "\n".join(now)
        if len(text) > 40:
            out.append((section, text))
        now[:] = carry

    for kind, block in blocks(doc):
        if kind == "table":
            rows = block
            if sum(bool(_CONTENTS.match(r[0])) for r in rows) >= 4:      # the table of contents
                continue
            said = next((m[0] for r in rows[:4] for c in r if (m := _UNIT.search(c))), None)
            unit = said or unit
            pieces = _tables(rows, PASSAGE - 40)
            for n, piece in enumerate(pieces):
                if unit and not _UNIT.search(piece):
                    piece = f"({unit})\n{piece}"
                if now and size() + len(piece) > PASSAGE:
                    flush(keep=n == 0)
                now.append(piece)
            continue
        if _ITEM.match(block) and len(block) < 250:
            if cover and not items:
                out.clear()
                now.clear()
            flush()
            section, items = block[:160], True
            now.clear()
            continue
        if event and items and re.match(r"signatures?$", block, re.I):
            break
        if len(block) < 200 and (m := _UNIT.search(block)):
            unit = m[0]
        for piece in _sentences(block, PASSAGE):
            if now and size() + len(piece) > PASSAGE:
                flush(keep=True)
            now.append(piece)
    flush()
    return out


# ---------------------------------------------------------------- insider forms
CODES = {"P": "bought", "S": "sold", "A": "was granted", "M": "received on exercising or vesting", "F": "gave up to pay tax on vesting",
         "G": "gave away", "C": "converted", "D": "returned to the company", "X": "received on exercising", "J": "transferred"}


def _xml(doc: bytes):
    """The document without namespaces, so fields can be found by name."""
    root = etree.fromstring(doc, etree.XMLParser(recover=True, resolve_entities=False, no_network=True, remove_comments=True, remove_pis=True))
    for el in root.iter():
        if isinstance(el.tag, str):
            el.tag = etree.QName(el).localname
    return root


def _get(el, path: str) -> str:
    x = el.find(path) if el is not None else None
    if x is None:
        return ""
    return _squash((x.findtext("value") if x.find("value") is not None else x.text) or "")


def _num(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _money(x: float) -> str:
    return f"${x:,.0f}" if x >= 1000 else f"${x:,.2f}"


def ownership(doc: bytes) -> dict:
    """Forms 3, 4 and 5: {"issuer" (CIK), "text", "trades": [{owner, role, code, date, shares, price, plan}]}."""
    root = _xml(doc)
    owners, roles = [], []
    for o in root.iter("reportingOwner"):
        owners.append(_get(o, "reportingOwnerId/rptOwnerName"))
        rel = o.find("reportingOwnerRelationship")
        yes = lambda k: _get(rel, k).lower() in ("1", "true")
        roles.append(_get(rel, "officerTitle") or ("director" if yes("isDirector") else "") or ("holder of over 10%" if yes("isTenPercentOwner") else ""))
    who = " and ".join(dict.fromkeys(owners[:3])) or "An insider"
    role = next((r for r in roles if r), "")
    issuer, name = root.find("issuer"), _get(root.find("issuer"), "issuerName")
    plan = _get(root, "aff10b5One").lower() in ("1", "true")
    trades, sums, held = [], defaultdict(lambda: [0.0, 0.0]), {}
    for path, derivative in (("nonDerivativeTable/nonDerivativeTransaction", False), ("derivativeTable/derivativeTransaction", True)):
        for t in root.findall(path):
            code, day = _get(t, "transactionCoding/transactionCode"), _get(t, "transactionDate")
            shares = _num(_get(t, "transactionAmounts/transactionShares")) or 0.0
            price = _num(_get(t, "transactionAmounts/transactionPricePerShare")) or 0.0
            way = _get(t, "transactionAmounts/transactionAcquiredDisposedCode")
            title = _get(t, "securityTitle") or "shares"
            if derivative and code in ("M", "X", "C") and way == "D":
                continue            # the other half of an exercise already told as shares received
            key = (code, way, day, title)
            sums[key][0] += shares
            sums[key][1] += shares * price
            left = _num(_get(t, "postTransactionAmounts/sharesOwnedFollowingTransaction"))
            if left is not None and not derivative:
                held[(_get(t, "ownershipNature/directOrIndirectOwnership"), _get(t, "ownershipNature/natureOfOwnership"))] = left
            if not derivative:
                trades.append({"owner": who, "role": role, "code": code, "date": day, "shares": shares, "price": price, "plan": plan})
    said = []
    for (code, way, day, title), (shares, value) in sums.items():
        did = CODES.get(code) or ("acquired" if way == "A" else "disposed of")
        paid = f" at {_money(value / shares)} each on average, {_money(value)} in all" if value and shares else ""
        said.append(f"{did} {shares:,.0f} {title}{paid}, on {day}")
    if not said:
        rows = [(_get(h, "securityTitle"), _num(_get(h, "postTransactionAmounts/sharesOwnedFollowingTransaction")) or 0) for h in root.iter("nonDerivativeHolding")]
        said = ["reported holding " + ", ".join(f"{n:,.0f} {t}" for t, n in rows[:4])] if rows else ["reported no shares held"]
    text = f"{who}{f' ({role})' if role else ''}, an insider of {name}, " + "; ".join(said[:8]) + "."
    if plan:
        text += " The trades were made under a pre-arranged 10b5-1 plan."
    if held:
        text += f" Holding {sum(held.values()):,.0f} shares afterwards in the accounts reported."
    return {"issuer": _get(issuer, "issuerCik").zfill(10), "text": text, "trades": trades}


def planned_sale(doc: bytes) -> dict:
    """Form 144, notice of a sale an insider intends to make: {"issuer", "text"}."""
    root = _xml(doc)
    info, what = root.find(".//issuerInfo"), root.find(".//securitiesInformation")
    who = _get(info, "nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold") or "A holder"
    role = ", ".join(_squash(r.text or "") for r in root.iter("relationshipToIssuer"))
    shares, value = _num(_get(what, "noOfUnitsSold")), _num(_get(what, "aggregateMarketValue"))
    text = f"{who}{f' ({role})' if role else ''} gave notice of a plan to sell"
    text += (f" {shares:,.0f}" if shares else "") + f" shares of {_get(info, 'issuerName')}" + (f" worth about {_money(value)}" if value else "")
    day = _get(what, "approxSaleDate")
    return {"issuer": _get(info, "issuerCik").zfill(10), "text": text + (f", around {day}" if day else "") + ". This is a notice, not a completed sale."}


# ---------------------------------------------------------------- the filing's index page
def attachments(index: bytes) -> list[dict]:
    """[{"type": "EX-99.1", "name", "description"}] from a filing's index page."""
    root, out = html.fromstring(index), []
    for tr in root.xpath("//table[@class='tableFile'][1]//tr[td]"):
        td = [_squash(x.text_content()) for x in tr.findall("td")]
        link = tr.find(".//a")
        if len(td) >= 4 and link is not None:
            out.append({"description": td[1], "name": (link.get("href") or "").rsplit("/", 1)[-1], "type": td[3]})
    return out
