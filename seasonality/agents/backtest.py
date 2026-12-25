"""Replay the agents over recent trading days: main.py agents-backtest.

Each morning is rebuilt from what was known then: closes to the day before plus that day's open (standing in for the
live price), and SEC filings made before that day. Orders fill at the open and values are taken at the close, by the
same wallet rules as live. The rules agents and the benchmark decide every day; to save requests, Claude decides on a
few evenly spread days and holds in between.

What it can't rebuild: old headlines (Claude gets none) and the stock list, which is today's large caps and your saved stocks. So it
flatters every agent that picks stocks. The result goes to its own file, never into the live agents' record.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pandas as pd
import yfinance as yf

from seasonality.agents import book as B
from seasonality.agents import brain as BR
from seasonality.agents import market as M
from seasonality.analyst.store import plain
from seasonality.config.paths import CACHE_DIR
from seasonality.market.prices import fetch_prices
from seasonality.predictor import calendar as C

log = logging.getLogger(__name__)

NAME = "agents_backtest.json"
SPARE_CALLS = 2     # retries allowed over the whole run


def load(folder: Path = CACHE_DIR) -> dict | None:
    try:
        d = json.loads((folder / NAME).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("agents"), dict) else None
    except (OSError, ValueError):
        return None


def save(out: dict, folder: Path = CACHE_DIR) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{NAME}.tmp"
    tmp.write_text(json.dumps(plain(out), indent=1), encoding="utf-8")
    os.replace(tmp, folder / NAME)


def spread(days: int, n: int) -> list[int]:
    """n decision days, evenly spread from the first one: 30 days, 6 decisions -> 0, 5, 10, 15, 20, 25."""
    return sorted({i * days // n for i in range(min(n, days))})


# ---------------------------------------------------------------- one morning, as it was known
def morning_series(adjusted: pd.Series, bars: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """The price series the app would have had that morning: earlier closes, adjusted for dividends up to that day and
    not for later ones, then the day's open as the live price."""
    if day not in bars.index or day not in adjusted.index or pd.isna(bars.at[day, "Open"]):
        return None
    past = adjusted[adjusted.index < day].dropna() * (bars.at[day, "Close"] / adjusted[day])
    return pd.concat([past, pd.Series({day: float(bars.at[day, "Open"])})])


class History:
    """Everything the replay needs, downloaded once."""

    def __init__(self, days: int):
        tickers = M.universe(set())
        self.prices = fetch_prices([*tickers, M.BENCHMARK], 5)
        spy = self.prices[M.BENCHMARK].dropna()
        now = C.now_et()   # a session still trading isn't finished: leave it out
        done = [d for d in spy.index if d.date() < now.date()
                or (d.date() == now.date() and now >= C.at(d.date(), C.close_time(d.date())) + C.FINAL_AFTER)]
        self.days = done[-days:]
        self.tickers = [t for t in [*tickers, M.BENCHMARK] if t in self.prices]
        self.names = M.names_for(self.tickers)
        raw = yf.download(self.tickers, start=(self.days[0] - pd.Timedelta(days=5)).date().isoformat(), auto_adjust=False,
                          actions=True, progress=False, threads=True)
        self.bars = {t: raw.xs(t, axis=1, level=1) for t in self.tickers if ("Close", t) in raw.columns}
        self._sec: dict[tuple, dict] = {}
        self._lock = threading.Lock()

    def fund(self, ticker: str, day) -> dict:
        from seasonality.sec import edgar as SD
        with self._lock:
            hit = self._sec.get((ticker, day))
        if hit is None:
            hit = SD.fundamentals(ticker, asof=day)
            with self._lock:
                self._sec[(ticker, day)] = hit
        return hit

    def morning(self, day: pd.Timestamp) -> dict:
        rows = [r for t in self.tickers if t in self.bars and (r := M.metrics(
            t, self.names[t], morning_series(self.prices[t], self.bars[t], day)))]
        market = next((r for r in rows if r["ticker"] == M.BENCHMARK), None)
        rows = [r for r in rows if r["ticker"] != M.BENCHMARK]
        return {"rows": rows, "by": {r["ticker"]: r for r in rows}, "market": market, "news": []}

    def with_filings(self, data: dict, held: set[str], day) -> dict:
        """What Claude sees also has the SEC numbers of the best Favorable stocks and of its holdings (market.gather)."""
        want = {r["ticker"] for s in M.STYLES for r in M.ranked(data["rows"], s, M.SEC_N)} | held
        rows = [{**r, "fundamentals": r["fundamentals"] or self.fund(r["ticker"], day)} if r["ticker"] in want else r
                for r in data["rows"]]
        return {**data, "rows": rows, "by": {r["ticker"]: r for r in rows}}

    def quotes(self, tickers, day: pd.Timestamp, field: str) -> dict[str, dict]:
        """Yahoo's bars are already on today's split basis, so only dividends are passed on."""
        out = {}
        for t in tickers:
            b = self.bars.get(t)
            if b is None or day not in b.index or pd.isna(b.at[day, field]):
                continue
            div = float(b.at[day, "Dividends"] or 0)
            iso = day.date().isoformat()
            out[t] = {"price": float(b.at[day, field]), "date": iso, "splits": [], "dividends": [(iso, div)] if div > 0 else []}
        return out


# ---------------------------------------------------------------- the replay
class Calls:
    """Counts Claude requests, so a run never makes more than it said."""

    def __init__(self, ask, backend: str, limit: int):
        self.ask, self.backend, self.limit, self.n, self.lock = ask, backend, limit, 0, threading.Lock()

    def __call__(self, text: str) -> tuple[dict, dict]:
        for last in (False, True):
            with self.lock:
                if self.n >= self.limit:
                    raise BR.BrainError("the backtest's limit of Claude requests is used up")
                self.n += 1
            try:
                return self.ask(self.backend, text)
            except BR.BrainError:
                if last:
                    raise


def replay(id_: str, spec: dict, hist, mornings: list[dict], claude_days: list[int], cash: float, calls: Calls) -> dict:
    """One agent from its starting cash to the last close."""
    agent = B.new_agent(id_, cash, hist.days[0].date())
    agent["bench_base"] = cash
    for i, ts in enumerate(hist.days):
        day, today = ts.date(), ts.date().isoformat()
        B.update_prices(agent, hist.quotes(agent["positions"], ts, "Open"))
        answer, meta, data = None, {"by": spec["by"]}, mornings[i]
        if spec["by"] == "benchmark":
            if i == 0:
                answer = {"summary": "Buying SPY to hold.", "orders": [
                    {"action": "buy", "ticker": M.BENCHMARK, "usd": cash, "reason": "buy and hold"}]}
            allowed = {M.BENCHMARK: None}
        else:
            if spec["by"] == "rules":
                answer = BR.rules(agent, spec["style"], data, day)
            elif i in claude_days:
                data = hist.with_filings(data, set(agent["positions"]), day)
                try:
                    answer, meta = calls(BR.prompt(agent, spec["style"], data, day))
                except BR.BrainError as e:
                    agent["decisions"].append({"at": C.at(day, C.OPEN).isoformat(), "status": "skipped", "note": str(e)})
            allowed = {r["ticker"]: r["price"] for r in BR.candidates(spec["style"], data)}
        if answer:
            wanted = {str(o.get("ticker") or "").strip().upper() for o in answer["orders"] if isinstance(o, dict)}
            quotes = hist.quotes(wanted & (set(allowed) | set(agent["positions"])), ts, "Open")
            results = B.apply_orders(agent, answer["orders"], quotes, allowed, today, hist.names, limits=spec["by"] != "benchmark")
            if results or spec["by"] == "claude":   # the rules' many "nothing to change" days would bury the rest
                agent["decisions"].append({"at": C.at(day, C.OPEN).isoformat(), "status": "done", "note": "",
                                           "summary": answer["summary"], "orders": results, **meta})
            agent["last_decision"] = today
            if answer.get("rebalanced"):
                agent["rebalanced"] = answer["rebalanced"]
        B.update_prices(agent, hist.quotes(agent["positions"], ts, "Close"))
        B.record_value(agent, today)
    return agent


def run(days: int = 30, decisions: int = 6, cash: float = 10_000, ask=BR.ask_claude, hist=None, folder: Path = CACHE_DIR,
        say=lambda s: None) -> dict:
    from seasonality.agents.runner import AGENTS
    say("Downloading prices...")
    hist = hist or History(days)
    say(f"Scoring {len(hist.days)} mornings, {hist.days[0].date()} to {hist.days[-1].date()}...")
    mornings = [hist.morning(d) for d in hist.days]
    claude_days = spread(len(hist.days), decisions)
    try:
        backend = json.loads((folder / "agents.json").read_text(encoding="utf-8")).get("backend", "plan")
    except (OSError, ValueError):
        backend = "plan"
    n_claude = sum(s["by"] == "claude" for s in AGENTS.values())
    calls = Calls(ask, backend, n_claude * len(claude_days) + SPARE_CALLS)
    say("Replaying the agents...")
    with ThreadPoolExecutor(3) as pool:   # the agents don't affect each other
        jobs = {i: pool.submit(replay, i, s, hist, mornings, claude_days, cash, calls) for i, s in AGENTS.items()}
        agents = {i: j.result() for i, j in jobs.items()}
    out = {"made": datetime.now().isoformat(timespec="minutes"), "first": hist.days[0].date().isoformat(),
           "last": hist.days[-1].date().isoformat(), "days": len(hist.days), "claude_days": len(claude_days),
           "calls": calls.n, "cash": cash, "agents": agents}
    save(out, folder)
    return copy.deepcopy(out)


def table(out: dict) -> list[tuple[str, float, int]]:
    from seasonality.agents.runner import AGENTS
    rows = [(AGENTS[i]["name"] + (" (Claude)" if AGENTS[i]["by"] == "claude" and i != "claude" else ""), B.value(a),
             sum(t["action"] != "dividend" for t in a["trades"])) for i, a in out["agents"].items()]
    return sorted(rows, key=lambda r: r[1], reverse=True)
