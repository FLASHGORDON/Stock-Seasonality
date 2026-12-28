"""Scheduled events that move a stock's day: its earnings, Fed decisions, the jobs report and CPI.

Earnings come from Yahoo with their time, which says which session reacts: results after the close move the next
session's open, results before the open move that same morning. Fed decisions come at 14:00 ET, in the middle of the
session. The jobs report and CPI come at 08:30 ET, so their first reaction is already in the pre-market price.
"""
from __future__ import annotations

import bisect
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from seasonality.market.macro import FOMC_DATES
from seasonality.predictor import calendar as C

FOMC = frozenset(FOMC_DATES.date)

# Release days as they happened: the late-2025 and early-2026 ones moved with the government shutdowns (October 2025 had
# no CPI report). 2027 is the planned schedule: "Principal Federal Economic Indicators for 2027",
# https://www.whitehouse.gov/wp-content/uploads/2026/10/FY2027-PFEI.pdf. Update yearly.
JOBS = frozenset(date.fromisoformat(d) for d in """
2024-01-05 2024-02-02 2024-03-08 2024-04-05 2024-05-03 2024-06-07 2024-07-05 2024-08-02 2024-09-06 2024-10-04 2024-11-01
2024-12-06 2025-01-10 2025-02-07 2025-03-07 2025-04-04 2025-05-02 2025-06-06 2025-07-03 2025-08-01 2025-09-05 2025-11-20
2025-12-16 2026-01-09 2026-02-11 2026-03-06 2026-04-03 2026-05-08 2026-06-05 2026-07-02 2026-08-07 2026-09-04 2026-10-02
2026-11-06 2026-12-04
2027-01-08 2027-02-05 2027-03-05 2027-04-02 2027-05-07 2027-06-04 2027-07-02 2027-08-06 2027-09-03 2027-10-08 2027-11-05
2027-12-03""".split())
CPI = frozenset(date.fromisoformat(d) for d in """
2024-01-11 2024-02-13 2024-03-12 2024-04-10 2024-05-15 2024-06-12 2024-07-11 2024-08-14 2024-09-11 2024-10-10 2024-11-13
2024-12-11 2025-01-15 2025-02-12 2025-03-12 2025-04-10 2025-05-13 2025-06-11 2025-07-15 2025-08-12 2025-09-11 2025-10-24
2025-12-18 2026-01-13 2026-02-13 2026-03-11 2026-04-10 2026-05-12 2026-06-10 2026-07-14 2026-08-12 2026-09-11 2026-10-14
2026-11-10 2026-12-10
2027-01-13 2027-02-11 2027-03-10 2027-04-13 2027-05-12 2027-06-10 2027-07-14 2027-08-11 2027-09-14 2027-10-14 2027-11-10
2027-12-10""".split())

LABELS = {"earnings": "Earnings", "fomc": "Fed decision", "jobs": "Jobs report", "cpi": "CPI inflation"}
WHEN = {"fomc": "14:00 ET", "jobs": "08:30 ET", "cpi": "08:30 ET"}


def reaction_session(ts: datetime, sessions: list[date] | None = None) -> date | None:
    """The session that first trades on results published at `ts` (New York time): the same day when they come before
    noon, else the next one. `sessions` (sorted): past sessions to pick from; else the NYSE calendar is used."""
    d = ts.date()
    after = ts.hour >= 12
    if sessions is not None:
        i = bisect.bisect_right(sessions, d) if after else bisect.bisect_left(sessions, d)
        return sessions[i] if i < len(sessions) and (sessions[i] - d).days <= 5 else None
    if after:
        return C.next_trading_day(d)
    return d if C.is_trading_day(d) else C.next_trading_day(d)


def earnings_sessions(times: list[datetime], sessions: list[date], upcoming: date | None = None) -> set[date]:
    """Sessions that reacted to results; `upcoming` (a session with no bars yet) is matched by the calendar."""
    out = {reaction_session(t, sessions) for t in times}
    if upcoming is not None:
        out |= {upcoming} & {reaction_session(t) for t in times}
    return out - {None}


def on(session: date, earnings: list[datetime]) -> list[dict]:
    """The scheduled events in play for a session."""
    out = []
    hit = next((t for t in earnings if reaction_session(t) == session), None)
    if hit:
        out.append({"kind": "earnings", "label": LABELS["earnings"],
                    "when": "after the previous close" if hit.date() < session else "before the open"})
    for kind, days in (("fomc", FOMC), ("jobs", JOBS), ("cpi", CPI)):
        if session in days:
            out.append({"kind": kind, "label": LABELS[kind], "when": WHEN[kind]})
    return out


def _median(x: pd.Series) -> float | None:
    x = x.dropna()
    return float(x.median()) if len(x) else None


def reactions(s: pd.DataFrame, earnings: list[datetime]) -> list[dict]:
    """How this stock's past sessions went on each kind of event, next to its ordinary days. Percentages."""
    if s.empty:
        return []
    s = s[s["full"].astype(bool)]
    gap = (s["open"] / s["close"].shift(1) - 1) * 100
    ref = s["pm"].where(s["pm"] > 0, s["close"].shift(1))
    first = pd.concat([s["hi_09:30"] / ref - 1, 1 - s["lo_09:30"] / ref], axis=1).max(axis=1) * 100
    fed = np.log(s["hi_14:30"] / s["lo_14:30"]) * 100
    day = (s["high"] / s["low"] - 1) * 100
    mine = earnings_sessions(earnings, list(s.index))
    groups = {"earnings": mine, "fomc": FOMC, "jobs": JOBS, "cpi": CPI}
    special = set().union(*groups.values())
    out = []
    for kind, days in [*groups.items(), ("ordinary", None)]:
        m = np.array([(d in days) if days is not None else (d not in special) for d in s.index])
        if not m.any():
            continue
        out.append({"kind": kind, "label": LABELS.get(kind, "Ordinary days"), "n": int(m.sum()),
                    "gap_abs_pct": _median(gap[m].abs()), "first_hour_pct": _median(first[m]),
                    "fed_hour_pct": _median(fed[m]), "day_range_pct": _median(day[m]),
                    "gap_up": int((gap[m] > 0).sum()),
                    "last": [{"session": d.isoformat(), "gap_pct": float(gap[d]), "first_hour_pct": float(first[d]),
                              "day_pct": float((s.at[d, "close"] / s.at[d, "open"] - 1) * 100)}
                             for d in list(s.index[m])[-6:][::-1] if np.isfinite(gap[d])] if kind == "earnings" else []})
    return out


def upcoming(earnings: list[datetime], after: date, days: int = 45) -> list[dict]:
    """The next event of each kind after a session, soonest first. session: the one it moves."""
    end, out = after + timedelta(days=days), []
    e = sorted({reaction_session(t) for t in earnings} - {None})
    for kind, dates in (("earnings", e), ("fomc", FOMC), ("jobs", JOBS), ("cpi", CPI)):
        d = min((d for d in dates if after < d <= end), default=None)
        if d:
            src = next((t for t in earnings if kind == "earnings" and reaction_session(t) == d), None)
            when = WHEN.get(kind) or ("after the previous close" if src.date() < d else "before the open")
            out.append({"kind": kind, "label": LABELS[kind], "session": d.isoformat(), "when": when,
                        "open": C.is_trading_day(d)})
    return sorted(out, key=lambda x: x["session"])
