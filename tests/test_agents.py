"""Trading agents: the wallet's rules, splits and dividends, the daily loop, asking Claude and the API. Offline."""
import json
import subprocess
from datetime import date, datetime

import pandas as pd
import pytest

from seasonality.agents import backtest as BT
from seasonality.agents import book as B
from seasonality.agents import brain as BR
from seasonality.agents import market as M
from seasonality.agents import runner as RN
from seasonality.agents.store import Store
from seasonality.predictor.calendar import ET
from seasonality.web import app as web

TODAY = "2026-12-21"   # a Monday


def q(price, day=TODAY, splits=(), dividends=()):
    return {"price": price, "date": day, "splits": list(splits), "dividends": list(dividends)}


def agent(cash=10_000.0):
    return B.new_agent("claude", cash, date(2026, 12, 21))


def buy(t, usd):
    return {"action": "buy", "ticker": t, "usd": usd, "percent": 0, "reason": "r"}


def sell(t, percent):
    return {"action": "sell", "ticker": t, "usd": 0, "percent": percent, "reason": "r"}


# ---------------------------------------------------------------- the wallet
def test_buy_and_sell_only_cost_the_spread():
    a = agent()
    r = B.apply_orders(a, [buy("abc", 1000)], {"ABC": q(50)}, {"ABC": 50}, TODAY)
    assert r[0]["status"] == "filled" and a["cash"] == 9000
    assert B.value(a) == pytest.approx(10_000 - 1000 * B.SLIPPAGE, abs=0.01)
    B.apply_orders(a, [sell("ABC", 100)], {"ABC": q(60)}, {}, TODAY)
    assert not a["positions"] and a["cash"] == pytest.approx(9000 + 1200, abs=2)
    assert a["trades"][-1]["gain"] == pytest.approx(200, abs=2)


def test_position_cap_and_cash_reserve_cut_buys():
    a = agent()
    px = {t: q(10) for t in "ABCDEF"}
    r = B.apply_orders(a, [buy(t, 9000) for t in "ABCDEF"], px, dict.fromkeys("ABCDEF", 10), TODAY)
    assert [x["status"] for x in r] == ["filled"] * 5 + ["refused"]
    assert "20%" in r[0]["note"] and "cash reserve" in r[4]["note"]
    assert max(B.position_value(p) for p in a["positions"].values()) <= 0.2 * 10_000
    assert a["cash"] >= 0.0499 * 10_000


@pytest.mark.parametrize("order,why", [
    (buy("XYZ", 500), "not one of the stocks"), (buy("ABC", -5), "no amount"), (buy("ABC", float("nan")), "no amount"),
    (buy("ABC", "500"), "no amount"), (buy("ABC", 20), "under $50"), (sell("ABC", 100), "not held"),
    (buy("OLD", 500), "no price from today"), (buy("BAD", 500), "too far"), ({"action": "short", "ticker": "ABC"}, "not a buy"),
])
def test_bad_orders_are_refused_and_leave_the_cash_alone(order, why):
    a = agent()
    px = {"ABC": q(10), "XYZ": q(10), "OLD": q(10, "2026-12-18"), "BAD": q(1)}
    r = B.apply_orders(a, [order], px, {"ABC": 10, "OLD": 10, "BAD": 10}, TODAY)
    assert r[0]["status"] == "refused" and why in r[0]["note"]
    assert a["cash"] == 10_000 and not a["positions"] and not a["trades"]


def test_sells_go_first_and_no_buying_back():
    a = agent()
    px = {t: q(10) for t in "ABCDEF"}
    ok = dict.fromkeys("ABCDEF", 10)
    B.apply_orders(a, [buy(t, 1900) for t in "ABCDE"], px, ok, TODAY)
    r = B.apply_orders(a, [buy("F", 1500), buy("A", 500), sell("A", 100)], px, ok, TODAY)
    assert [(x["ticker"], x["action"], x["status"]) for x in r] == [("A", "sell", "filled"), ("F", "buy", "filled"), ("A", "buy", "refused")]


def test_selling_almost_all_sells_the_rest():
    a = agent()
    B.apply_orders(a, [buy("ABC", 500)], {"ABC": q(10)}, {"ABC": 10}, TODAY)
    B.apply_orders(a, [sell("ABC", 95)], {"ABC": q(10)}, {}, TODAY)
    assert not a["positions"]


def test_split_and_dividend_count_once():
    a = agent()
    B.apply_orders(a, [buy("ABC", 1000)], {"ABC": q(100)}, {"ABC": 100}, TODAY)
    n, cost = a["positions"]["ABC"]["shares"], a["positions"]["ABC"]["cost"]
    later = {"ABC": q(50, "2026-12-23", splits=[("2026-12-22", 2.0)], dividends=[(TODAY, 9.0), ("2026-12-23", 0.5)])}
    for _ in range(2):   # the same bars again change nothing
        B.update_prices(a, later)
    p = a["positions"]["ABC"]
    assert p["shares"] == 2 * n and p["cost"] == cost / 2
    assert a["cash"] == pytest.approx(9000 + 2 * n * 0.5)   # not the dividend from the day it was bought


def test_one_value_per_session():
    a = agent()
    B.record_value(a, "2026-12-18")   # before it started
    B.record_value(a, TODAY)
    a["cash"] = 9000
    B.record_value(a, TODAY)
    assert a["history"] == [{"date": TODAY, "value": 9000}]


def test_parse_quotes():
    idx = pd.DatetimeIndex(["2026-12-18", "2026-12-21"])
    raw = pd.DataFrame({("Close", "ABC"): [100.0, 51.0], ("Dividends", "ABC"): [0.0, 0.3], ("Stock Splits", "ABC"): [0.0, 2.0],
                        ("Close", "OLD"): [7.0, None], ("Close", "GONE"): [None, None]}, index=idx)
    out = M.parse_quotes(raw, ["ABC", "OLD", "GONE", "NEVER"])
    assert out["ABC"] == {"price": 51.0, "date": "2026-12-21", "splits": [("2026-12-21", 2.0)], "dividends": [("2026-12-21", 0.3)]}
    assert out["OLD"]["date"] == "2026-12-18" and set(out) == {"ABC", "OLD"}


# ---------------------------------------------------------------- rules and the prompt
def row(t, mom=20.0, vol=25.0, price=10.0):
    return {"ticker": t, "name": f"{t} Corp", "price": price, "mom_12_1": mom, "vol_3y": vol, "ret_1m": 2.0, "ret_ytd": 9.0,
            "off_3m_high": -2.0, "rsi14": 55.0, "vs_200d": 8.0, "fundamentals": None}


def market_data(rows):
    return {"rows": rows, "by": {r["ticker"]: r for r in rows}, "market": row("SPY"),
            "news": [{"symbols": ["AAA"], "title": "AAA news", "published": None}]}


def test_metrics_leave_out_the_last_month():
    p = pd.Series([100.0] * 60 + [100.0 + i for i in range(231)] + [500.0] * 21, index=pd.bdate_range("2025-10-01", periods=312))
    r = M.metrics("ABC", "Abc", p)
    assert r["mom_12_1"] == pytest.approx((330 / p.iloc[-253] - 1) * 100) and r["price"] == 500   # the last month's jump isn't in it
    assert M.metrics("NEW", "New", p.iloc[-200:]) is None


def test_rankings():
    rows = [row("HOT", 90, 60), row("UP", 30, 20), row("SLOW", 5, 10), row("DOWN", -10, 15), row("WILD", 50, 70), row("MID", 10, 40)]
    assert [r["ticker"] for r in M.ranked(rows, "momentum")] == ["HOT", "WILD", "UP", "MID", "SLOW"]
    assert [r["ticker"] for r in M.ranked(rows, "lowvol")] == ["UP", "SLOW", "DOWN"]


def test_rules_hold_the_top_ten_and_rerank_monthly():
    a = agent()
    data = market_data([row(f"A{chr(65 + i)}", mom=50 - i) for i in range(12)])
    out = BR.rules(a, "momentum", data, date(2026, 12, 21))
    assert [o["ticker"] for o in out["orders"]] == [f"A{chr(65 + i)}" for i in range(10)] and out["rebalanced"] == "2026-12"
    res = B.apply_orders(a, out["orders"], {t: q(10) for t in data["by"]}, dict.fromkeys(data["by"], 10), TODAY)
    assert all(r["status"] == "filled" and not r["note"] for r in res) and len(a["positions"]) == 10
    a["rebalanced"] = out["rebalanced"]
    data["by"]["AA"]["mom_12_1"] = 1.0
    assert BR.rules(a, "momentum", data, date(2026, 12, 22))["orders"] == []
    out = BR.rules(a, "momentum", data, date(2027, 1, 4))
    assert [(o["action"], o["ticker"]) for o in out["orders"]] == [("sell", "AA"), ("buy", "AK")]


def test_prompt_shows_only_what_the_strategy_can_buy():
    a = agent()
    data = market_data([row("AAA"), row("ZZZ", mom=-5), row("YYY", mom=-9)])
    B.apply_orders(a, [buy("ZZZ", 1000)], {"ZZZ": q(10)}, {"ZZZ": 10}, TODAY)
    text = BR.prompt(a, "momentum", data, date(2026, 12, 21))
    d = json.loads(text.split("<data>\n")[1].split("\n</data>")[0])
    assert [c["ticker"] for c in d["candidates"]] == ["AAA"]
    assert [c["ticker"] for c in d["holdings_not_among_candidates"]] == ["ZZZ"]
    assert d["portfolio"]["cash"] == 9000 and d["headlines"][0]["title"] == "AAA news"


def test_retired_strategies_hand_over(rig):
    old = B.new_agent("dip-claude", 25_000, date(2026, 12, 1))
    old["active"] = False
    rig.agents()["dip-claude"] = old
    rig.r.retire()
    new = rig.agents()["lowvol-claude"]
    assert "dip-claude" not in rig.agents() and new["cash"] == 25_000 and not new["active"]
    assert rig.r.store.data["archive"][0]["id"] == "dip-claude"


# ---------------------------------------------------------------- asking Claude through Claude Code
def fake_cli(monkeypatch, stdout="", code=0, stderr=""):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)
    monkeypatch.setattr(BR, "find_claude", lambda: "/x/claude")
    monkeypatch.setattr(BR.subprocess, "run", run)
    return seen


def test_plan_hides_api_keys_and_turns_tools_off(monkeypatch, tmp_path):
    monkeypatch.setattr(BR, "CACHE_DIR", tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    monkeypatch.setenv("T212_API_KEY", "t")
    monkeypatch.setenv("KEEP", "1")
    out = {"is_error": False, "structured_output": {"summary": "s", "orders": []}, "modelUsage": {"claude-haiku-5-5": {"outputTokens": 99}, "claude-sonnet-5-6": {"outputTokens": 9}}}
    seen = fake_cli(monkeypatch, json.dumps(out))
    answer, meta = BR.ask_claude("plan", "data")
    assert answer == {"summary": "s", "orders": []} and meta["model"] == "claude-sonnet-5-6"
    assert "ANTHROPIC_API_KEY" not in seen["env"] and "T212_API_KEY" not in seen["env"] and seen["env"]["KEEP"] == "1"
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "" and seen["input"] == "data"


@pytest.mark.parametrize("stdout,code,why", [
    (json.dumps({"is_error": True, "result": "You've hit your limit"}), 1, "hit your limit"),
    ("", 1, "boom"), (json.dumps({"is_error": False, "result": "hi"}), 0, "expected format"),
])
def test_plan_errors_say_why(monkeypatch, tmp_path, stdout, code, why):
    monkeypatch.setattr(BR, "CACHE_DIR", tmp_path)
    fake_cli(monkeypatch, stdout, code, "boom")
    with pytest.raises(BR.BrainError, match=why):
        BR.ask_claude("plan", "data")


# ---------------------------------------------------------------- the loop
class FakeMarket:
    def __init__(self):
        self.day, self.price, self.gathered = TODAY, 10.0, 0

    def gather(self, held):
        self.gathered += 1
        return market_data([row("AAA"), row("BBB")])

    def quotes(self, tickers, since):
        return {t: q(self.price, self.day) for t in tickers}


@pytest.fixture
def rig(tmp_path):
    class Rig:
        now = datetime(2026, 12, 21, 10, 0, tzinfo=ET)
        asked = []
        answer = {"summary": "Buying AAA.", "orders": [buy("AAA", 1000), buy("NOPE", 1000)]}

        def ask(self, backend, text):
            self.asked.append(backend)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer, {"by": "claude", "model": "m"}

        def tick(self, *at):
            if at:
                self.now = datetime(*at, tzinfo=ET)
            self.r.next_mark = 0
            self.r.tick()
    rig = Rig()
    rig.asked, rig.market = [], FakeMarket()
    rig.r = RN.Runner(Store(tmp_path / "agents.json"), rig.market, rig.ask, lambda: rig.now)
    rig.agents = lambda: rig.r.store.data["agents"]
    return rig


def test_one_decision_per_trading_day(rig):
    rig.r.launch(["claude", "momentum-rules"], 10_000)
    rig.tick(2026, 12, 21, 9, 40)
    assert not rig.asked   # too early
    rig.tick(2026, 12, 21, 9, 46)
    rig.tick(2026, 12, 21, 11, 0)
    a = rig.agents()
    assert rig.asked == ["plan"] and rig.market.gathered == 1
    assert set(a["claude"]["positions"]) == {"AAA"} and a["claude"]["decisions"][0]["orders"][1]["status"] == "refused"
    assert set(a["momentum-rules"]["positions"]) == {"AAA", "BBB"}
    assert set(a["benchmark"]["positions"]) == {"SPY"} and a["benchmark"]["cash"] == 0
    assert Store(rig.r.store.path).data["agents"]["claude"]["last_decision"] == TODAY   # survives a restart
    rig.tick(2026, 12, 25, 10, 0)
    assert len(rig.asked) == 1   # Christmas
    rig.market.day = "2026-12-28"
    rig.tick(2026, 12, 28, 10, 0)
    assert len(rig.asked) == 2


def test_failures_retry_then_skip_the_day(rig):
    rig.r.launch(["claude"], 10_000)
    rig.answer = BR.BrainError("You've hit your limit")
    for h, m in [(10, 0), (10, 10), (10, 31), (11, 5), (12, 0), (13, 0)]:
        rig.tick(2026, 12, 21, h, m)
    c = rig.agents()["claude"]
    assert len(rig.asked) == 3 and [d["status"] for d in c["decisions"]] == ["retry", "retry", "skipped"]
    assert c["cash"] == 10_000 and "limit" in c["decisions"][-1]["note"]


def test_daily_cap(rig, monkeypatch):
    monkeypatch.setenv("AGENTS_DAILY_CALLS", "1")
    rig.r.launch(["claude", "momentum-claude"], 10_000)
    rig.tick()
    assert len(rig.asked) == 1 and "limit of 1" in rig.agents()["claude"]["decisions"][-1]["note"] + \
        rig.agents()["momentum-claude"]["decisions"][-1]["note"]


def test_stale_quotes_never_fill(rig):
    rig.r.launch(["claude"], 10_000)
    rig.market.day = "2026-12-18"
    rig.tick()
    assert all(a["cash"] == 10_000 and a["last_decision"] is None for a in rig.agents().values())


def test_reset_while_claude_thinks_drops_the_answer(rig):
    rig.r.launch(["claude"], 10_000)
    ask = rig.r.ask

    def slow(*args):
        rig.r.reset("claude")
        rig.r.launch(["claude"], 5_000)
        return ask(*args)
    rig.r.ask = slow
    rig.tick()
    assert rig.agents()["claude"]["cash"] == 5_000 and not rig.agents()["claude"]["trades"]


def test_values_follow_prices_and_settle_after_the_close(rig):
    rig.r.launch(["claude"], 10_000)
    rig.tick()
    rig.market.price = 12.0
    rig.tick(2026, 12, 21, 16, 15)
    assert rig.r.store.data["final"] == TODAY
    me = next(a for a in rig.r.view()["agents"] if a["id"] == "claude")
    bench = next(a for a in rig.r.view()["agents"] if a["id"] == "benchmark")
    assert me["value"] == pytest.approx(10_200, abs=2) and me["history"][-1]["value"] == me["value"]
    assert me["vs_benchmark"] == pytest.approx(me["return_pct"] - bench["return_pct"])


def test_paused_agents_keep_their_holdings(rig):
    rig.r.launch(["claude"], 10_000)
    rig.r.set_active("claude", False)
    rig.tick()
    assert not rig.asked and rig.agents()["claude"]["history"]


def test_unreadable_file_is_kept(tmp_path):
    p = tmp_path / "agents.json"
    p.write_text("{broken")
    assert Store(p).data["agents"] == {}
    assert next(tmp_path.glob("agents.unreadable-*.json")).read_text() == "{broken"


# ---------------------------------------------------------------- API
def test_api(rig, monkeypatch):
    monkeypatch.setattr(RN, "_runner", rig.r)
    c = web.app.test_client()
    assert c.get("/agents").status_code == 200
    assert len(c.get("/api/agents").get_json()["agents"]) == 6
    assert c.post("/api/agents/start", data="x").status_code == 415
    for bad in ({"ids": ["claude"], "cash": 5}, {"ids": ["claude"], "cash": "nan"}, {"ids": "claude"}, {"ids": ["claude"], "cash": None}):
        assert c.post("/api/agents/start", json=bad).status_code == 422
    assert c.post("/api/agents/start", json={"ids": ["nope"]}).status_code == 404
    d = c.post("/api/agents/start", json={"ids": ["claude"], "cash": 25000}).get_json()
    assert {a["id"]: a.get("cash") for a in d["agents"] if a["started"]} == {"claude": 25000, "benchmark": 25000}
    assert c.post("/api/agents/benchmark/reset", json={}).status_code == 422
    assert c.post("/api/agents/backend", json={"backend": "api"}).get_json()["status"]["backend"] == "api"
    assert c.post("/api/agents/claude/pause", json={}).status_code == 200
    assert c.post("/api/agents/claude/reset", json={}).status_code == 200 and len(rig.r.store.data["archive"]) == 1
    assert c.post("/api/agents/start", json={"ids": ["claude"]}, environ_base={"REMOTE_ADDR": "192.168.1.5"}).status_code == 403


# ---------------------------------------------------------------- backtest
def test_only_us_stocks(monkeypatch):
    from seasonality.strategies import picks as P
    monkeypatch.setattr(P, "my_tickers", lambda: ["BTC-USD", "GC=F", "VOD.L", "BRK-B", "SHOP"])
    got = M.universe({"ZZZ"})
    assert {"BRK-B", "SHOP", "ZZZ"} <= set(got) and not {"BTC-USD", "GC=F", "VOD.L", "SPY"} & set(got)


def test_morning_series_knows_only_the_open_of_its_day():
    idx = pd.DatetimeIndex(["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"])
    bars = pd.DataFrame({"Open": [10, 20, 30, 40.0], "Close": [11, 21, 31, 41.0]}, index=idx)
    adjusted = bars["Close"] * 0.5   # a later dividend halved every adjusted close
    s = BT.morning_series(adjusted, bars, idx[2])
    assert list(s) == [11, 21, 30] and s.index[-1] == idx[2]


def test_filings_as_they_stood():
    from seasonality.sec import edgar as SD
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [{"filed": "2026-08-01", "val": 1}, {"filed": "2026-11-20", "val": 2}]}}}}}
    assert [x["val"] for x in SD._filed_before(facts, "2026-11-20")["facts"]["us-gaap"]["Revenues"]["units"]["USD"]] == [1]
    rec = {"form": ["8-K"] * 3, "filingDate": ["2026-11-20", "2026-11-10", "2026-05-01"], "items": ["4.02"] * 3,
           "accessionNumber": ["1", "2", "3"], "primaryDocument": ["a", "b", "c"]}
    got = SD._filings({"filings": {"recent": rec}}, "1", asof=date(2026, 11, 20))
    assert [f["filed"] for f in got] == ["2026-11-10"]


class FakeHistory:
    """Two stocks: AAA gains 1% a day from open to close, SPY is flat."""
    days = list(pd.bdate_range("2026-11-09", periods=10))
    names = {"AAA": "Aaa", "SPY": "S&P"}

    def morning(self, day):
        return market_data([row("AAA", price=10.0)])

    def with_filings(self, data, held, day):
        return data

    def quotes(self, tickers, day, field):
        i = self.days.index(day)
        px = {"AAA": 10 * 1.01 ** (i + (field == "Close")), "SPY": 100.0}
        return {t: q(px[t], day.date().isoformat()) for t in tickers if t in px}


def test_backtest_replays_and_keeps_out_of_the_live_record(tmp_path):
    asked = []

    def ask(backend, text):
        asked.append(json.loads(text.split("<data>\n")[1].split("\n</data>")[0])["date"])
        return {"summary": "s", "orders": [buy("AAA", 1000)] if len(asked) <= 3 else []}, {"by": "claude", "model": "m"}
    out = BT.run(10, 2, 10_000, ask=ask, hist=FakeHistory(), folder=tmp_path)
    assert out["calls"] == len(asked) == 6 and set(asked) == {"2026-11-09", "2026-11-16"}
    a = out["agents"]
    assert len(a["claude"]["history"]) == 10 and len(a["claude"]["decisions"]) == 2
    assert B.value(a["momentum-rules"]) == pytest.approx(10_000 + 950 * (1.01 ** 10 - 1), abs=2)
    assert B.value(a["benchmark"]) == pytest.approx(9_995, abs=0.1)
    assert not (tmp_path / "agents.json").exists()
    view = RN.Runner(Store(tmp_path / "agents.json"), FakeMarket(), ask).view()
    assert view["backtest"]["days"] == 10 and all(x["started"] is None for x in view["agents"])
    assert view["backtest"]["agents"][0]["vs_benchmark"] > 0


def test_backtest_never_asks_more_than_it_said(tmp_path):
    asked = []

    def ask(backend, text):
        asked.append(1)
        raise BR.BrainError("limit")
    out = BT.run(10, 2, 10_000, ask=ask, hist=FakeHistory(), folder=tmp_path)
    assert len(asked) == out["calls"] == 3 * 2 + BT.SPARE_CALLS
    assert all(d["status"] == "skipped" for d in out["agents"]["claude"]["decisions"])
