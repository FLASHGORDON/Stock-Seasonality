"""The predictor's day: train once and lock each tracked stock's forecast before the open, follow the real price
against it, score the day after the close, and keep all of it in the database for the next morning's model.

A forecast is made once per stock per session and never changes. It's locked at 09:25 ET from the last pre-market
trade. When the app wasn't running then, it's locked at the first chance later that day ("late"), still from
pre-open information only: the model is trained on the days before, and the pre-market price is the last trade
before 09:30. Before 09:25 the page shows a preview that is not stored.

Started by the dashboard server (web.app.start_background). PREDICTOR=off in .env turns the background loop off.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from seasonality.config.paths import CACHE_DIR
from seasonality.predictor import calendar as C
from seasonality.predictor import data as D
from seasonality.predictor import events as E
from seasonality.predictor import model as M
from seasonality.predictor import spikes as S
from seasonality.predictor.db import DB

log = logging.getLogger(__name__)

MARKET = "SPY"
VIX = "^VIX"
VIX_DAYS = 1500
MAX_TRACKED = 12
LIVE_TTL = 30            # seconds a live minute-bar download is reused
PREVIEW_TTL = 5 * 60     # ... and an unstored pre-09:25 preview
TICK = 60                # the background loop's step
LEARN_DAYS = 30          # tracked days that correct the next forecast
MODEL_DIR = CACHE_DIR / "predictor" / "models"


def enabled() -> bool:
    return os.environ.get("PREDICTOR", "on").strip().lower() not in ("off", "0", "false", "no")


def valid_ticker(t: str) -> bool:
    """US-listed symbols only: the model is built around NYSE/Nasdaq hours (BRK-B style classes allowed)."""
    return bool(t) and len(t) <= 10 and t[0].isalpha() and all(c.isalnum() or c == "-" for c in t)


class Predictor:
    def __init__(self, db: DB | None = None, source=D, model_dir: Path = MODEL_DIR, clock=C.now_et):
        self.db = db or DB()
        self.source = source      # .bars(ticker, interval, days) and .name(ticker), as in predictor.data
        self.model_dir = Path(model_dir)
        self.clock = clock
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._refreshed: set[tuple[str, date]] = set()
        self._sessions: dict[str, tuple] = {}
        self._live: dict[tuple[str, date], tuple[float, pd.DataFrame]] = {}
        self._preview: dict[tuple[str, date], tuple[float, dict]] = {}
        self.thread: threading.Thread | None = None
        self.last_tick: str | None = None
        self.last_error: str | None = None

    def _lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    # ---------------------------------------------------------------- price history
    def _top_up(self, ticker: str, session: date) -> None:
        """Add the hourly bars since the last download, once per session."""
        with self._lock(f"hourly:{ticker}"):
            if (ticker, session) not in self._refreshed:
                last = self.db.last_bar(ticker, "1h")
                days = D.MAX_HOURLY_DAYS if last is None else min(
                    D.MAX_HOURLY_DAYS, (self.clock().date() - last.date()).days + 3)
                if self.db.upsert_bars(ticker, "1h", self.source.bars(ticker, "1h", days)):
                    self._refreshed.add((ticker, session))  # a failed download is retried on the next call

    def _sessions_before(self, ticker: str, session: date) -> pd.DataFrame:
        """Daily sessions built only from bars before the session's open: nothing the forecast couldn't have known."""
        self._top_up(ticker, session)
        return self._stored_sessions(ticker, session)

    def _stored_sessions(self, ticker: str, session: date) -> pd.DataFrame:
        """The same from the database alone. Kept in memory: every stock's model trains on all of them."""
        with self._lock(f"sessions:{ticker}"):  # the widget opens every stock at once: build each one's days once
            last = self.db.last_bar(ticker, "1h")
            hit = self._sessions.get(ticker)
            if hit and hit[0] == (session, last):
                return hit[1]
            s = M.sessions(self.db.bars(ticker, "1h", end=C.at(session, C.OPEN)))
            s = s[s.index < session] if not s.empty else s
            self._sessions[ticker] = ((session, last), s)
            return s

    # ---------------------------------------------------------------- volatility: events, VIX and every stored stock
    def _earnings(self, ticker: str, session: date) -> list[datetime]:
        """The stock's report times, asked from Yahoo once per session."""
        if ticker == MARKET:
            return []
        with self._lock(f"earnings:{ticker}"):
            if (f"earnings:{ticker}", session) not in self._refreshed:
                self.db.save_earnings(ticker, self.source.earnings(ticker), self.clock())
                self._refreshed.add((f"earnings:{ticker}", session))
        return self.db.earnings(ticker)

    def _vix(self, session: date) -> pd.Series:
        """VIX closes before the session, by day."""
        with self._lock("vix"):
            if (VIX, session) not in self._refreshed:
                last = self.db.last_bar(VIX, "1d")
                days = VIX_DAYS if last is None else (self.clock().date() - last.date()).days + 5
                self.db.upsert_bars(VIX, "1d", self.source.bars(VIX, "1d", days))
                self._refreshed.add((VIX, session))
        v = self.db.bars(VIX, "1d", end=C.at(session, "00:00"))["close"].dropna()
        return pd.Series(v.to_numpy(float), index=pd.Index(v.index.date))

    def _spike_model(self, ticker: str, session: date) -> dict | None:
        """The volatility model, trained on every stock with hourly bars in the database. None when it can't be."""
        try:
            vix, pool = self._vix(session), {}
            for t in sorted({ticker, MARKET, *self.db.bar_tickers("1h")}):
                s = self._stored_sessions(t, session)
                if not s.empty:
                    pool[t] = S.frame(s, self._earnings(t, session), vix)
            return S.train(pool, ticker)
        except Exception:
            log.exception("Predictor: no volatility model for %s", ticker)
            return None

    def _spike(self, model: dict, ticker: str, session: date, pm: float | None) -> dict | None:
        if not model.get("spike"):
            return None
        earnings = self._earnings(ticker, session)
        f = S.frame(self._stored_sessions(ticker, session), earnings, self._vix(session), session, pm)
        return S.forecast(model["spike"], f, E.on(session, earnings))

    def events(self, ticker: str, session: date) -> dict:
        """The scheduled events ahead of a session, and how the stock's past ones went."""
        earnings = self._earnings(ticker, session)
        return {"today": E.on(session, earnings), "next": E.upcoming(earnings, session),
                "past": E.reactions(self._stored_sessions(ticker, session), earnings)}

    def day_bars(self, ticker: str, session: date) -> tuple[pd.DataFrame, int]:
        """One session's bars from 04:00 to 20:00 ET and their length in minutes: live 1-minute bars while they're
        recent, else the stored 5-minute bars, else Yahoo's 5-minute bars (kept 60 days), else the stored hourly ones."""
        now = self.clock()
        age = (now.date() - session).days
        start, end = C.at(session, "04:00"), C.at(session, "20:00")
        finished = now >= C.at(session, C.close_time(session)) + C.FINAL_AFTER
        stored = self.db.bars(ticker, "5m", start, end)
        if finished and not stored.empty:
            return stored, 5
        if age < D.MAX_1M_DAYS - 1:
            hit = self._live.get((ticker, session))
            if hit and self.clock().timestamp() - hit[0] < LIVE_TTL:
                return hit[1], 1
            df = self.source.bars(ticker, "1m", age + 2)
            df = df[(df.index >= start) & (df.index < end)]
            if not df.empty:
                self._live[(ticker, session)] = (self.clock().timestamp(), df)
                return df, 1
        if not stored.empty:
            return stored, 5
        if age <= D.MAX_5M_DAYS:
            df = self.source.bars(ticker, "5m", age + 2)
            df = df[(df.index >= start) & (df.index < end)]
            if not df.empty:
                if finished:
                    self.db.upsert_bars(ticker, "5m", df)
                return df, 5
        return self.db.bars(ticker, "1h", start, end), 60

    def _premarket(self, ticker: str, session: date, now: datetime) -> tuple[float | None, str | None]:
        """The last pre-market trade on the session's morning, before `now` and before the open."""
        bars, _ = self.day_bars(ticker, session)
        cut = min(now, C.at(session, C.OPEN))
        pre = bars[(bars.index >= C.at(session, C.PREMARKET)) & (bars.index < cut)].dropna(subset=["close"])
        if pre.empty:
            return None, None
        return float(pre["close"].iloc[-1]), pre.index[-1].strftime("%H:%M")  # the bar the last trade was in

    # ---------------------------------------------------------------- the model
    def model_for(self, ticker: str, session: date) -> tuple[dict, dict]:
        """The model for this session: trained once (on every complete day before it), saved, and reused all day."""
        with self._lock(f"model:{ticker}"):
            row = self.db.model(ticker, session.isoformat())
            old = self._load(row)
            if old and row["session"] == session.isoformat():
                return old, row
            try:
                model = M.train(self._sessions_before(ticker, session), self._sessions_before(MARKET, session),
                                session, ticker)
                M.with_spikes(model, self._spike_model(ticker, session))
            except M.NotEnoughData:
                if old:  # e.g. Yahoo is down: yesterday's model still works
                    log.warning("Predictor: %s retrain failed, using the model from %s", ticker, row["session"])
                    return old, row
                raise
            path = M.save(model, self.model_dir)
            return model, self.db.model_by_id(self.db.save_model(ticker, session.isoformat(), str(path),
                                                                 M.summary(model)))

    @staticmethod
    def _load(row: dict | None) -> dict | None:
        """A saved model, or None when its file is gone or from an older version of the app (it's then retrained)."""
        if not row or not Path(row["path"]).exists():
            return None
        try:
            return M.load(row["path"])
        except ValueError:
            return None

    def build(self, ticker: str, session: date, now: datetime) -> dict:
        """A forecast for the session from what was known before its open (not stored)."""
        model, mrow = self.model_for(ticker, session)
        stock, market = self._sessions_before(ticker, session), self._sessions_before(MARKET, session)
        pm, pm_time = self._premarket(ticker, session, now)
        mpm, _ = self._premarket(MARKET, session, now)
        f = M.features(stock, market, [session], {session: pm} if pm else {}, {session: mpm} if mpm else {})
        x = f.iloc[0]
        if x[list(M.FEATURES)].isna().any():
            raise ValueError(f"Not enough recent history for {ticker} to forecast {session}")
        adj = M.corrections(model, self.db.history(ticker, before=session.isoformat(), limit=LEARN_DAYS))
        spike = self._spike(model, ticker, session, pm)
        pred = M.predict(model, x.to_dict(), adj, spike)
        ref = float(x["ref"])
        px = M.prices(pred, ref)
        return {
            "ticker": ticker, "session": session.isoformat(), "made_at": now.isoformat(timespec="seconds"),
            "late": now >= C.at(session, C.OPEN), "model_id": mrow["id"], "prev_close": float(x["prev_close"]),
            "pm_price": ref, "pm_time": pm_time if pm else None,
            "raw": {k: v["raw"] for k, v in pred.items()}, "naive": {k: v["naive"] for k, v in pred.items()},
            "final": {k: {**px[k], "y": pred[k]["y"], "sigma": pred[k]["sigma"]} for k in pred},
            "adjustments": adj, "spike": spike,
        }

    def lock(self, ticker: str, session: date, now: datetime | None = None) -> dict:
        """Make and store the session's forecast, unless it already has one (the first forecast stands)."""
        now = now or self.clock()
        with self._lock(f"forecast:{ticker}"):
            have = self.db.forecast(ticker, session.isoformat())
            if have:
                return have
            f = self.db.add_forecast(self.build(ticker, session, now))
            log.info("Predictor: locked %s for %s%s", ticker, session, " (late)" if f["late"] else "")
            return f

    def preview(self, ticker: str, session: date, now: datetime) -> dict:
        hit = self._preview.get((ticker, session))
        if hit and self.clock().timestamp() - hit[0] < PREVIEW_TTL:
            return hit[1]
        f = self.build(ticker, session, now)
        self._preview[(ticker, session)] = (self.clock().timestamp(), f)
        return f

    # ---------------------------------------------------------------- scoring
    def finalize(self, f: dict, now: datetime | None = None) -> dict | None:
        """Score a finished day and store it with its 5-minute bars. None while the day's bars aren't available."""
        now = now or self.clock()
        session = date.fromisoformat(f["session"])
        bars, step = self.day_bars(f["ticker"], session)
        if step == 1 and (now.date() - session).days <= D.MAX_5M_DAYS:  # keep 5-minute bars for replaying the day
            five = self.source.bars(f["ticker"], "5m", (now.date() - session).days + 2)
            five = five[(five.index >= C.at(session, "04:00")) & (five.index < C.at(session, "20:00"))]
            if not five.empty:
                self.db.upsert_bars(f["ticker"], "5m", five)
        reg = bars[(bars.index >= C.at(session, C.OPEN)) & (bars.index < C.at(session, C.close_time(session)))]
        if reg.empty:
            return None
        ev = M.score(f, bars, now, final=True)
        self.db.save_evaluation(f, ev)
        return ev

    def tick(self, now: datetime | None = None) -> dict:
        """One step of the background loop: lock today's missing forecasts, score finished days."""
        now = now or self.clock()
        ph, today = C.phase(now), now.date()
        locked, scored = [], []
        if ph["phase"] in ("premarket", "open", "after") and not C.early_close(today):
            for t in self.db.tracked():
                if not self.db.forecast(t["ticker"], today.isoformat()):
                    try:
                        self.lock(t["ticker"], today, now)
                        locked.append(t["ticker"])
                    except Exception as e:
                        log.warning("Predictor: couldn't forecast %s: %s", t["ticker"], e)
        for f in self.db.unfinished():
            s = date.fromisoformat(f["session"])
            if now >= C.at(s, C.close_time(s)) + C.FINAL_AFTER:
                try:
                    if self.finalize(f, now):
                        scored.append(f"{f['ticker']} {f['session']}")
                except Exception as e:
                    log.warning("Predictor: couldn't score %s %s: %s", f["ticker"], f["session"], e)
        self.last_tick = now.isoformat(timespec="seconds")
        return {"locked": locked, "scored": scored}

    # ---------------------------------------------------------------- tracked stocks
    def track(self, ticker: str) -> dict:
        ticker = ticker.strip().upper()
        if not valid_ticker(ticker):
            raise ValueError("Pick a US-listed stock or ETF by its ticker (for example NVDA)")
        known = {t["ticker"] for t in self.db.tracked()}
        if ticker not in known:
            if len(known) >= MAX_TRACKED:
                raise ValueError(f"You can track up to {MAX_TRACKED} stocks; remove one first")
            name = self.source.name(ticker)
            if name is None:
                raise LookupError(f"Yahoo doesn't know {ticker} as a US stock or ETF")
            self.db.track(ticker, name)
        return {"tracked": self.db.tracked()}

    def untrack(self, ticker: str) -> bool:
        return self.db.untrack(ticker.strip().upper())

    def tracked(self) -> list[dict]:
        """Tracked stocks with the current session's forecast at a glance (database only, no downloads)."""
        now = self.clock()
        today = now.date()
        session = today if C.is_trading_day(today) else C.previous_trading_day(today)
        out = []
        for t in self.db.tracked():
            f = self.db.forecast(t["ticker"], session.isoformat())
            ev = self.db.evaluation(f["id"]) if f else None
            out.append({**t, "session": session.isoformat(), "locked": bool(f), "late": bool(f and f["late"]),
                        "pm_price": f and f["pm_price"],
                        "close": f and f["final"]["16:00"]["price"], "low": f and f["final"]["low"]["price"],
                        "final": bool(ev and ev["final"]), "mae_pct": ev and ev["mae_pct"]})
        return out

    # ---------------------------------------------------------------- the page
    def view(self, ticker: str, day: date | None = None) -> dict:
        ticker = ticker.strip().upper()
        now = self.clock()
        ph, today = C.phase(now), now.date()
        session = day or (today if C.is_trading_day(today) else C.previous_trading_day(today))
        mine = next((t for t in self.db.tracked() if t["ticker"] == ticker), None)
        out = {"ticker": ticker, "name": mine and mine["name"], "tracked": bool(mine), "clock": ph, "session": session.isoformat(), "is_today": session == today,
               "close": C.close_time(session).strftime("%H:%M"), "early_close": C.early_close(session),
               "forecast_at": C.FORECAST_AT.strftime("%H:%M"), "status": "none", "error": None}
        f = self.db.forecast(ticker, session.isoformat())
        try:
            if f is None and session == today and not C.early_close(session):
                if ph["phase"] == "before" or not mine:  # only tracked stocks get stored forecasts
                    f, out["status"] = self.preview(ticker, session, now), "preview"
                elif ph["phase"] in ("premarket", "open", "after"):
                    f = self.lock(ticker, session, now)
        except (M.NotEnoughData, ValueError) as e:
            out["status"], out["error"] = "error", str(e)
        if f is not None and out["status"] != "preview":
            out["status"] = "locked"
        if C.early_close(session) and f is None:
            out["status"] = "early_close"

        bars, step = self.day_bars(ticker, session)
        out["actual"] = _line(bars, step)
        out["prev_close"] = f["prev_close"] if f else None
        out["forecast"] = _forecast_payload(f) if f else None
        if f is not None:
            final = now >= C.at(session, C.close_time(session)) + C.FINAL_AFTER
            stored = self.db.evaluation(f["id"]) if f.get("id") else None
            if final and f.get("id") and not (stored and stored["final"]):
                self.finalize(f, now)
                bars, step = self.day_bars(ticker, session)
                out["actual"] = _line(bars, step)
            out["deviation"] = _deviation(f, bars, now, final)
        else:
            out["deviation"] = None
        model_row = self.db.model_by_id(f.get("model_id")) if f else self.db.model(ticker)
        out["model"] = model_row and {**model_row["summary"], "path": model_row["path"], "id": model_row["id"]}
        out["events"] = self._events_for_view(ticker, session)
        history = self.db.history(ticker, limit=120)
        out["history"] = [_history_row(h) for h in history]
        out["summary"] = _summary(history)
        out["next_session"] = (C.next_trading_day(today).isoformat() if ph["phase"] == "after"
                               else ph["session"] if ph["phase"] == "closed" else None)
        return out

    def _events_for_view(self, ticker: str, session: date) -> dict | None:
        try:
            return self.events(ticker, session)
        except Exception as e:  # extra information: never in the way of the forecast
            log.warning("Predictor: no events for %s: %s", ticker, e)
            return None

    # ---------------------------------------------------------------- background loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, name="predictor", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while True:
            try:
                self.tick()
                self.last_error = None
            except Exception as e:
                log.exception("Predictor tick failed")
                self.last_error = f"{type(e).__name__}: {e}"
            time.sleep(TICK)

    def status(self) -> dict:
        return {"enabled": enabled(), "running": bool(self.thread and self.thread.is_alive()),
                "last_tick": self.last_tick, "last_error": self.last_error, "max_tracked": MAX_TRACKED,
                "database": str(self.db.path), "models": str(self.model_dir)}


# ---------------------------------------------------------------- payload helpers
def _minute(ts: pd.Timestamp) -> float:
    return ts.hour * 60 + ts.minute + ts.second / 60


def _line(bars: pd.DataFrame, step: int) -> dict:
    """The day's price for the chart: [minute after midnight ET, price], each bar at its close; the open at 09:30."""
    b = bars.dropna(subset=["close"])
    pts = []
    for ts, o, c in zip(b.index, b["open"], b["close"]):
        m = _minute(ts)
        if m == C.minute("09:30"):
            pts.append([m, round(float(o), 4)])
        pts.append([m + step, round(float(c), 4)])
    last = pts[-1] if pts else None
    return {"step": step, "points": pts, "last": last and last[1], "last_minute": last and last[0]}


def _forecast_payload(f: dict) -> dict:
    fin = f["final"]
    path = [{"t": cp, "minute": C.minute(cp), **{k: fin[cp][k] for k in ("price", "lo", "hi", "naive")}}
            for cp in M.PATH_TARGETS]
    return {"made_at": f["made_at"], "late": bool(f["late"]), "stored": bool(f.get("id")), "pm_price": f["pm_price"],
            "pm_time": f["pm_time"], "prev_close": f["prev_close"], "path": path,
            "low": {k: fin["low"][k] for k in ("price", "lo", "hi", "naive")},
            "high": {k: fin["high"][k] for k in ("price", "lo", "hi", "naive")},
            "adjustments": f["adjustments"], "spike": _spike_payload(f)}


def _spike_payload(f: dict) -> dict | None:
    """The opening-spike forecast in prices and percentages."""
    s, ref = f.get("spike"), f["pm_price"]
    if not s:
        return None
    pct = lambda y: math.expm1(y) * 100  # noqa: E731
    case = lambda c: {"peak": ref * math.exp(c["peak"]), "peak_pct": pct(c["peak"]),  # noqa: E731
                      "path": [{"minute": m, "price": ref * math.exp(y)} for m, y in c["path"]]}
    return {"odds": s["odds"], "normal_odds": s["normal_odds"], "up": s["up"], "down": s["down"], "size_pct": pct(s["size"]),
            "day_ratio": s["day_ratio"], "events": s["events"], "why": s["why"],
            "hours": [{"t": h["t"], "minute": C.minute(h["t"]), "range_pct": pct(h["range"]), "normal_pct": pct(h["normal"]),
                       "ratio": h["ratio"]} for h in s["hours"]],
            "up_case": case(s["up_case"]), "down_case": case(s["down_case"])}


def _interp(path: list[dict], minute: float, key: str) -> float | None:
    """The forecast between checkpoints, interpolated in log price."""
    xs = [p["minute"] for p in path]
    if not (xs[0] <= minute <= xs[-1]):
        return None
    return float(np.exp(np.interp(minute, xs, [math.log(p[key]) for p in path])))


def _deviation(f: dict, bars: pd.DataFrame, now: datetime, final: bool) -> dict:
    ev = M.score(f, bars, now, final)
    path = _forecast_payload(f)["path"]
    session = date.fromisoformat(f["session"])
    reg = bars[(bars.index >= C.at(session, C.OPEN)) & (bars.index < C.at(session, C.close_time(session)))]
    reg = reg.dropna(subset=["close"])
    current = None
    if not reg.empty:
        m = _minute(reg.index[-1]) + 1
        price = float(reg["close"].iloc[-1])
        exp_ = _interp(path, min(m, path[-1]["minute"]), "price")
        lo, hi = _interp(path, min(m, path[-1]["minute"]), "lo"), _interp(path, min(m, path[-1]["minute"]), "hi")
        current = {"minute": m, "price": price, "predicted": exp_,
                   "err_pct": (price / exp_ - 1) * 100 if exp_ else None,
                   "in_band": bool(lo <= price <= hi) if lo else None,
                   "from_ref_pct": (price / f["pm_price"] - 1) * 100}
    return {**{k: v for k, v in ev.items() if k != "actual"}, "now": current}


def _history_row(h: dict) -> dict:
    ref, act, pred = h["pm_price"], h.get("actual") or {}, h.get("predicted") or {}
    px = lambda k: ref * math.exp(act[k]) if act.get(k) is not None else None  # noqa: E731
    return {"session": h["session"], "late": bool(h["late"]), "pm_price": ref,
            "predicted_close": pred.get("16:00", {}).get("price"), "actual_close": px("16:00"),
            "predicted_low": pred.get("low", {}).get("price"), "actual_low": px("low"),
            "mae_pct": h["mae_pct"], "naive_mae_pct": h["naive_mae_pct"], "close_err_pct": h["close_err_pct"],
            "low_err_pct": h["low_err_pct"], "high_err_pct": h["high_err_pct"],
            "direction_hit": None if h["direction_hit"] is None else bool(h["direction_hit"]),
            "in_band_pct": h["in_band_pct"], "opening": h.get("opening")}


def _mean(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return float(np.mean(xs)) if xs else None


def _summary(history: list[dict]) -> dict:
    """How the tracked days went overall."""
    n = len(history)
    dirs = [h["direction_hit"] for h in history if h["direction_hit"] is not None]
    beat = [h["mae_pct"] < h["naive_mae_pct"] for h in history if h["mae_pct"] is not None and h["naive_mae_pct"] is not None]
    opens = [h["opening"] for h in history if (h.get("opening") or {}).get("done")]
    return {"days": n,
            "spike_days": len(opens), "spikes": sum(o["spike"] in ("up", "down") for o in opens),
            "spikes_expected": float(sum(o["odds"] for o in opens)) if opens else None,
            "mae_pct": _mean(h["mae_pct"] for h in history),
            "naive_mae_pct": _mean(h["naive_mae_pct"] for h in history),
            "close_abs_err_pct": _mean(abs(h["close_err_pct"]) if h["close_err_pct"] is not None else None for h in history),
            "low_abs_err_pct": _mean(abs(h["low_err_pct"]) if h["low_err_pct"] is not None else None for h in history),
            "high_abs_err_pct": _mean(abs(h["high_err_pct"]) if h["high_err_pct"] is not None else None for h in history),
            "direction_hit_pct": float(np.mean(dirs) * 100) if dirs else None,
            "beat_naive_pct": float(np.mean(beat) * 100) if beat else None,
            "in_band_pct": _mean(h["in_band_pct"] for h in history)}


_predictor: Predictor | None = None
_guard = threading.Lock()


def get() -> Predictor:
    global _predictor
    with _guard:
        if _predictor is None:
            _predictor = Predictor()
        return _predictor


def start() -> bool:
    if not enabled():
        log.info("Predictor is off (PREDICTOR=off)")
        return False
    get().start()
    return True
