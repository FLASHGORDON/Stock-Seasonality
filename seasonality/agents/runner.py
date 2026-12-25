"""The loop: one decision per agent per trading day, soon after the US open, and their values through the day.

Started by the dashboard server (web.app.start_background), never by tests or the terminal commands. AGENTS=off in the
environment (or .env) turns it off. Only one running copy of the app trades (a lock file): another one only shows them.
"""
from __future__ import annotations

import copy
import logging
import os
import threading
import time as clock_time
from datetime import datetime, time, timedelta

from seasonality.agents import backtest as BT
from seasonality.agents import book as B
from seasonality.agents import brain as BR
from seasonality.agents import market as M
from seasonality.agents.store import Store
from seasonality.predictor import calendar as C

log = logging.getLogger(__name__)

DECIDE_FROM = time(9, 45)                 # quotes can lag the 09:30 open by 15 minutes
STOP_BEFORE_CLOSE = timedelta(minutes=10)
TICK = 30                                 # seconds between looks at the clock
MARK_EVERY = 600                          # seconds between value updates while the market is open
MAX_ATTEMPTS = 3                          # tries per agent per day when Claude or the quotes fail
RETRY_AFTER = timedelta(minutes=30)
DAILY_CALLS = 9                           # Claude requests per day, all agents and retries together

BENCH = "benchmark"
AGENTS = {   # id -> name, who decides, pick style, what it does
    "momentum-claude": {"name": "Momentum", "by": "claude", "style": "momentum",
                        "about": "Claude trades the 20 stocks that rose most over the past year, leaving out the last month."},
    "momentum-rules": {"name": "Momentum, rules only", "by": "rules", "style": "momentum",
                       "about": "The same ranking, without Claude: the top 10 in equal amounts, re-ranked monthly."},
    "lowvol-claude": {"name": "Low volatility", "by": "claude", "style": "lowvol",
                      "about": "Claude trades the calmer half of the list, best past-year gains first."},
    "lowvol-rules": {"name": "Low volatility, rules only", "by": "rules", "style": "lowvol",
                     "about": "The same ranking, without Claude: the top 10 in equal amounts, re-ranked monthly."},
    "claude": {"name": "Claude's choice", "by": "claude", "style": "free",
               "about": "Claude picks from every stock on the list, with any approach."},
    BENCH: {"name": "S&P 500 benchmark", "by": "benchmark", "style": None,
            "about": "Buys an S&P 500 fund (SPY) once and holds it."},
}
RETIRED = {"strength-claude": "momentum-claude", "strength-rules": "momentum-rules",   # replaced strategies -> what took over
           "dip-claude": "lowvol-claude", "dip-rules": "lowvol-rules"}
MIN_CASH, MAX_CASH = 1_000, 10_000_000


def enabled() -> bool:
    return os.environ.get("AGENTS", "on").strip().lower() not in ("off", "0", "false", "no")


def daily_cap() -> int:
    try:
        return max(0, int(os.environ.get("AGENTS_DAILY_CALLS", DAILY_CALLS)))
    except ValueError:
        return DAILY_CALLS


class Runner:
    def __init__(self, store: Store | None = None, market=M, ask=BR.ask_claude, clock=C.now_et):
        self.store = store or Store()
        self.market, self.ask, self.clock = market, ask, clock
        self.owner = True            # this process does the trading; start() settles it when several are running
        self.working: str | None = None
        self.next_mark = self.retry_at = 0.0
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self._lockfile = None

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self._claim()
        self.thread = threading.Thread(target=self._loop, name="agents", daemon=True)
        self.thread.start()

    def _claim(self) -> None:
        from seasonality.desktop_server import single_instance
        self._lockfile = self._lockfile or single_instance(self.store.path.with_suffix(".lock"))
        if self._lockfile and not self.owner:   # the other copy quit: carry on from what it saved
            self.store.load()
        self.owner = self._lockfile is not None
        if self.owner:
            self.retire()

    def retire(self) -> None:
        """Replace agents of retired strategies: the old record goes to the archive, and the new one starts with the same cash."""
        with self.store.lock:
            agents = self.store.data["agents"]
            for old in [i for i in agents if i in RETIRED]:
                gone = agents.pop(old)
                self.store.data["archive"].append(gone)
                if RETIRED[old] not in agents:
                    agents[RETIRED[old]] = {**B.new_agent(RETIRED[old], gone["start_cash"], self.clock().date()), "active": gone["active"]}
                log.info("Agents: %s replaced by %s", old, RETIRED[old])
                self.store.save()

    def _loop(self) -> None:
        while True:
            try:
                if not self.owner:
                    self._claim()
                if self.owner:
                    self.tick()
            except Exception as e:  # keep the loop alive; the page shows the error
                log.exception("Agents: the update failed")
                self.retry_at = clock_time.time() + 600
                with self.store.lock:
                    self.store.data["last_error"] = f"{type(e).__name__}: {e}"
                    self.store.save()
            self.wake.wait(TICK)
            self.wake.clear()

    def tick(self) -> None:
        if not self.store.data["agents"] or clock_time.time() < self.retry_at:
            return
        now = self.clock()
        if self._can_trade(now):
            due = self._due(now)
            if due:
                self._decide_all(due, now)
        session = self._last_final_session(now)
        if self._market_open(now):
            if clock_time.time() >= self.next_mark:
                self.next_mark = clock_time.time() + MARK_EVERY
                self.mark()
        elif self.store.data["final"] != session and clock_time.time() >= self.next_mark:
            self.next_mark = clock_time.time() + MARK_EVERY
            if (self.mark() or "") >= session:
                with self.store.lock:
                    self.store.data["final"] = session
                    self.store.save()

    # ---------------------------------------------------------------- the clock
    def _market_open(self, now: datetime) -> bool:
        d = now.date()
        return C.is_trading_day(d) and C.OPEN <= now.time() < C.close_time(d)

    def _can_trade(self, now: datetime) -> bool:
        d = now.date()
        return C.is_trading_day(d) and C.at(d, DECIDE_FROM) <= now < C.at(d, C.close_time(d)) - STOP_BEFORE_CLOSE

    def _last_final_session(self, now: datetime) -> str:
        d = now.date()
        if C.is_trading_day(d) and now >= C.at(d, C.close_time(d)) + C.FINAL_AFTER:
            return d.isoformat()
        return C.previous_trading_day(d).isoformat()

    def _next_decision(self, now: datetime) -> str:
        d = now.date()
        if C.is_trading_day(d) and now < C.at(d, DECIDE_FROM):
            return C.at(d, DECIDE_FROM).isoformat()
        return C.at(C.next_trading_day(d), DECIDE_FROM).isoformat()

    def _due(self, now: datetime) -> list[str]:
        """Agents still to decide today, the benchmark first and Claude's last (they take the longest)."""
        today, order = now.date().isoformat(), {"benchmark": 0, "rules": 1, "claude": 2}
        due = []
        for id_, a in self.store.data["agents"].items():
            tries = a["attempts"] or {}
            waiting = tries.get("date") == today and now.isoformat() < tries["next"]
            if id_ in AGENTS and a["active"] and a["last_decision"] != today and not waiting:
                due.append(id_)
        return sorted(due, key=lambda i: order[AGENTS[i]["by"]])

    # ---------------------------------------------------------------- deciding
    def _held(self) -> set[str]:
        return {t for a in self.store.data["agents"].values() for t in a["positions"]}

    def _quotes(self, tickers: set[str]) -> dict[str, dict]:
        since = [p["actions_through"] for a in self.store.data["agents"].values() for p in a["positions"].values()]
        return self.market.quotes(sorted(tickers), min(since, default=self.clock().date().isoformat()))

    def _decide_all(self, due: list[str], now: datetime) -> None:
        try:
            self.mark()   # holdings at today's prices, so every size is worked out from today's value
            with self.store.lock:   # the comparison starts from before anyone trades, the benchmark included
                agents = self.store.data["agents"]
                for id_ in due:
                    if id_ in agents and BENCH in agents and agents[id_]["bench_base"] is None:
                        agents[id_]["bench_base"] = B.value(agents[BENCH])
            self.working = "Reading the market"
            data = self.market.gather(self._held()) if any(i != BENCH for i in due) else None
            for id_ in due:
                self.working = f"{AGENTS[id_]['name']} is deciding"
                self._decide(id_, data)
            with self.store.lock:
                self.store.data["last_error"] = None
                self.store.save()
        finally:
            self.working = None

    def _decide(self, id_: str, data: dict | None) -> None:
        spec, now = AGENTS[id_], self.clock()
        today = now.date().isoformat()
        with self.store.lock:
            agent = self.store.data["agents"].get(id_)
            if agent is None or not agent["active"] or agent["last_decision"] == today:
                return
            tries = agent["attempts"] if (agent["attempts"] or {}).get("date") == today else {"date": today, "n": 0}
            agent["attempts"] = {**tries, "n": tries["n"] + 1, "next": (now + RETRY_AFTER).isoformat()}
            if spec["by"] == "claude":
                if self.store.calls_today(today) >= daily_cap():
                    self._finish(agent, now, "skipped", f"today's limit of {daily_cap()} Claude requests is used up")
                    return
                self.store.count_call(today)
            backend = self.store.data["backend"]
            self.store.save()   # before asking, so a crash can't repeat the request for ever
            view = copy.deepcopy(agent)
        meta = {"by": spec["by"]}
        try:
            if spec["by"] == "benchmark":
                spend = view["cash"] if view["cash"] > B.value(view) * 0.005 else 0   # the start, then built-up dividends
                answer = {"summary": "Holding SPY.", "orders": [
                    {"action": "buy", "ticker": M.BENCHMARK, "usd": spend, "reason": "buy and hold"}] if spend >= B.MIN_ORDER else []}
                allowed, names = {M.BENCHMARK: None}, {M.BENCHMARK: "S&P 500 fund"}
            else:
                cands = BR.candidates(spec["style"], data)
                allowed = {r["ticker"]: r["price"] for r in cands}
                names = {r["ticker"]: r["name"] for r in cands}
                if spec["by"] == "rules":
                    answer = BR.rules(view, spec["style"], data, now.date())
                else:
                    answer, meta = self.ask(backend, BR.prompt(view, spec["style"], data, now.date()))
            wanted = {str(o.get("ticker") or "").strip().upper() for o in answer["orders"] if isinstance(o, dict)}
            tickers = set(view["positions"]) | (wanted & set(allowed))
            quotes = self._quotes(tickers) if tickers else {}
            if answer["orders"] and tickers and not any(q["date"] == today for q in quotes.values()):
                raise BR.BrainError("Yahoo Finance had no prices from today")
        except Exception as e:  # one agent's trouble doesn't stop the others
            expected = isinstance(e, BR.BrainError)
            log.warning("Agents: %s: %s", id_, e, exc_info=not expected)
            note = str(e) if expected else f"{type(e).__name__}: {e}"[:300]
            with self.store.lock:
                last = agent["attempts"]["n"] >= MAX_ATTEMPTS
                self._finish(agent, now, "skipped" if last else "retry", note)
            return
        with self.store.lock:
            if self.store.data["agents"].get(id_) is not agent or not agent["active"]:
                return   # reset or paused while Claude was thinking
            done = self.clock()
            if not self._market_open(done) or done.date().isoformat() != today:
                self._finish(agent, now, "skipped", "the market closed before the decision was ready")
                return
            B.update_prices(agent, quotes)
            results = B.apply_orders(agent, answer["orders"], quotes, allowed, today, names, limits=id_ != BENCH)
            B.record_value(agent, today)
            if answer.get("rebalanced"):
                agent["rebalanced"] = answer["rebalanced"]
            self._finish(agent, now, "done", "", summary=answer["summary"], orders=results, **meta)

    def _finish(self, agent: dict, now: datetime, status: str, note: str, **more) -> None:
        """Log the decision. "retry" leaves the agent due again after RETRY_AFTER; anything else settles the day."""
        if status != "retry":
            agent["last_decision"] = now.date().isoformat()
        agent["decisions"].append({"at": now.isoformat(timespec="seconds"), "status": status, "note": note, **more})
        self.store.save()

    # ---------------------------------------------------------------- values
    def mark(self) -> str | None:
        """Value every agent (paused ones too) at the latest prices. Returns the session those prices are from."""
        quotes = self._quotes(self._held() | {M.BENCHMARK})
        if M.BENCHMARK not in quotes:
            log.warning("Agents: no prices from Yahoo Finance; keeping the last values")
            return None
        day = quotes[M.BENCHMARK]["date"]
        with self.store.lock:
            for a in self.store.data["agents"].values():
                B.update_prices(a, quotes)
                B.record_value(a, day)
            self.store.save()
        return day

    # ---------------------------------------------------------------- changes from the page
    def _writable(self) -> None:
        if not enabled():
            raise ValueError("The agents are turned off (AGENTS=off).")
        if not self.owner:
            raise ValueError("Another running copy of Stock Seasonality is trading for the agents. Change them there.")

    def launch(self, ids: list[str], cash: float) -> None:
        """Give each agent its cash. The benchmark always starts too, since the others are measured against it."""
        self._writable()
        if any(i not in AGENTS for i in ids):
            raise LookupError("No such agent")
        if not MIN_CASH <= cash <= MAX_CASH:   # also refuses NaN
            raise ValueError(f"The starting cash must be between ${MIN_CASH:,} and ${MAX_CASH:,}")
        with self.store.lock:
            agents = self.store.data["agents"]
            for i in dict.fromkeys([BENCH, *ids]):
                if i not in agents:
                    agents[i] = B.new_agent(i, round(cash, 2), self.clock().date())
            self.store.save()
        self.wake.set()

    def set_active(self, id_: str, active: bool) -> None:
        self._writable()
        with self.store.lock:
            if id_ not in self.store.data["agents"]:
                raise LookupError("That agent hasn't been started")
            if id_ == BENCH:
                raise ValueError("The benchmark only holds its fund; there's nothing to pause")
            self.store.data["agents"][id_]["active"] = active
            self.store.save()
        self.wake.set()

    def reset(self, id_: str) -> None:
        """Take the agent back to not started. Its record moves to "archive" in agents.json."""
        self._writable()
        with self.store.lock:
            agents = self.store.data["agents"]
            if id_ not in agents:
                raise LookupError("That agent hasn't been started")
            if id_ == BENCH and len(agents) > 1:
                raise ValueError("The other agents are measured against the benchmark: reset them first")
            self.store.data["archive"].append(agents.pop(id_))
            self.store.save()

    def set_backend(self, backend: str) -> None:
        self._writable()
        if backend not in BR.BACKENDS:
            raise ValueError("Choose plan or api")
        with self.store.lock:
            self.store.data["backend"] = backend
            self.store.save()

    # ---------------------------------------------------------------- read side, for the API
    def view(self) -> dict:
        from seasonality.analyst.writer import configured
        if not self.owner:
            self.store.load()
        now = self.clock()
        with self.store.lock:
            d = self.store.data
            backend, today = d["backend"], now.date().isoformat()
            bench, past = d["agents"].get(BENCH), BT.load(self.store.path.parent)
            if past and not set(AGENTS) <= set(past["agents"]):
                past = None   # made with strategies since replaced
            return {"status": {
                        "enabled": enabled(), "owner": self.owner, "working": self.working, "last_error": d["last_error"],
                        "backend": backend, "model": BR.model(backend),
                        "claude_ready": BR.find_claude() is not None if backend == "plan" else configured(),
                        "calls_today": self.store.calls_today(today), "daily_cap": daily_cap(),
                        "market_open": self._market_open(now), "can_trade": self._can_trade(now),
                        "next_decision": self._next_decision(now),
                        "limits": {"max_position": B.MAX_POSITION, "cash_reserve": B.CASH_RESERVE, "max_buys": B.MAX_BUYS,
                                   "slippage": B.SLIPPAGE}},
                    "agents": [self._summary(i, spec, d["agents"].get(i), bench) for i, spec in AGENTS.items()],
                    "backtest": {**{k: past[k] for k in ("made", "first", "last", "days", "claude_days", "calls", "cash")},
                                 "agents": [self._summary(i, spec, past["agents"].get(i), past["agents"].get(BENCH))
                                            for i, spec in AGENTS.items()]} if past else None}

    def _summary(self, id_: str, spec: dict, a: dict | None, bench: dict | None) -> dict:
        out = {"id": id_, "name": spec["name"], "by": spec["by"], "about": spec["about"], "started": None}
        if a is None:
            return out
        total = B.value(a)
        ret = (total / a["start_cash"] - 1) * 100
        base = a["bench_base"]
        vs = ret - (B.value(bench) / base - 1) * 100 if id_ != BENCH and bench and base else None
        positions = [{"ticker": t, "name": p["name"], "shares": p["shares"], "cost": p["cost"], "price": p["last"],
                      "price_date": p["last_date"], "opened": p["opened"], "value": B.position_value(p),
                      "weight": B.position_value(p) / total * 100, "gain_pct": (p["last"] / p["cost"] - 1) * 100}
                     for t, p in a["positions"].items()]
        return {**out, "started": a["started"], "active": a["active"], "start_cash": a["start_cash"], "cash": a["cash"],
                "value": total, "return_pct": ret, "vs_benchmark": vs, "last_decision": a["last_decision"],
                "positions": sorted(positions, key=lambda p: p["value"], reverse=True),
                "trades": copy.deepcopy(a["trades"][-100:][::-1]), "n_trades": len(a["trades"]),
                "decisions": copy.deepcopy(a["decisions"][-30:][::-1]), "history": copy.deepcopy(a["history"])}


_runner: Runner | None = None
_guard = threading.Lock()


def get() -> Runner:
    global _runner
    with _guard:
        if _runner is None:
            _runner = Runner()
        return _runner


def start() -> None:
    if enabled():
        get().start()
