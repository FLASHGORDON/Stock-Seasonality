"""From a year of filings to the few passages that bear on a question.

Full-text search finds passages with the question's words (stemmed, plus how filings say the same thing: "buyback" is
"repurchase"). Newer filings and the main reports go ahead of older and routine ones, no filing takes more than three places, and
a passage repeated from one quarterly report to the next is used once, from the newest.

Two things aren't looked up in the text at all, because rules get them exactly right: the latest quarter's figures (from
the data companies attach to their reports) and what insiders bought and sold (counted from their Form 4s).
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, timedelta

log = logging.getLogger(__name__)

DAYS = 400             # everything the store keeps
BUDGET = 14_000        # characters of passages per answer: llm.CONTEXT, less the instructions and the reply
MOST = 8
PER_FILING = 3
HALF_LIFE = 240        # days for a passage's weight to halve

INSIDER = ("3", "3/A", "4", "4/A", "5", "5/A", "144", "144/A")
WEIGHT = {"10-K": 1.0, "10-Q": 1.0, "20-F": 1.0, "8-K": 1.0, "6-K": 1.0, "DEF 14A": 0.75, "S-1": 0.75, "S-4": 0.7}

_STOP = set("""a about after again all also am an and any are as at be been before being both but by can company could did do does doing during each
explain filed filing filings for form from give had has have how i if in into is it its just last latest many me more most much my new news now of on or our
over quarter recent recently report reported reports said say says sec should show since so some stock such summarize summary tell than that the their them
then there these they this those to under up us was we were what when where which who why will with would year years you your""".split())
_ALSO = {
    "buyback": "repurchase repurchased", "buybacks": "repurchase repurchased", "lawsuit": "litigation legal proceedings", "lawsuits": "litigation legal proceedings",
    "sued": "litigation complaint", "sales": "revenue", "profit": "income earnings", "profits": "income earnings", "earnings": "income results", "debt": "notes borrowings indebtedness",
    "guidance": "outlook expects", "outlook": "expected guidance", "forecast": "outlook expects", "layoffs": "restructuring workforce reduction", "fired": "termination departure",
    "ceo": "chief executive officer", "cfo": "chief financial officer", "pay": "compensation salary", "paid": "compensation", "salary": "compensation",
    "bitcoin": "digital assets", "ai": "artificial intelligence", "customers": "customer concentration accounted", "customer": "concentration accounted", "biggest": "largest", "capex": "capital expenditures property equipment",
    "cash": "liquidity equivalents", "acquisition": "acquire acquired merger", "acquire": "acquisition merger", "bought": "acquisition acquired", "buy": "acquisition",
    "dilution": "issuance offering shares", "risk": "adversely", "risks": "adversely", "taxes": "tax", "stake": "beneficially owned", "spending": "expenditures expenses",
    "chips": "semiconductor", "tariffs": "tariff", "hack": "cybersecurity incident", "margin": "margins gross", "competition": "competitors",
}
_INSIDERS = re.compile(r"\binsiders?\b|\bform (?:4|144)\b|\b(?:executives?|directors?|officers?|management|ceo|cfo|founder|chairman)\b.{0,60}\b(?:sell|selling|sold|sale|sales|buy|buying|bought|dump\w*|unload\w*)\b|"
                       r"\b(?:sell|selling|sold|sale|sales|buy|buying|bought)\b.{0,60}\b(?:executives?|directors?|officers?|management|ceo|cfo|founder|chairman)\b", re.I)


_TRADING = {"insider", "insiders", "sell", "selling", "sold", "sale", "sales", "buy", "buying", "bought", "shares", "executives", "executive", "directors",
            "director", "officers", "officer", "management", "trades", "trading"}
_RESULTS = re.compile(r"\b(?:revenues?|sales|profits?|profitab\w*|earn\w*|income|margins?|eps|grow\w*|results?|quarter\w*|perform\w*|doing|numbers|financials?|made|making|loss(?:es)?)\b", re.I)


def about_results(question: str) -> bool:
    return bool(_RESULTS.search(question))


def about_insiders(question: str) -> bool:
    return bool(_INSIDERS.search(question))


def query(question: str, names: list[str] = ()) -> str:
    """An FTS5 query: any of the question's words. Tickers and company names are left out: they're in every passage."""
    if about_insiders(question):        # the count of their trades answers that; search only for what else was asked
        names = [*names, *_TRADING]
    question = re.sub(r"\b(?:buy|buying|bought)(?:\s+\w+){0,3}?\s+back\b", "buyback", question, flags=re.I)
    known = {w for n in names for w in re.findall(r"[a-z0-9]+", n.lower())}
    words = [w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.sub(r"['’]s\b", "", question.lower())) if w not in _STOP and w not in known and len(w) > 1]
    words += [x for w in words for x in _ALSO.get(w, "").split()]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def _weight(row: dict) -> float:
    age = max(0, (date.today() - date.fromisoformat(row["filed"])).days)
    return row["score"] * WEIGHT.get(row["form"].removesuffix("/A"), 0.5) * 0.5 ** (age / HALF_LIFE)


def _same(a: set[str], b: set[str]) -> bool:
    return len(a & b) > 0.7 * min(len(a), len(b)) if a and b else False


def find(store, question: str, ciks: list[str] | None, names: list[str] = (), most: int = MOST, budget: int = BUDGET) -> list[dict]:
    q = query(question, names)
    if not q:
        return []
    since = (date.today() - timedelta(days=DAYS)).isoformat()
    rows = sorted(store.search(q, ciks, INSIDER, since, 120), key=_weight, reverse=True)
    out, used, said, left = [], defaultdict(int), [], budget
    for r in rows:
        words = set(re.findall(r"[a-z]{4,}", r["text"].lower()))
        if used[r["accession"]] >= PER_FILING or len(r["text"]) > left or any(_same(words, x) for x in said):
            continue
        out.append(r)
        said.append(words)
        used[r["accession"]] += 1
        left -= len(r["text"])
        if len(out) == most:
            break
    return out


def main_points(store, cik: str) -> list[dict]:
    """For a brief, with no question to search for: how the last quarter went, and what the latest announcements say."""
    recent = store.recent([cik], 60, main=True)
    month = (date.today() - timedelta(days=120)).isoformat()
    out = []
    report = next((f for f in recent if f["form"] in ("10-Q", "10-K", "20-F") and f["state"] == "stored"), None)
    if report:
        since, words = (date.today() - timedelta(days=DAYS)).isoformat(), '"revenue" OR "increased" OR "decreased" OR "driven" OR "outlook" OR "compared"'
        rows = store.search(words, [cik], INSIDER, since, 200)
        out += [r for r in rows if r["accession"] == report["accession"] and re.search(r"discussion and analysis|operating and financial review", r["section"], re.I)][:2]
    for f in [f for f in recent if f["form"] in ("8-K", "6-K") and f["filed"] >= month and f["state"] == "stored"][:4]:
        lead = store.opening(f["accession"], "EX-99") or store.opening(f["accession"])
        if lead:
            out.append(lead)
    left = BUDGET
    return [r for r in out if (left := left - len(r["text"])) >= 0]


# ---------------------------------------------------------------- counted, not looked up
def _usd(x: float) -> str:
    return f"${x / 1e9:.1f} billion" if x >= 1e9 else f"${x / 1e6:.1f} million" if x >= 1e6 else f"${x:,.0f}"


def insiders(store, cik: str) -> dict | None:
    """What insiders bought and sold on the open market: {"text", "filed", "url"}. Grants and tax withholding don't count."""
    today = date.today()
    rows = store.trades(cik, (today - timedelta(days=365)).isoformat())
    if not rows:
        return None
    said = []
    for days, label in ((90, "In the last 90 days"), (365, "In the last 12 months")):
        since = (today - timedelta(days=days)).isoformat()
        part = []
        for code, did in (("S", "sold"), ("P", "bought")):
            mine = [r for r in rows if r["code"] == code and r["date"] >= since]
            if not mine:
                part.append(f"none {did}")
                continue
            people, plan = defaultdict(float), sum(r["shares"] * r["price"] for r in mine if r["plan"])
            for r in mine:
                people[f"{r['owner']}{f' ({r['role']})' if r['role'] else ''}"] += r["shares"] * r["price"]
            total = sum(people.values())
            top = sorted(people.items(), key=lambda x: -x[1])[:4]
            text = f"{len(people)} {did} {sum(r['shares'] for r in mine):,.0f} shares for {_usd(total)}"
            if code == "S" and total:
                text += f", {plan / total * 100:.0f}% of it under pre-arranged 10b5-1 plans"
            part.append(text + "; most by " + ", ".join(f"{who} {_usd(v)}" for who, v in top))
        said.append(f"{label}, of the company's insiders: " + ". ".join(p[0].upper() + p[1:] if n else p for n, p in enumerate(part)) + ".")
    return {"text": " ".join(said), "filed": max(r["filed"] for r in rows), "url": rows[0]["url"]}


def figures(symbol: str) -> dict | None:
    """The latest quarter in one line, from the figures attached to the company's report."""
    from seasonality.sec import edgar as SD
    f = SD.fundamentals(symbol)
    if f.get("status") != "ok" or not f.get("period_end"):
        return None
    pct = lambda x: "" if x is None else f", {'up' if x >= 0 else 'down'} {abs(x):.0f}% from a year earlier"
    usd = lambda x: ("-" if x < 0 else "") + _usd(abs(x))
    said = [f"{label} {usd(f[k])}{pct(f.get(f'{k}_yoy'))}" for k, label in (("revenue", "revenue"), ("net_income", "net income")) if f.get(k) is not None]
    if f.get("eps") is not None:
        said.append(f"diluted earnings per share ${f['eps']:.2f}{pct(f.get('eps_yoy'))}")
    said += [f"{label} {f[k]:.1f}%" for k, label in (("gross_margin", "gross margin"), ("operating_margin", "operating margin")) if f.get(k) is not None]
    if not said:
        return None
    return {"text": f"Latest quarter reported, ended {f['period_end']}: " + "; ".join(said) + ".", "period": f["period_end"], "form": f.get("form") or "report", "cik": f["cik"]}
