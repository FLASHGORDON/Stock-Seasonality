"""Offline tests for Simple mode's plain-language text (no network, no Claude)."""
from datetime import datetime

import pandas as pd

from seasonality.web import simple as S

CLOCK = {"today": "2026-12-18", "phase": "closed"}


def test_mood_levels_and_wording():
    assert S.mood(1.4)["level"] == "great"
    assert S.mood(0.1)["level"] == "calm"
    assert S.mood(-2.0)["level"] == "rough"
    assert "down 0.5% today" in S.mood(-0.5)["text"] and "normal" in S.mood(-0.5)["text"]
    assert S.mood(None)["level"] == "unknown"


def test_when_is_today_only_for_todays_prices():
    today = {"SPY": {"as_of": pd.Timestamp("2026-12-18")}}
    friday = {"SPY": {"as_of": pd.Timestamp("2026-12-18")}}
    assert S.when_text(today, CLOCK) == "today"
    assert S.when_text(friday, {**CLOCK, "today": "2026-12-20"}) == "on its last trading day"
    assert "on its last trading day" in S.mood(0.5, "on its last trading day")["text"]


def test_trend_names_the_actual_reason():
    assert S.trend(True, True)["up"] is True
    tech = S.trend(False, True)["text"]
    assert "tech stocks" in tech and "nervous" not in tech
    assert "nervous" in S.trend(True, False)["text"]
    assert S.trend(None, None)["up"] is None


def test_fear_bands():
    assert S.fear(12)["label"] == "Calm"
    assert S.fear(17)["label"] == "Normal"
    assert S.fear(40)["label"] == "Fearful"


def test_hot_and_pick_sentences():
    s = S.hot_text({"name": "Acme", "change_pct": -9.5, "rvol": 3.2, "earnings_today": True})
    assert s.startswith("Acme is down 9.5% today — a big move")
    assert "3× more of its shares" in s and "results" in s
    assert "busier" not in S.hot_text({"name": "Calm Co", "change_pct": 2.1, "rvol": 1.2})
    p = S.pick_text({"name": "Acme", "expected_20d": 3.14, "prob_up_20d": 61.6})
    assert "+3.1%" in p and "62% chance" in p


def test_briefing_falls_back_to_template(monkeypatch):
    monkeypatch.setattr(S, "_ask_claude", lambda facts: None)
    monkeypatch.setattr(S, "_briefing", {"at": 0.0, "value": None})
    market = S.market_view({"SPY": {"change_pct": 1.2, "as_of": datetime(2026, 12, 18)}, "^VIX": {"price": 16.0}},
                           CLOCK, {"qqq_ok": True, "vix_ok": True})
    hot = [{"name": "Acme", "symbol": "ACME", "change_pct": -7.0, "rvol": 3.0}]
    b = S.briefing(market, hot, None, [])
    assert b["source"] == "auto" and "Acme, down 7%" in b["text"]
    assert "ACME" in S.facts_text(market, hot, None, [])
