"""Background analyst: scoring rules, the Claude call budget, case lifecycle and the API. Offline: no network, no API."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from seasonality.analyst import assess as AS
from seasonality.analyst import runner as RN
from seasonality.analyst import writer as W
from seasonality.analyst.store import Store, plain
from seasonality.web import app as web


def evidence(ticker="ABC", strength="good", dip="mixed", prob=62.0, upside=18.0, flags=(), cap=200e9, **over):
    ev = {
        "ticker": ticker, "name": f"{ticker} Corp", "why": ["large cap"], "currency": "USD",
        "signals": {"price": 100.0, "expected_20d": 3.0, "prob_up_20d": prob, "target_20d": 108.0, "risk_20d": 94.0,
                    "strength": {"tone": strength, "score": 2.5, "checks": [{"label": "Trend", "score": 1, "detail": "Uptrend"}]},
                    "dip": {"tone": dip, "score": 1.0, "checks": []}},
        "activity": None,
        "company": {"market_cap": cap, "rating": "buy", "analysts": 20, "target": 118.0, "upside_pct": upside, "forward_pe": 25},
        "balance": {"total_cash": 50e9, "total_debt": 20e9, "debt_to_equity": 60, "current_ratio": 1.5, "free_cashflow": 10e9},
        "growth": {"revenue_growth": 0.12},
        "sec": {"status": "ok", "period_end": "2026-09-30", "revenue_yoy": 12.0, "eps_yoy": 15.0,
                "operating_margin": 30.0, "operating_margin_year_ago": 29.0,
                "red_flags": [{"filed": "2026-11-02", "flag": "4.02 restatement", "url": "x"} for _ in flags]},
        "earnings_date": "2027-01-28", "earnings_days": 38,
        "news": [{"title": "Headline one", "publisher": "P", "url": "https://e.com/1", "published": None}],
        "story": None, "as_of": "2026-12-21T10:00",
    }
    ev.update(over)
    return ev


# ---------------------------------------------------------------- rules
def test_strong_evidence_qualifies():
    a = AS.assess(evidence())
    assert a["qualifies"] and a["style"] == "strength" and a["veto"] is None
    assert a["score"] >= AS.QUALIFY
    assert any("analysts' mean target is 18%" in r for r in a["reasons"])
    assert any("net cash" in r for r in a["reasons"])


def test_red_flag_vetoes_however_good():
    a = AS.assess(evidence(flags=[1]))
    assert not a["qualifies"] and "4.02 restatement" in a["veto"] and a["risks"][0].startswith("red flag")


def test_needs_a_favorable_style():
    a = AS.assess(evidence(strength="mixed", dip="mixed", prob=70, upside=30))
    assert not a["qualifies"]  # every other point in place, but no style calls it Favorable


def test_dip_style_wins_when_favorable():
    assert AS.assess(evidence(strength="good", dip="good"))["style"] == "dip"


def test_weak_balance_sheet_and_small_cap_cost_points():
    strong = AS.assess(evidence())["score"]
    weak = AS.assess(evidence(cap=4e9, balance={"total_cash": 1e9, "total_debt": 9e9, "debt_to_equity": 350,
                                                "current_ratio": 0.6, "free_cashflow": -2e8}))
    assert weak["score"] == strong - 0.5 - 0.5 - 0.5 - 0.5 - 0.5  # no net cash, D/E, current ratio, FCF, small cap
    assert any("current ratio" in r for r in weak["risks"])


def test_fingerprint_ignores_headlines_but_not_a_new_quarter():
    ev = evidence()
    a = AS.assess(ev)
    fp = AS.fingerprint(ev, a)
    assert AS.fingerprint({**ev, "news": [{"title": "Something else"}]}, a) == fp
    newq = {**ev, "sec": {**ev["sec"], "period_end": "2026-12-31"}}
    assert AS.fingerprint(newq, a) != fp


# ---------------------------------------------------------------- writer
def test_template_has_every_field():
    ev = evidence()
    out = W.template(ev, AS.assess(ev))
    assert set(out) == set(W.SCHEMA["required"]) and out["conviction"] in ("low", "medium", "high")


def test_prompt_evidence_is_compact_json():
    ev = evidence()
    s = W.prompt_evidence(ev, AS.assess(ev))
    d = json.loads(s)
    assert "\n" not in s and '"ticker":"ABC"' in s  # one line, no padding
    assert "top_story" not in d and "activity_today" not in d  # empty values are dropped


class FakeClient:
    def __init__(self, text='{"headline":"h","thesis":"t","bull_case":["a"],"risks":["b"],"watch":[],"conviction":"low"}',
                 stop="end_turn"):
        self.calls = []
        msg = SimpleNamespace(stop_reason=stop, model=W.DEFAULT_MODEL, content=[SimpleNamespace(type="text", text=text)],
                              usage=SimpleNamespace(input_tokens=900, output_tokens=150))
        self.messages = SimpleNamespace(create=lambda **kw: (self.calls.append(kw), msg)[1])


def test_write_uses_the_cheap_model_with_a_schema(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(W.anthropic, "Anthropic", lambda: fake)
    monkeypatch.delenv("ANALYST_MODEL", raising=False)
    ev = evidence()
    out, meta = W.write(ev, AS.assess(ev))
    assert out["headline"] == "h" and meta["writer"] == "claude" and meta["called"]
    kw = fake.calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["output_config"]["effort"] == "low" and kw["output_config"]["format"]["type"] == "json_schema"


def test_write_falls_back_to_template(monkeypatch):
    ev = evidence()
    a = AS.assess(ev)
    monkeypatch.setattr(W.anthropic, "Anthropic", lambda: FakeClient(stop="refusal"))
    out, meta = W.write(ev, a)
    assert meta["writer"] == "template" and meta["called"] and out["headline"]

    def no_key():
        raise TypeError("Could not resolve authentication method. Expected the api_key to be set")
    monkeypatch.setattr(W.anthropic, "Anthropic", no_key)
    out, meta = W.write(ev, a)
    assert meta["writer"] == "template" and not meta.get("called")


# ---------------------------------------------------------------- lifecycle and budget
@pytest.fixture
def analyst(tmp_path, monkeypatch):
    calls = []

    def fake_write(ev, a):
        calls.append(ev["ticker"])
        return W.template(ev, a), {"writer": "claude", "called": True, "model": "m", "usage": {"input_tokens": 1000, "output_tokens": 200}}
    monkeypatch.setattr(W, "write", fake_write)
    monkeypatch.setattr(RN.E, "add_story", lambda ev: None)
    an = RN.Analyst(Store(tmp_path / "opp.json"))
    an.calls = calls
    return an


def run(an, evs, day="2026-12-21T10:00"):
    now = datetime.fromisoformat(day)
    return an._update([(plain(ev), AS.assess(ev)) for ev in evs], now.date().isoformat(), now)


def test_new_case_is_written_once_until_evidence_changes(analyst):
    assert run(analyst, [evidence()]) == 1
    c = analyst.store.cases()["ABC"]
    assert c["active"] and not c["seen"] and c["meta"]["writer"] == "claude"
    assert analyst.store.calls_today("2026-12-21") == 1 and analyst.store.data["usage"]["input_tokens"] == 1000
    # same evidence an hour later: no call, still unseen
    assert run(analyst, [evidence()], "2026-12-21T11:00") == 0
    # a new quarter: rewritten
    ev = evidence()
    ev["sec"]["period_end"] = "2026-12-31"
    assert run(analyst, [ev], "2026-12-21T12:00") == 1 and analyst.calls == ["ABC", "ABC"]


def test_per_cycle_and_daily_caps(analyst, monkeypatch):
    evs = [evidence(t) for t in ("AAA", "BBB", "CCC")]
    assert run(analyst, evs) == W.MAX_CALLS_PER_CYCLE  # the third waits for the next cycle
    third = next(c for c in analyst.store.cases().values() if c["meta"]["writer"] == "template")
    assert third["fingerprint"] is None  # so it's written for real once there's budget
    monkeypatch.setenv("ANALYST_DAILY_CALLS", "2")
    assert run(analyst, evs, "2026-12-21T10:30") == 0  # daily cap reached
    assert run(analyst, evs, "2026-12-22T09:30") == 1  # a new day: the waiting one is written


def test_case_ends_when_rechecked_and_failing(analyst):
    run(analyst, [evidence()])
    run(analyst, [evidence(flags=[1])], "2026-12-21T11:00")
    c = analyst.store.cases()["ABC"]
    assert not c["active"] and c["end_reason"].startswith("red flag")
    analyst.store.prune("2026-12-30")
    assert "ABC" not in analyst.store.cases()


def test_store_survives_restart(analyst, tmp_path):
    run(analyst, [evidence()])
    analyst.store.save()
    again = Store(tmp_path / "opp.json")
    assert again.cases()["ABC"]["writeup"]["headline"] and again.calls_today("2026-12-21") == 1


# ---------------------------------------------------------------- API
def test_api(analyst, monkeypatch):
    run(analyst, [evidence()])
    monkeypatch.setattr(RN, "_analyst", analyst)
    started = []
    monkeypatch.setattr(analyst, "start", lambda: started.append(1))
    c = web.app.test_client()
    d = c.get("/api/ideas").get_json()
    assert d["open"] == 1 and d["new"] == 1 and d["cases"][0]["ticker"] == "ABC" and d["status"]["daily_cap"] >= 0
    assert c.get("/api/ideas/ABC").get_json()["evidence"]["ticker"] == "ABC"
    assert c.get("/api/ideas/ZZZ").status_code == 404
    assert c.post("/api/ideas/seen", json={"tickers": ["abc"]}).get_json()["marked"] == 1
    assert c.get("/api/ideas").get_json()["new"] == 0
    assert c.post("/api/ideas/seen", data="x").status_code == 415
    # a scan can spend Claude calls: only from this Mac
    assert c.post("/api/ideas/run", json={}, environ_base={"REMOTE_ADDR": "192.168.1.20"},
                  base_url="http://192.168.1.5:8050").status_code == 403
    assert c.post("/api/ideas/run", json={}, base_url="http://127.0.0.1:8060").status_code == 200 and started
    assert c.get("/ideas").status_code == 200


def test_story_prefers_a_headline_about_the_company():
    from seasonality.analyst import evidence as E
    ev = {"ticker": "CVX", "name": "Chevron Corporation"}
    assert E.about(ev, "Chevron raises its dividend") and E.about(ev, "Oil majors (CVX) slip")
    assert not E.about(ev, "Did an executive hire shift Woodside Energy's narrative?")
