"""Two weeks of broker actions as one line per stock, and only when they add up to something.

Rules, not the model: ratings and targets arrive as numbers, so counting them is exact. Worth showing: an upgrade or
downgrade, three or more target changes leaning the same way, or a single target moved by 15% or more. New coverage and
reiterated ratings alone are routine.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from seasonality.market import brokers as B
from seasonality.market import currency as CCY

BIG_MOVE = 15.0        # percent
CLUSTER = 3
SOURCE = "Yahoo Finance analyst data"


def _names(firms: list[str]) -> str:
    firms = list(dict.fromkeys(firms))
    return ", ".join(firms[:3]) + (f" and {len(firms) - 3} more" if len(firms) > 3 else "")


def summarize(symbol: str, actions: list[dict]) -> dict | None:
    """{"ticker", "text", "tone", "published", "count", "actions"} or None when nothing stands out."""
    if not actions:
        return None
    actions = sorted(actions, key=lambda a: a["published"], reverse=True)
    ups = [a for a in actions if a["kind"] == "upgrade"]
    downs = [a for a in actions if a["kind"] == "downgrade"]
    moves = [a for a in actions if a.get("target_change_pct") and abs(a["target_change_pct"]) >= 0.05]
    up, down = [a for a in moves if a["target_change_pct"] > 0], [a for a in moves if a["target_change_pct"] < 0]
    lean = up if len(up) > len(down) else down if len(down) > len(up) else []
    big = [a for a in moves if abs(a["target_change_pct"]) >= BIG_MOVE]
    clustered = len(lean) >= CLUSTER and len(lean) >= 2 * (len(moves) - len(lean))
    if not (ups or downs or clustered or big):
        return None
    parts, ccy = [], CCY.of(symbol)
    for group, word in ((downs, "downgraded"), (ups, "upgraded")):
        if len(group) == 1:
            a = group[0]
            parts.append(f"{a['firm']} {word} it to {a['to_grade'] or 'a new rating'}" + (f" from {a['from_grade']}" if a["from_grade"] else ""))
        elif group:
            parts.append(f"{len(group)} firms {word} it ({_names([a['firm'] for a in group])})")
    if len(moves) == 1:
        a = moves[0]
        parts.append(f"{a['firm']} {'raised' if a in up else 'cut'} its target to {B._money(a['target'], ccy)} from "
                     f"{B._money(a['prior_target'], ccy)} ({a['target_change_pct']:+.0f}%)")
    elif moves:
        said = " and ".join(f"{len(g)} {w}" for g, w in ((up, "raised"), (down, "cut")) if g)
        targets = sorted(a["target"] for a in moves)
        span = B._money(targets[0], ccy) if targets[0] == targets[-1] else f"{B._money(targets[0], ccy)} to {B._money(targets[-1], ccy)}"
        parts.append(f"price targets: {said}, now {span}")
        top = max(moves, key=lambda a: abs(a["target_change_pct"]))
        parts.append(f"biggest move {top['firm']}, {top['target_change_pct']:+.0f}% to {B._money(top['target'], ccy)}")
    good, bad = len(ups) * 2 + len(up), len(downs) * 2 + len(down)
    return {"ticker": symbol, "text": "; ".join(parts) + ".", "tone": "good" if good > bad else "bad" if bad > good else "neutral",
            "published": actions[0]["published"], "count": len(actions), "kinds": dict(Counter(a["kind"] for a in actions)),
            "source": SOURCE, "actions": [{k: a[k] for k in ("title", "tone", "firm", "published")} for a in actions]}


def digests(symbols: list[str]) -> list[dict]:
    """One entry per stock whose brokers did something worth knowing in the last two weeks, newest first."""
    if not symbols:
        return []
    with ThreadPoolExecutor(min(8, len(symbols))) as pool:
        got = list(pool.map(lambda s: summarize(s, B.feed_items(s)), symbols))
    return sorted((d for d in got if d), key=lambda d: d["published"], reverse=True)
