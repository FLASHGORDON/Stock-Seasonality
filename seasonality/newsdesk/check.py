"""Checks on what the model writes. A small model sometimes gets a figure wrong, so a sentence whose numbers aren't in its
source is dropped rather than shown. A real figure can still be tied to the wrong thing: an article said a stock was down 17%
since September, and the model wrote that it fell 17% after a hack the article never mentioned. misplaced() and borrowed()
look for that. They compare words, so they don't catch every wrong reading."""
from __future__ import annotations

import re

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORDS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_WORDS |= {"first": 1, "second": 2, "third": 3, "fourth": 4, "double": 2, "doubled": 2, "tripled": 3, "half": 50}


def numbers(text: str) -> list[tuple[float, int]]:
    """Every number in the text with how many decimals it was written with."""
    out = []
    for m in _NUM.findall(text or ""):
        m = m.replace(",", "")
        out.append((float(m), len(m.partition(".")[2])))
    return out


def unsupported(text: str, source: str) -> list[float]:
    """Numbers in `text` that `source` doesn't contain. Rounding (12.04 -> 12) and thousands (35,082 million -> 35.1
    billion) are fine."""
    have = {n for n, _ in numbers(source)} | {float(_WORDS[w]) for w in re.findall(r"[a-z]+", source.lower()) if w in _WORDS}
    have |= {n / 1000 for n in have if n >= 1000}
    return [n for n, d in numbers(text) if not any(abs(h - n) <= 0.5 * 10 ** -d + 1e-9 for h in have)]


_COMMON = set("after also amid and because been company companies due for from have into its more most million billion trillion percent over price "
              "prices reported said says share shares stock stocks than that the their them they this today was were which while will with would".split())
_MOVED = re.compile(r"\b(?:f[ae]ll\w*|dropp?\w*|declin\w+|slid|slump\w*|plung\w+|tumbl\w+|s[au]nk|lost|down|r[io]se[ns]?|jump\w*|surg\w+|soar\w*|climb\w*|"
                    r"gain\w*|rall\w+|up|dipped|slipped|higher|lower)\b", re.I)
_CAUSE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(?:%|percent\b).*?\b(?:after|following|due to|because|amid|as|on news|driven by|in response to)\b(.+)", re.I)
# A move counted from another day than the event's
_SPAN = re.compile(r"\bsince\b|\byear[- ]to[- ]date\b|\bytd\b|\bthis (?:year|quarter|month)\b|\bso far in\b|\b(?:in|over|for) (?:the |a |one )?(?:past|last|month|year|quarter)\b|"
                   r"\b(?:last|past) (?:year|quarter|month)\b|\bfrom (?:its|their|the|an?)\b[^,;]{0,40}\b(?:high|low|peak|prices?|close)\b|\b52-week\b|\b(?:week|month|quarter|year|annual)ly\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])(?<!\b[A-Z]\.)(?<!\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Inc|Ltd)\.)(?<!\bSept\.)(?<!\bCorp\.)\s+")


def _stems(text: str) -> set[str]:
    """The words that carry the meaning, cut short so that "stole" and "stolen" are the same."""
    return {w[:4] for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _COMMON}


def misplaced(text: str, source: str) -> bool:
    """Does `text` say that a price moved X% because of something the source doesn't connect with X%? Either the source doesn't
    mention that something, or it counts the move from another day ("down 17% since September") and `text` doesn't say so."""
    m = _CAUSE.search(text or "")
    if not m or not _MOVED.search(text[:m.start(2)]):
        return False
    cause = _stems(m.group(2))
    if cause and 2 * len(cause - _stems(source)) > len(cause):
        return True
    figure = re.compile(rf"(?<![\d.,]){re.escape(m.group(1))}(?![\d]|\.\d)")
    told = [s for s in _SENTENCE.split(source) if figure.search(s)]
    return bool(told) and not _SPAN.search(text) and all(_SPAN.search(s) for s in told)


def borrowed(text: str, source: str, others: list[str]) -> bool:
    """Was `text` copied from one of `others` (what the model was told is known already) instead of taken from the source? A good
    part of its words then come from there and not from the source. When the source is about the same event, it isn't copying."""
    words, have = _stems(text), _stems(source)
    for other in map(_stems, others):
        both = (words - have) & other
        if len(both) > 1 and 3 * len(both) >= len(words) and 5 * len(other & have) < 3 * len(other):
            return True
    return False


def retold(text: str, other: str) -> bool:
    """Do two summaries tell the same event? They share most of the shorter one's words."""
    a, b = _stems(text), _stems(other)
    return len(a & b) > 2 and 3 * len(a & b) >= 2 * min(len(a), len(b))


_RATED = re.compile(r"\b(?:price targets?|targets?|ratings?|upgrade[sd]?|downgrade[sd]?)\b", re.I)
_RAISED = re.compile(r"\b(?:raise[sd]?|upgrade[sd]?|lift(?:s|ed)|hike[sd]?|increase[sd]?|boost(?:s|ed))\b", re.I)
_CUT = re.compile(r"\b(?:cuts?|lower(?:s|ed)|downgrade[sd]?|reduce[sd]?|trim(?:s|med)|slash(?:es|ed))\b", re.I)


def effect(kind: str | None, finding: str | None) -> str:
    """The arrow next to a story: "good" or "bad" only when a broker raised or cut a rating or target, else "neutral".
    Rules, not the model: it called a product launch bad and a raised target bad."""
    if kind != "analyst" or not _RATED.search(finding or ""):
        return "neutral"
    up, down = bool(_RAISED.search(finding)), bool(_CUT.search(finding))
    return "good" if up and not down else "bad" if down and not up else "neutral"
