"""Checks on what the model writes. A small model sometimes gets a figure wrong, so a sentence whose numbers aren't in its
source is dropped rather than shown. (This catches invented figures, not a wrong reading of a real one.)"""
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
