"""The predictor's SQLite database (cache/predictor.db).

    bars         every hourly bar downloaded for a stock (pre-market and after hours included) and the 5-minute bars of
                 each tracked day. Yahoo keeps only 730 days of hourly bars, so this history is what lets the training
                 set keep growing. Bars are kept split-adjusted: when a new download disagrees with the stored prices
                 where the two overlap, the older stored bars are rescaled to it.
    tracked      the stocks you picked
    models       one row per trained model (the model itself is a JSON file next to the database)
    forecasts    one row per stock per session: the locked forecast, its raw model output and the corrections applied
    earnings     when each stock reported, and is due to
    evaluations  how far the real day strayed from the forecast, checkpoint by checkpoint; final after the close
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd

from seasonality.config.paths import CACHE_DIR

PATH = CACHE_DIR / "predictor.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    ticker TEXT NOT NULL, interval TEXT NOT NULL, ts INTEGER NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (ticker, interval, ts)
);
CREATE TABLE IF NOT EXISTS tracked (ticker TEXT PRIMARY KEY, name TEXT, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS models (
    id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, session TEXT NOT NULL, trained_at TEXT NOT NULL, path TEXT,
    n_sessions INTEGER, data_from TEXT, data_to TEXT, summary TEXT,
    UNIQUE (ticker, session)
);
CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, session TEXT NOT NULL, made_at TEXT NOT NULL, late INTEGER NOT NULL,
    model_id INTEGER REFERENCES models(id), prev_close REAL, pm_price REAL, pm_time TEXT,
    raw TEXT, naive TEXT, final TEXT, adjustments TEXT,
    UNIQUE (ticker, session)
);
CREATE TABLE IF NOT EXISTS evaluations (
    forecast_id INTEGER PRIMARY KEY REFERENCES forecasts(id), ticker TEXT NOT NULL, session TEXT NOT NULL,
    final INTEGER NOT NULL, updated_at TEXT NOT NULL, actual TEXT, errors TEXT,
    mae_pct REAL, naive_mae_pct REAL, close_err_pct REAL, low_err_pct REAL, high_err_pct REAL,
    direction_hit INTEGER, in_band_pct REAL
);
CREATE TABLE IF NOT EXISTS earnings (ticker TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY (ticker, ts));
CREATE INDEX IF NOT EXISTS evaluations_by_ticker ON evaluations (ticker, session);
"""

# columns added to databases made before them
ADDED = (("forecasts", "spike", "TEXT"), ("evaluations", "opening", "TEXT"))
JSON_COLS = ("spike", "opening", "raw", "naive", "final", "adjustments", "actual", "errors", "summary")


def _plain(x):
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def dumps(x) -> str:
    return json.dumps(_plain(x), separators=(",", ":"))


class DB:
    def __init__(self, path: Path = PATH):
        self.path = Path(path)
        self.lock = threading.RLock()  # one writer at a time; readers use their own connections
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            for table, col, kind in ADDED:
                if col not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    @staticmethod
    def _row(r: sqlite3.Row | None) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        for k in JSON_COLS:
            if k in d and isinstance(d[k], str):
                d[k] = json.loads(d[k])
        return d

    # ---------------------------------------------------------------- bars
    def upsert_bars(self, ticker: str, interval: str, df: pd.DataFrame) -> int:
        """Store bars (index: tz-aware timestamps; columns open/high/low/close/volume). Returns how many were written."""
        if df is None or df.empty:
            return 0
        ts = df.index.tz_convert("UTC").as_unit("s").asi8.astype("int64")  # the unit varies (pandas 3), so set it
        rows = [(ticker, interval, int(t), *(None if pd.isna(v) else float(v) for v in vals))
                for t, vals in zip(ts, df[["open", "high", "low", "close", "volume"]].itertuples(index=False))]
        with self.lock, self.connect() as con:
            first = int(ts.min())
            # The oldest new bar that is already stored tells whether Yahoo has re-adjusted the history (split or
            # dividend) since; if so, rescale every older stored bar the same way so the series stays continuous.
            old = con.execute("SELECT ts, close FROM bars WHERE ticker=? AND interval=? AND ts>=? ORDER BY ts LIMIT 1",
                              (ticker, interval, first)).fetchone()
            if old and old["close"]:
                new_close = float(df["close"].iloc[int((ts == old["ts"]).argmax())]) if (ts == old["ts"]).any() else None
                ratio = new_close / old["close"] if new_close else 1.0
                if math.isfinite(ratio) and ratio > 0 and abs(ratio - 1) > 1e-4:
                    con.execute("UPDATE bars SET open=open*?, high=high*?, low=low*?, close=close*?, volume=volume/? "
                                "WHERE ticker=? AND interval=? AND ts<?", (ratio,) * 5 + (ticker, interval, first))
            con.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?,?)", rows)
        return len(rows)

    def last_bar(self, ticker: str, interval: str) -> datetime | None:
        with self.connect() as con:
            r = con.execute("SELECT MAX(ts) AS ts FROM bars WHERE ticker=? AND interval=?", (ticker, interval)).fetchone()
        return None if r["ts"] is None else pd.Timestamp(r["ts"], unit="s", tz="UTC").tz_convert("America/New_York")

    def bars(self, ticker: str, interval: str, start: datetime | None = None, end: datetime | None = None) -> pd.DataFrame:
        """Stored bars between start (inclusive) and end (exclusive), indexed by New York time."""
        q, args = "SELECT ts, open, high, low, close, volume FROM bars WHERE ticker=? AND interval=?", [ticker, interval]
        if start is not None:
            q, args = q + " AND ts>=?", args + [int(start.timestamp())]
        if end is not None:
            q, args = q + " AND ts<?", args + [int(end.timestamp())]
        with self.connect() as con:
            df = pd.read_sql_query(q + " ORDER BY ts", con, params=args)
        idx = pd.to_datetime(df.pop("ts"), unit="s", utc=True).dt.tz_convert("America/New_York")
        df.index = pd.DatetimeIndex(idx, name="ts")
        return df

    def bar_tickers(self, interval: str) -> list[str]:
        with self.connect() as con:
            return [r["ticker"] for r in con.execute("SELECT DISTINCT ticker FROM bars WHERE interval=? ORDER BY ticker",
                                                     (interval,))]

    # ---------------------------------------------------------------- earnings
    def save_earnings(self, ticker: str, times: list[datetime], now: datetime) -> None:
        """Past dates are kept for good; future ones are replaced, since companies move them."""
        if not times:
            return
        with self.lock, self.connect() as con:
            con.execute("DELETE FROM earnings WHERE ticker=? AND ts>=?", (ticker, int(now.timestamp())))
            con.executemany("INSERT OR IGNORE INTO earnings VALUES (?,?)", [(ticker, int(t.timestamp())) for t in times])

    def earnings(self, ticker: str) -> list[datetime]:
        with self.connect() as con:
            rows = con.execute("SELECT ts FROM earnings WHERE ticker=? ORDER BY ts", (ticker,)).fetchall()
        return [pd.Timestamp(r["ts"], unit="s", tz="UTC").tz_convert("America/New_York").to_pydatetime() for r in rows]

    # ---------------------------------------------------------------- tracked stocks
    def tracked(self) -> list[dict]:
        with self.connect() as con:
            return [dict(r) for r in con.execute("SELECT * FROM tracked ORDER BY added_at")]

    def track(self, ticker: str, name: str) -> None:
        with self.lock, self.connect() as con:
            con.execute("INSERT OR IGNORE INTO tracked VALUES (?,?,?)",
                        (ticker, name, datetime.now().isoformat(timespec="seconds")))

    def untrack(self, ticker: str) -> bool:
        """Stops tracking. The stock's forecasts, errors and bars are kept, so tracking it again picks up its history."""
        with self.lock, self.connect() as con:
            return con.execute("DELETE FROM tracked WHERE ticker=?", (ticker,)).rowcount > 0

    # ---------------------------------------------------------------- models
    def save_model(self, ticker: str, session: str, path: str, summary: dict) -> int:
        with self.lock, self.connect() as con:
            con.execute("INSERT OR REPLACE INTO models (ticker, session, trained_at, path, n_sessions, data_from, data_to,"
                        " summary) VALUES (?,?,?,?,?,?,?,?)",
                        (ticker, session, summary["trained_at"], path, summary["n_sessions"], summary["data_from"],
                         summary["data_to"], dumps(summary)))
            return con.execute("SELECT id FROM models WHERE ticker=? AND session=?", (ticker, session)).fetchone()["id"]

    def model(self, ticker: str, session: str | None = None) -> dict | None:
        """The model trained for a session, else the latest one before it."""
        with self.connect() as con:
            if session:
                r = con.execute("SELECT * FROM models WHERE ticker=? AND session<=? ORDER BY session DESC LIMIT 1",
                                (ticker, session)).fetchone()
            else:
                r = con.execute("SELECT * FROM models WHERE ticker=? ORDER BY session DESC LIMIT 1", (ticker,)).fetchone()
        return self._row(r)

    def model_by_id(self, model_id: int | None) -> dict | None:
        if model_id is None:
            return None
        with self.connect() as con:
            return self._row(con.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone())

    # ---------------------------------------------------------------- forecasts
    def add_forecast(self, f: dict) -> dict:
        """Lock a forecast. A session's first forecast wins: a second call returns the one already stored."""
        with self.lock, self.connect() as con:
            con.execute("INSERT OR IGNORE INTO forecasts (ticker, session, made_at, late, model_id, prev_close, pm_price,"
                        " pm_time, raw, naive, final, adjustments, spike) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f["ticker"], f["session"], f["made_at"], int(f["late"]), f.get("model_id"), f["prev_close"],
                         f["pm_price"], f.get("pm_time"), dumps(f["raw"]), dumps(f["naive"]), dumps(f["final"]),
                         dumps(f["adjustments"]), dumps(f["spike"]) if f.get("spike") else None))
        return self.forecast(f["ticker"], f["session"])

    def forecast(self, ticker: str, session: str) -> dict | None:
        with self.connect() as con:
            return self._row(con.execute("SELECT * FROM forecasts WHERE ticker=? AND session=?",
                                         (ticker, session)).fetchone())

    def unfinished(self, before: str | None = None) -> list[dict]:
        """Forecasts whose day hasn't been scored as final yet (before a session, when given)."""
        q = ("SELECT f.* FROM forecasts f LEFT JOIN evaluations e ON e.forecast_id=f.id "
             "WHERE (e.final IS NULL OR e.final=0)")
        args: list = []
        if before:
            q, args = q + " AND f.session<?", [before]
        with self.connect() as con:
            return [self._row(r) for r in con.execute(q + " ORDER BY f.session", args)]

    # ---------------------------------------------------------------- evaluations
    def save_evaluation(self, forecast: dict, ev: dict) -> None:
        with self.lock, self.connect() as con:
            con.execute("INSERT OR REPLACE INTO evaluations (forecast_id, ticker, session, final, updated_at, actual,"
                        " errors, mae_pct, naive_mae_pct, close_err_pct, low_err_pct, high_err_pct, direction_hit,"
                        " in_band_pct, opening) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (forecast["id"], forecast["ticker"], forecast["session"], int(ev["final"]),
                         datetime.now().isoformat(timespec="seconds"), dumps(ev["actual"]), dumps(ev["errors"]),
                         ev.get("mae_pct"), ev.get("naive_mae_pct"), ev.get("close_err_pct"), ev.get("low_err_pct"),
                         ev.get("high_err_pct"), None if ev.get("direction_hit") is None else int(ev["direction_hit"]),
                         ev.get("in_band_pct"), dumps(ev["opening"]) if ev.get("opening") else None))

    def evaluation(self, forecast_id: int) -> dict | None:
        with self.connect() as con:
            return self._row(con.execute("SELECT * FROM evaluations WHERE forecast_id=?", (forecast_id,)).fetchone())

    def history(self, ticker: str, before: str | None = None, limit: int = 60, final_only: bool = True) -> list[dict]:
        """A stock's scored days, newest first, each with its forecast (what the next model learns from)."""
        q = ("SELECT e.*, f.raw AS f_raw, f.naive AS f_naive, f.final AS f_final, f.late AS late, f.made_at AS made_at,"
             " f.pm_price AS pm_price, f.prev_close AS prev_close, f.adjustments AS f_adjustments,"
             " f.spike AS f_spike "
             "FROM evaluations e JOIN forecasts f ON f.id=e.forecast_id WHERE e.ticker=?")
        args: list = [ticker]
        if final_only:
            q += " AND e.final=1"
        if before:
            q, args = q + " AND e.session<?", args + [before]
        with self.connect() as con:
            rows = con.execute(q + " ORDER BY e.session DESC LIMIT ?", args + [limit]).fetchall()
        out = []
        for r in rows:
            d = self._row(r)
            for k, name in (("f_raw", "raw"), ("f_naive", "naive"), ("f_final", "predicted"),
                            ("f_adjustments", "adjustments"), ("f_spike", "spike")):
                v = d.pop(k)
                d[name] = json.loads(v) if v else None
            d["sigma"] = (d["spike"] or {}).get("sigma")
            out.append(d)
        return out
