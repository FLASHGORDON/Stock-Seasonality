"""Macro data (CPI, rates, jobs, yield curve, VIX) and the event calendar.

FRED series are pulled from the public CSV endpoint, which needs no API key. CPI *release*
dates need the FRED API, so they are used only when FRED_API_KEY is set.
"""
from __future__ import annotations

import io
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd
import requests

from seasonality.market.prices import CACHE_DIR

log = logging.getLogger(__name__)

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"
FRED_SERIES = {
    "cpi": "CPIAUCSL",       # headline CPI, monthly
    "core_cpi": "CPILFESL",  # core CPI, monthly
    "fed_funds": "FEDFUNDS", # effective fed funds rate, monthly
    "unrate": "UNRATE",      # unemployment rate, monthly
    "y10": "DGS10",          # 10-year Treasury yield, daily
    "curve": "T10Y2Y",       # 10y minus 2y spread, daily
}
MONTHLY = {"cpi", "core_cpi", "fed_funds", "unrate"}

# FOMC statement dates (second day of each meeting). Update yearly from federalreserve.gov.
FOMC_DATES = pd.to_datetime([
    "2021-01-27", "2021-03-17", "2021-04-28", "2021-06-16", "2021-07-28", "2021-09-22", "2021-11-03", "2021-12-15",
    "2022-01-26", "2022-03-16", "2022-05-04", "2022-06-15", "2022-07-27", "2022-09-21", "2022-11-02", "2022-12-14",
    "2023-02-01", "2023-03-22", "2023-05-03", "2023-06-14", "2023-07-26", "2023-09-20", "2023-11-01", "2023-12-13",
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-10-27", "2027-11-17",
])


FRED_RETRY_AFTER = 30 * 60  # after a failed download, use the cached CSVs for this long instead of waiting on FRED again
FRED_TTL = 6 * 3600         # monthly data (the daily yields only enter as monthly averages): no need to refetch per score
_fred_down_until = 0.0
_fred_mem: dict[str, tuple[float, pd.Series]] = {}
_fred_lock = threading.Lock()


def _fred_series(series_id: str) -> pd.Series:
    with _fred_lock:
        hit = _fred_mem.get(series_id)
    if hit and time.time() - hit[0] < FRED_TTL:
        return hit[1]
    s = _fred_download(series_id)
    if not s.empty and time.time() >= _fred_down_until:  # keep fresh downloads only; a cache fallback retries sooner
        with _fred_lock:
            _fred_mem[series_id] = (time.time(), s)
    return s


def _fred_download(series_id: str) -> pd.Series:
    global _fred_down_until
    path = CACHE_DIR / f"fred_{series_id}.csv"
    try:
        if time.time() < _fred_down_until and path.exists():
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            return pd.to_numeric(df.iloc[:, 0], errors="coerce").dropna()
        r = requests.get(FRED_CSV.format(series_id), timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), index_col=0, parse_dates=True)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(path)
    except Exception as e:
        _fred_down_until = time.time() + FRED_RETRY_AFTER
        if not path.exists():
            log.warning("FRED %s unavailable: %s", series_id, e)
            return pd.Series(dtype=float)
        log.warning("FRED %s download failed (%s), using cache for the next %d minutes", series_id, e, FRED_RETRY_AFTER // 60)
        df = pd.read_csv(path, index_col=0, parse_dates=True)
    return pd.to_numeric(df.iloc[:, 0], errors="coerce").dropna()


def fetch_macro(vix: pd.Series | None = None) -> pd.DataFrame:
    """Month-end macro table, aligned so each row only uses data public by that date.

    Monthly FRED values for month M are released during M+1, so they are shifted one
    month forward. Daily series are averaged over the month.
    """
    cols = {}
    with ThreadPoolExecutor(len(FRED_SERIES)) as pool:  # six small CSVs: fetch them side by side
        series = dict(zip(FRED_SERIES, pool.map(_fred_series, FRED_SERIES.values())))
    for key, s in series.items():
        if s.empty:
            continue
        if key in MONTHLY:
            s = s.resample("ME").last()
            s.index = s.index + pd.offsets.MonthEnd(1)  # usable from the end of the following month
        else:
            s = s.resample("ME").mean()
        cols[key] = s
    if vix is not None and not vix.empty:
        cols["vix"] = vix.resample("ME").mean()
    m = pd.DataFrame(cols)
    m = m[m.index >= pd.Timestamp("2015-01-01")]
    if "cpi" in m:
        m["cpi_yoy"] = m["cpi"].pct_change(12, fill_method=None) * 100
    if "core_cpi" in m:
        m["core_yoy"] = m["core_cpi"].pct_change(12, fill_method=None) * 100
    return m


def regimes(macro: pd.DataFrame) -> pd.DataFrame:
    """Label each month-end with the macro backdrop known at that point."""
    r = pd.DataFrame(index=macro.index)
    if "cpi_yoy" in macro:
        r["Inflation"] = (macro["cpi_yoy"].diff(3) > 0).map({True: "Rising", False: "Falling"})
        r.loc[macro["cpi_yoy"].diff(3).isna(), "Inflation"] = None
    if "fed_funds" in macro:
        d = macro["fed_funds"].diff(3)
        r["Fed policy"] = pd.cut(d, [-99, -0.1, 0.1, 99], labels=["Cutting", "Holding", "Hiking"]).astype(object)
    if "curve" in macro:
        r["Yield curve"] = (macro["curve"] < 0).map({True: "Inverted", False: "Normal"})
    if "vix" in macro:
        r["Volatility"] = (macro["vix"] > 20).map({True: "High (VIX>20)", False: "Calm (VIX<=20)"})
    return r


def cpi_release_dates() -> pd.DatetimeIndex:
    """CPI release dates from the FRED API (release 10). Empty without FRED_API_KEY."""
    key = os.environ.get("FRED_API_KEY")
    if not key:
        return pd.DatetimeIndex([])
    try:
        r = requests.get(
            "https://api.stlouisfed.org/fred/release/dates",
            params={"release_id": 10, "api_key": key, "file_type": "json", "realtime_start": "2015-01-01",
                    "include_release_dates_with_no_data": "true", "limit": 1000},
            timeout=30,
        )
        r.raise_for_status()
        return pd.DatetimeIndex(pd.to_datetime([d["date"] for d in r.json()["release_dates"]])).unique()
    except Exception as e:
        log.warning("CPI release dates unavailable: %s", e)
        return pd.DatetimeIndex([])


def monthly_opex(start: date, end: date) -> pd.DatetimeIndex:
    """Monthly options expiration: third Friday of each month."""
    fridays = pd.date_range(start, end, freq="W-FRI")
    return pd.DatetimeIndex([d for d in fridays if 15 <= d.day <= 21])


def event_calendar(earnings: pd.DatetimeIndex, cpi: pd.DatetimeIndex) -> dict[str, pd.DatetimeIndex]:
    events = {"FOMC decision": FOMC_DATES}
    if len(earnings):
        events["Earnings"] = earnings
    if len(cpi):
        events["CPI release"] = cpi
    return events


def upcoming_events(events: dict[str, pd.DatetimeIndex], days: int = 45) -> list[tuple[pd.Timestamp, str]]:
    today = pd.Timestamp(date.today())
    horizon = today + pd.Timedelta(days=days)
    out = [(d, name) for name, idx in events.items() for d in idx if today <= d <= horizon]
    out += [(d, "Monthly options expiry") for d in monthly_opex(today.date(), horizon.date())]
    return sorted(out)
