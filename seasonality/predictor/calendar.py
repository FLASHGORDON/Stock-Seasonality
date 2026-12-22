"""NYSE sessions: trading days, the 2026-2027 holidays and early closes, and the checkpoints a forecast covers.

Holidays and 1:00 p.m. early closes as published at https://www.nyse.com/markets/hours-calendars (the same list as the
trader-alerts skill). Outside those years only weekends are known, so a holiday then looks like a day with no data.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

NYSE_HOLIDAYS = {
    "2026-01-01": "New Year's Day", "2026-01-19": "Martin Luther King, Jr. Day",
    "2026-02-16": "Washington's Birthday", "2026-04-03": "Good Friday", "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth", "2026-07-03": "Independence Day (observed)", "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day", "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day", "2027-01-18": "Martin Luther King, Jr. Day",
    "2027-02-15": "Washington's Birthday", "2027-03-26": "Good Friday", "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth (observed)", "2027-07-05": "Independence Day (observed)", "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day", "2027-12-24": "Christmas Day (observed)",
}
NYSE_EARLY_CLOSE = {"2026-11-27": "day after Thanksgiving", "2026-12-24": "Christmas Eve",
                    "2027-11-26": "day after Thanksgiving"}

PREMARKET = time(4, 0)
OPEN = time(9, 30)
CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
FORECAST_AT = time(9, 25)   # the day's forecast is locked then, from the latest pre-market price
FINAL_AFTER = timedelta(minutes=10)  # a day's result is final this long after the close (Yahoo's last bars settle)

# The path is forecast at the open and at the end of each regular-session hour (Yahoo's hourly bars start at :30),
# then at the close. Names are ET clock times.
CHECKPOINTS = ("09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:30", "16:00")


def now_et() -> datetime:
    return datetime.now(ET)


def holiday(d: date) -> str | None:
    if d.weekday() >= 5:
        return "weekend"
    return NYSE_HOLIDAYS.get(d.isoformat())


def is_trading_day(d: date) -> bool:
    return holiday(d) is None


def early_close(d: date) -> str | None:
    return NYSE_EARLY_CLOSE.get(d.isoformat())


def close_time(d: date) -> time:
    return EARLY_CLOSE if early_close(d) else CLOSE


def at(d: date, hhmm: str | time) -> datetime:
    t = hhmm if isinstance(hhmm, time) else time.fromisoformat(hhmm)
    return datetime.combine(d, t, ET)


def minute(hhmm: str) -> int:
    """Minutes after midnight ET, the x axis of the predictor's chart."""
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def next_trading_day(d: date) -> date:
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def previous_trading_day(d: date) -> date:
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def phase(now: datetime | None = None) -> dict:
    """Where the US session stands, for the predictor: which session the page is about and what it's waiting for.

    session: today when it's a trading day, else the next trading day.
    phase:   "before" (not yet 09:25 ET), "premarket" (09:25-09:30: the forecast is locked), "open", "after" (closed for
             the day) or "closed" (weekend or holiday).
    """
    now = (now or now_et()).astimezone(ET)
    today = now.date()
    if not is_trading_day(today):
        nxt = next_trading_day(today)
        return {"phase": "closed", "session": nxt.isoformat(), "today": today.isoformat(),
                "reason": holiday(today), "now_et": now.strftime("%a %H:%M ET"), "early_close": early_close(nxt)}
    t = now.time()
    close = close_time(today)
    p = "before" if t < FORECAST_AT else "premarket" if t < OPEN else "open" if t < close else "after"
    return {"phase": p, "session": today.isoformat(), "today": today.isoformat(), "reason": None,
            "now_et": now.strftime("%a %H:%M ET"), "early_close": early_close(today), "close": close.strftime("%H:%M")}
