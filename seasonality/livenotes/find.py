"""What was said on TV in the last 24 hours that bears on a question: a few passages of the transcript, as sources for an answer
(newsdesk/answer.py). The transcript, not the notes on it: those are a small model's reading, and an answer from them would be a second one.

A question that names a stock gets passages that name it too. Any other needs two of its telling words in one passage, or its only one, or else
the rarest when that's a name.
"""
from __future__ import annotations

import math
import re
import time
from collections import Counter
from datetime import datetime, timezone

from seasonality.filings.retrieve import _STOP
from seasonality.livenotes.notes import without_trailers
from seasonality.livenotes.store import KEEP, Store
from seasonality.market import universe as U

MOST = 3               # passages for an answer that also has news stories
MOST_TV = 6            # when only TV was asked about
SIZE = 900             # characters of a passage: about a minute of talk
HALF_LIFE = 12 * 3600
PUBLISHER = "Bloomberg TV"

_TV = re.compile(r"\bbloomberg(?:'s|’s)?(?: (?:tv|television|live|channel|news))?\b|\bon (?:the )?(?:live )?(?:tv|television|air)\b|\blive (?:news|tv|notes|channel|stream)\b", re.I)
_EMPTY = _STOP | set("air being channel currently discuss discussed discussing going guest guests happen happened happening hear heard key live mention mentioned mentioning "
                     "moment morning people please point points right saying speak story stories talk talked talking television things think thinks today tonight topics tv update "
                     "yesterday".split())
_COMMON = set("bad big buy changed changing down drop dropped dropping fall fallen falling fell gain gained gains good high higher low lower market markets move moved moves moving "
              "performing price prices rise rising rose sell shares stocks trading up week month".split())      # in half of all passages: they help to rank, not to find
_ALSO_CALLED = {"GOOGL": ["Google"], "GOOG": ["Google"], "META": ["Facebook"]}


def about_tv(question: str) -> bool:
    """Does it ask what was said on the channel, and is there anything to look in?"""
    return bool(_TV.search(question)) and _store().any()


def _store() -> Store:
    from seasonality.livenotes import runner
    return runner.get().store


def _stem(w: str) -> str:
    for end in ("ings", "ing", "ies", "ied", "es", "ed", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            w = w[:-len(end)]
            break
    return w[:-1] if len(w) > 4 and w[-1] in "ey" else w


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", re.sub(r"['’]s\b", "", text.lower())) if len(w) > 1]


def _naming(symbol: str, name: str) -> re.Pattern:
    """How a stock is named in speech: its ticker, the telling start of its name, or a commodity's plain name."""
    from seasonality.newsdesk.answer import _GENERIC, _NOT_TICKERS
    ticker, ways = symbol.removesuffix(".L").removesuffix("-USD"), []
    if re.fullmatch(r"[A-Z][A-Z-]+", ticker) and ticker not in _NOT_TICKERS:
        ways.append(re.escape(ticker))
    full = [w for w in re.split(r"[ ,(]+", re.sub(r"^The ", "", name)) if w]
    if full:
        key = full[0].removesuffix(".com")
        if len(key) <= 3 or key.lower() in _GENERIC:
            key = " ".join(full[:3 if len(full) > 2 and len(full[1]) < 4 else 2])
        ways.append(rf"(?=[A-Z0-9])(?i:{re.escape(key)})")          # "Target" the shop, not "target"
    ways += _ALSO_CALLED.get(symbol, [])
    ways += [rf"(?i:{re.escape(w)})" for w, s in U.COMMODITY_ALIASES.items() if s == symbol and w != "gas"]
    return re.compile(rf"(?<!\w)(?:{'|'.join(ways)})(?!\w)") if ways else re.compile(r"(?!)")


def _passages(windows: list[dict]) -> list[dict]:
    """Each window in pieces of whole sentences. A piece starts with the last sentence of the one before: it often says who is meant."""
    out = []
    for w in windows:
        text = " ".join(without_trailers(w["text"]).split())
        piece, at, new = [], 0, False
        for s in [*(s[i:i + SIZE] for s in re.split(r"(?<=[.?!]) ", text) for i in range(0, len(s), SIZE)), None]:
            if piece and new and (s is None or sum(map(len, piece)) + len(s) > SIZE):
                said = " ".join(piece)
                out.append({"window": w["id"], "start": w["start"], "at": w["start"] + (w["end"] - w["start"]) * at / max(1, len(text)), "text": said})
                at += len(said) - len(piece[-1])
                piece, new = piece[-1:] if len(piece[-1]) < 300 else [], False
            if s:
                piece.append(s)
                new = True
    return out


def _source(p: dict) -> dict:
    return {"kind": "live", "title": "Said on live TV, turned into text by this computer", "publisher": PUBLISHER, "url": None,
            "published": datetime.fromtimestamp(p["at"], timezone.utc).isoformat(timespec="seconds"), "start": p["start"], "text": p["text"]}


def sources(question: str, symbols: list[str], names: dict[str, str], store: Store | None = None) -> list[dict]:
    """The passages, best first: {"kind": "live", "title", "publisher", "url", "published": about when it was said, "start", "text"}."""
    store, tv = store or _store(), bool(_TV.search(question))
    most, everything = MOST_TV if tv else MOST, _passages(store.windows())
    if not everything:
        return []
    asked = _TV.sub(" ", question)
    naming = {s: _naming(s, names.get(s) or U.all_known().get(s, ("",))[0]) for s in symbols}
    named = [s for s in symbols if naming[s].search(asked)]             # not when it's only the stock on the screen, or a guess
    for s in named:
        asked = naming[s].sub(" ", asked)
    empty = {_stem(w) for w in _EMPTY} | _EMPTY
    want = [w for w in dict.fromkeys(_words(asked)) if w not in empty]
    telling = [w for w in want if w not in _COMMON and w not in {_stem(c) for c in _COMMON}]
    have = [set(_words(p["text"])) for p in everything]
    seen = Counter(w for h in have for w in h)
    worth = lambda ws, h: sum(math.log(1 + len(have) / seen[w]) for w in ws if w in h)
    fresh = lambda p: 0.5 ** (max(0, time.time() - p["at"]) / HALF_LIFE)
    if not telling and not symbols:                                     # "what are they saying on Bloomberg?": the latest stories
        if not tv and want:
            return []
        out = []
        for n in store.notes(most):
            mine = [(worth(set(_words(" ".join([n["headline"], *n["points"]]))), h), p) for p, h in zip(everything, have) if p["window"] == n["window_id"]]
            if mine and (best := max(mine, key=lambda x: x[0])[1]) not in out:
                out.append(best)
        return [_source(p) for p in out]
    found = []
    for p, h in zip(everything, have):
        about, hits = sum(bool(naming[s].search(p["text"])) for s in symbols), sum(w in h for w in telling)
        if about or hits >= 2 or hits and len(telling) == 1 and (tv or not symbols) and not named:
            found.append(((3 * about + worth(want, h)) * (0.5 + 0.5 * fresh(p)), p))
    if not found and not named and telling:         # "What did Trump say about Taiwan?" when no passage has both: the rarer, if it's a name
        rare = min(telling, key=lambda w: seen[w])
        if any(_words(n) == [rare] for n in re.findall(r"(?<=\w )[A-Z][\w'’]+", asked)):
            found = [(worth(want, h) * (0.5 + 0.5 * fresh(p)), p) for p, h in zip(everything, have) if rare in h]
    return [_source(p) for _, p in sorted(found, key=lambda x: -x[0])[:most]]


def gone(source: dict) -> bool:
    """A TV source in an earlier answer whose 24 hours are up."""
    return source["kind"] == "live" and (not source.get("text") or source.get("start", 0) < time.time() - KEEP)
