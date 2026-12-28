"""Intraday predictor: calendar, features without look-ahead, the model, learning from tracked days, scoring, the
database and a whole tracked day end to end. Offline: synthetic bars, no network."""
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from seasonality.predictor import calendar as C
from seasonality.predictor import events as E
from seasonality.predictor import model as M
from seasonality.predictor import spikes as S
from seasonality.predictor import tracker as TR
from seasonality.predictor.db import DB

TODAY = date(2026, 12, 22)   # a Tuesday; the synthetic history ends the day before
HOURS = [("04:00", 60), ("05:00", 60), ("06:00", 60), ("07:00", 60), ("08:00", 60), ("09:00", 30),
         ("09:30", 60), ("10:30", 60), ("11:30", 60), ("12:30", 60), ("13:30", 60), ("14:30", 60), ("15:30", 30),
         ("16:00", 60), ("17:00", 60), ("18:00", 60), ("19:00", 60)]


def trading_days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if C.is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def synth(days: list[date], seed: int, fade: float = -0.6, market_gaps: np.ndarray | None = None,
          start: float = 100.0, wild: set[date] = frozenset()) -> tuple[pd.DataFrame, np.ndarray]:
    """Hourly bars like Yahoo's (pre-market, 7 regular bars, after hours). The day's move after the open fades
    `fade` of the pre-market gap, plus noise: a signal the model should find. On `wild` days every move is 4x."""
    rng = np.random.default_rng(seed)
    gaps = rng.normal(0, 0.01, len(days)) + (0.5 * market_gaps if market_gaps is not None else 0)
    rows, c = [], start
    for d, g in zip(days, gaps):
        pm = c * np.exp(g)
        pre = np.linspace(c, pm, 7)[1:]  # six pre-market bar closes ending at the gap
        o = pm * np.exp(rng.normal(0, 0.0005))
        drift = np.cumsum(np.full(7, fade * g / 7) + rng.normal(0, 0.003, 7) * (4 if d in wild else 1))
        reg = o * np.exp(drift)
        post = reg[-1] * np.exp(np.cumsum(rng.normal(0, 0.001, 4)))
        closes = [*pre, *reg, *post]
        opens = [c, *pre[:-1], o, *reg[:-1], reg[-1], *post[:-1]]
        for (hm, _), op, cl in zip(HOURS, opens, closes):
            hi, lo = max(op, cl) * 1.001, min(op, cl) * 0.999
            rows.append((C.at(d, hm), op, hi, lo, cl, 1000.0 if "09:30" <= hm < "16:00" else 0.0))
        c = reg[-1]
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    df.index = pd.DatetimeIndex(df.index).tz_convert("America/New_York")
    return df, gaps


def minutes(hourly: pd.DataFrame) -> pd.DataFrame:
    """Minute bars walking each hourly bar from its open to its close: checkpoints match the hourly bars exactly."""
    rows = []
    lengths = dict(HOURS)
    for ts, r in hourly.iterrows():
        n = lengths[ts.strftime("%H:%M")]
        path = np.linspace(r["open"], r["close"], n + 1)
        for i in range(n):
            o, c = path[i], path[i + 1]
            rows.append((ts + timedelta(minutes=i), o, max(o, c), min(o, c), c, 10.0))
    # the bar's own high/low (low before the open of a down day, etc.) shows up once in the minute data
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    df.index = pd.DatetimeIndex(df.index)
    return df


class Clock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self) -> datetime:
        return self.t


class FakeYahoo:
    """predictor.data's interface over synthetic bars, showing only bars that started before the clock's time."""

    def __init__(self, hourly: dict[str, pd.DataFrame], clock: Clock):
        self.hourly, self.clock, self.calls = hourly, clock, []
        self._min: dict[str, pd.DataFrame] = {}
        self.reports: dict[str, list[datetime]] = {}

    def earnings(self, ticker):
        return self.reports.get(ticker, [])

    def bars(self, ticker, interval, days):
        self.calls.append((ticker, interval))
        h = self.hourly.get(ticker)
        if h is None:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        now = self.clock()
        if interval == "1h":
            return h[h.index < now]
        if ticker not in self._min:
            recent = h[h.index >= C.at(TODAY - timedelta(days=10), "00:00")]
            self._min[ticker] = minutes(recent)
        m = self._min[ticker]
        m = m[m.index < now]
        if interval == "5m":
            return m.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                           "volume": "sum"}).dropna()
        return m

    def name(self, ticker):
        return f"{ticker} Inc" if ticker in self.hourly else None


@pytest.fixture
def world(tmp_path):
    """300 synthetic sessions for ABC and SPY up to and including today, a clock and a predictor on a temp database."""
    days = trading_days(TODAY, 300)
    spy, mg = synth(days, seed=1, fade=0.0, start=500)
    abc, _ = synth(days, seed=2, fade=-0.6, market_gaps=mg)
    clock = Clock(C.at(TODAY, "08:00"))
    yahoo = FakeYahoo({"ABC": abc, "SPY": spy}, clock)
    p = TR.Predictor(db=DB(tmp_path / "p.db"), source=yahoo, model_dir=tmp_path / "models", clock=clock)
    return p, clock, yahoo, days


# ---------------------------------------------------------------- calendar
def test_calendar_holidays_early_closes_and_phases():
    assert not C.is_trading_day(date(2026, 12, 25)) and C.holiday(date(2026, 12, 26)) == "weekend"
    assert C.early_close(date(2026, 12, 24)) and C.close_time(date(2026, 12, 24)).hour == 13
    assert C.next_trading_day(date(2026, 12, 24)) == date(2026, 12, 28)
    assert C.previous_trading_day(date(2026, 12, 28)) == date(2026, 12, 24)
    at = lambda hm: C.phase(C.at(TODAY, hm))["phase"]  # noqa: E731
    assert [at("08:00"), at("09:26"), at("10:00"), at("16:01")] == ["before", "premarket", "open", "after"]
    sat = C.phase(C.at(date(2026, 12, 26), "10:00"))
    assert sat["phase"] == "closed" and sat["session"] == "2026-12-28"


# ---------------------------------------------------------------- sessions and features
def test_sessions_take_checkpoints_from_hourly_bars(world):
    p, *_ = world
    bars = p.source.hourly["ABC"]
    s = M.sessions(bars)
    d = s.index[-2]
    day = bars[bars.index.date == d]
    reg = day[(day.index >= C.at(d, "09:30")) & (day.index < C.at(d, "16:00"))]
    row = s.loc[d]
    assert row["full"] and row["cp_09:30"] == reg["open"].iloc[0] and row["cp_10:30"] == reg["close"].iloc[0]
    assert row["cp_16:00"] == reg["close"].iloc[-1] == row["close"]
    assert row["pm"] == day[day.index == C.at(d, "09:00")]["close"].iloc[0]  # the last pre-market trade
    gappy = M.sessions(bars.drop(C.at(d, "12:30")))
    assert not gappy.loc[d, "full"]  # a missing hour (or an early close) is not trained on


def test_nothing_from_the_day_itself_reaches_its_features(world):
    p, *_ = world
    bars = p.source.hourly["ABC"]
    spy = M.sessions(p.source.hourly["SPY"])
    d = M.sessions(bars).index[-1]
    before = M.sessions(bars[bars.index < C.at(d, "09:30")])
    assert d not in before.index
    shocked = bars.copy()
    shocked.loc[shocked.index >= C.at(d, "09:30"), ["open", "high", "low", "close"]] *= 1.5
    again = M.sessions(shocked[shocked.index < C.at(d, "09:30")])
    f1 = M.features(before, spy, [d], {d: 101.0}, {})
    f2 = M.features(again, spy, [d], {d: 101.0}, {})
    pd.testing.assert_frame_equal(f1, f2)
    X, _ = M.dataset(M.sessions(bars), spy, d)
    assert X.index.max() < d


# ---------------------------------------------------------------- the model
def test_model_finds_a_real_signal_and_beats_the_baseline(world):
    p, *_ = world
    m = M.train(M.sessions(p.source.hourly["ABC"]), M.sessions(p.source.hourly["SPY"]), TODAY, "ABC")
    close = m["targets"]["16:00"]
    assert close["skill"] > 0.1 and close["blend"] > 0.5 and close["direction_hit"] > 0.6
    gap = m["features"].index("pm_gap")
    assert close["coef"][gap] < 0  # the planted gap fade
    assert m["n_sessions"] >= M.MIN_SESSIONS and m["n_test"] > 0 and m["data_to"] < TODAY.isoformat()


def test_model_without_signal_stays_near_the_baseline():
    days = trading_days(TODAY, 300)
    spy, mg = synth(days, seed=3, fade=0.0, start=500)
    abc, _ = synth(days, seed=4, fade=0.0, market_gaps=mg)
    m = M.train(M.sessions(abc), M.sessions(spy), TODAY, "ABC")
    assert m["targets"]["16:00"]["skill"] < 0.1  # nothing to find, and the test says so


def test_predict_keeps_low_and_high_around_the_path(world):
    p, *_ = world
    s, spy = M.sessions(p.source.hourly["ABC"]), M.sessions(p.source.hourly["SPY"])
    m = M.train(s, spy, TODAY, "ABC")
    x = M.features(s[s.index < TODAY], spy[spy.index < TODAY], [TODAY], {TODAY: s["close"].iloc[-2] * 1.03}, {}).iloc[0]
    pred = M.predict(m, x.to_dict())
    path = [pred[c]["y"] for c in M.PATH_TARGETS]
    assert pred["low"]["y"] <= min(path) and pred["high"]["y"] >= max(path)
    assert pred["16:00"]["y"] < 0  # a 3% gap up is expected to fade
    px = M.prices(pred, 100.0)
    assert px["16:00"]["lo"] < px["16:00"]["price"] < px["16:00"]["hi"]


def test_corrections_learn_bias_and_band_from_tracked_days(world):
    p, *_ = world
    m = M.train(M.sessions(p.source.hourly["ABC"]), M.sessions(p.source.hourly["SPY"]), TODAY, "ABC")
    assert M.corrections(m, [])["targets"]["16:00"] == {"blend": m["targets"]["16:00"]["blend"], "bias": 0.0,
                                                         "band_scale": 1.0, "days": 0}
    sigma = m["targets"]["16:00"]["sigma"]
    live = [{"raw": dict.fromkeys(M.TARGETS, 0.0), "naive": dict.fromkeys(M.TARGETS, 0.0),
             "actual": dict.fromkeys(M.TARGETS, 0.01 + (0.04 if i % 2 else -0.02))} for i in range(20)]
    c = M.corrections(m, live)["targets"]["16:00"]
    assert 0 < c["bias"] < 0.02  # the days ran ~1% above: corrected, but shrunk while there are only 20
    assert c["band_scale"] > 1 and c["days"] == 20  # errors far wider than the test's sigma widen the range
    assert sigma > 0


def test_save_and_load_round_trip(world, tmp_path):
    p, *_ = world
    m = M.train(M.sessions(p.source.hourly["ABC"]), M.sessions(p.source.hourly["SPY"]), TODAY, "ABC")
    path = M.save(m, tmp_path / "models")
    assert path.name == f"{TODAY}.json" and (path.parent / "latest.json").exists()
    assert M.load(path) == m
    path.write_text(path.read_text().replace(f'"version": {M.VERSION}', '"version": 99'))
    with pytest.raises(ValueError):
        M.load(path)


def test_not_enough_history():
    days = trading_days(TODAY, 60)
    abc, _ = synth(days, seed=5)
    with pytest.raises(M.NotEnoughData):
        M.train(M.sessions(abc), pd.DataFrame(), TODAY, "ABC")


# ---------------------------------------------------------------- scoring
def _forecast(ref=100.0, session=TODAY):
    final = {c: {"price": ref, "lo": ref * 0.98, "hi": ref * 1.02, "naive": ref} for c in M.PATH_TARGETS}
    final["16:00"] = {"price": ref * 0.99, "lo": ref * 0.97, "hi": ref * 1.01, "naive": ref}  # calls the day down
    final["low"] = {"price": ref * 0.98, "lo": ref * 0.96, "hi": ref, "naive": ref * 0.985}
    final["high"] = {"price": ref * 1.02, "lo": ref, "hi": ref * 1.04, "naive": ref * 1.015}
    return {"session": session.isoformat(), "pm_price": ref, "final": final}


def test_score_counts_only_checkpoints_that_have_passed():
    idx = pd.date_range(C.at(TODAY, "09:30"), C.at(TODAY, "15:59"), freq="1min")
    price = np.linspace(100, 103, len(idx))
    bars = pd.DataFrame({"open": price, "high": price + 0.1, "low": price - 0.1, "close": price, "volume": 1.0}, index=idx)
    live = M.score(_forecast(), bars[bars.index < C.at(TODAY, "11:00")], C.at(TODAY, "11:00"), final=False)
    got = [e["t"] for e in live["errors"] if e["actual"] is not None]
    assert got == ["09:30", "10:30"] and "low" not in live["actual"]
    assert live["errors"][1]["actual"] == pytest.approx(price[59])  # the 10:29 bar's close
    done = M.score(_forecast(), bars, C.at(TODAY, "16:30"), final=True)
    assert done["close_err_pct"] == pytest.approx((103 / 99 - 1) * 100, abs=0.01) and done["direction_hit"] is False
    assert done["low_so_far"] == pytest.approx(99.9) and set(done["actual"]) == set(M.TARGETS)
    assert done["in_band_pct"] < 100 and done["naive_mae_pct"] < done["mae_pct"]  # the call down cost it


# ---------------------------------------------------------------- database
def test_bars_are_rescaled_after_a_split(tmp_path):
    db = DB(tmp_path / "p.db")
    idx = pd.date_range(C.at(TODAY, "09:30"), periods=4, freq="1h")
    old = pd.DataFrame({"open": 200.0, "high": 201.0, "low": 199.0, "close": 200.0, "volume": 10.0}, index=idx)
    db.upsert_bars("ABC", "1h", old)
    new = (old.iloc[2:] / 2).assign(volume=20.0)  # a 2-for-1 split: Yahoo now shows every price halved
    db.upsert_bars("ABC", "1h", new)
    got = db.bars("ABC", "1h")
    assert list(got["close"]) == [100.0] * 4 and list(got["volume"]) == [20.0] * 4
    assert got.index[0] == idx[0]


def test_first_forecast_of_a_session_stands(tmp_path):
    db = DB(tmp_path / "p.db")
    base = {"ticker": "ABC", "session": "2026-12-22", "late": False, "prev_close": 1.0, "pm_price": 1.0, "raw": {},
            "naive": {}, "final": {"x": 1}, "adjustments": {}}
    first = db.add_forecast({**base, "made_at": "09:25"})
    second = db.add_forecast({**base, "made_at": "10:00", "final": {"x": 2}})
    assert second["id"] == first["id"] and second["final"] == {"x": 1} and second["made_at"] == "09:25"


# ---------------------------------------------------------------- a tracked day end to end
def test_a_tracked_day_preview_lock_follow_score_and_learn(world):
    p, clock, yahoo, days = world
    with pytest.raises(LookupError):
        p.track("NOPE")
    with pytest.raises(ValueError):
        p.track("BP.L")
    p.track("abc")

    v = p.view("ABC")  # 08:00: a preview, not stored
    assert v["status"] == "preview" and v["forecast"]["stored"] is False and not p.db.forecast("ABC", TODAY.isoformat())
    assert v["model"]["n_sessions"] >= M.MIN_SESSIONS

    clock.t = C.at(TODAY, "09:25")
    assert p.tick()["locked"] == ["ABC"]
    f = p.db.forecast("ABC", TODAY.isoformat())
    assert not f["late"] and f["pm_time"] == "09:24"
    assert f["pm_price"] == pytest.approx(yahoo.hourly["ABC"].loc[C.at(TODAY, "09:00"), "open"], rel=0.01)

    clock.t = C.at(TODAY, "11:05")
    v = p.view("ABC")
    assert v["status"] == "locked" and v["forecast"]["made_at"] == f["made_at"]  # locked: never recomputed
    done = [e["t"] for e in v["deviation"]["errors"] if e["actual"] is not None]
    assert done == ["09:30", "10:30"] and v["deviation"]["now"]["price"] > 0
    assert v["actual"]["points"][-1][0] <= C.minute("11:05")

    trained = [c for c in yahoo.calls if c == ("ABC", "1h")]
    clock.t = C.at(TODAY, "16:15")
    assert p.tick()["scored"] == [f"ABC {TODAY}"]
    ev = p.db.evaluation(f["id"])
    assert ev["final"] and set(ev["actual"]) == set(M.TARGETS) and ev["mae_pct"] is not None
    assert not p.db.bars("ABC", "5m", C.at(TODAY, "09:30"), C.at(TODAY, "16:00")).empty  # the day is kept to replay
    assert [c for c in yahoo.calls if c == ("ABC", "1h")] == trained  # the model wasn't retrained during the day
    assert len(list((p.model_dir / "ABC").glob("*.json"))) == 2  # the session's model + latest.json

    # the next morning's forecast learns from the scored day
    tomorrow = C.next_trading_day(TODAY)
    clock.t = C.at(tomorrow, "09:25")
    nxt = p.lock("ABC", tomorrow)
    assert nxt["adjustments"]["live_days"] == 1 and nxt["model_id"] != f["model_id"]
    hist = p.view("ABC", TODAY)
    assert hist["history"][0]["session"] == TODAY.isoformat() and hist["summary"]["days"] == 1


def test_late_lock_uses_pre_open_data_only(world):
    p, clock, yahoo, _ = world
    p.track("ABC")
    clock.t = C.at(TODAY, "14:00")
    late = p.lock("ABC", TODAY)
    assert late["late"] and late["pm_time"] == "09:29"
    # the same forecast made on time from the same pre-market price
    yahoo.hourly["ABC"] = yahoo.hourly["ABC"].copy()
    hourly = yahoo.hourly["ABC"]
    hourly.loc[hourly.index >= C.at(TODAY, "09:30"), ["open", "high", "low", "close"]] *= 1.2  # whatever the day did
    yahoo._min.clear()
    p._live.clear()
    again = p.build("ABC", TODAY, C.at(TODAY, "15:00"))
    assert again["pm_price"] == pytest.approx(late["pm_price"])
    assert again["final"]["16:00"]["price"] == pytest.approx(late["final"]["16:00"]["price"])


def test_untracked_stocks_get_previews_not_stored_forecasts(world):
    p, clock, *_ = world
    clock.t = C.at(TODAY, "11:00")
    v = p.view("ABC")
    assert v["status"] == "preview" and not v["tracked"] and p.db.forecast("ABC", TODAY.isoformat()) is None


def test_early_close_days_are_skipped(world):
    p, clock, *_ = world
    p.track("ABC")
    clock.t = C.at(date(2026, 12, 24), "10:00")
    assert p.tick()["locked"] == [] and p.view("ABC")["status"] == "early_close"


# ---------------------------------------------------------------- events and opening spikes
def test_results_move_the_session_that_first_trades_on_them():
    fri, mon = date(2026, 12, 18), date(2026, 12, 21)
    assert E.reaction_session(C.at(fri, "16:05")) == mon and E.reaction_session(C.at(fri, "07:00")) == fri
    assert E.reaction_session(C.at(date(2026, 12, 24), "16:05")) == date(2026, 12, 28)  # over Christmas
    assert E.earnings_sessions([C.at(fri, "16:05")], [fri], upcoming=mon) == {mon}
    kinds = [e["kind"] for e in E.on(date(2026, 12, 9), [C.at(date(2026, 12, 8), "16:05")])]
    assert kinds == ["earnings", "fomc"]
    nxt = E.upcoming([C.at(date(2027, 1, 20), "16:05")], TODAY)
    assert [(e["kind"], e["session"]) for e in nxt] == [("jobs", "2027-01-08"), ("cpi", "2027-01-13"),
                                                        ("earnings", "2027-01-21"), ("fomc", "2027-01-27")]


@pytest.fixture
def wild(world):
    """The same world, but ABC reports every 20 sessions and is four times as wild on the day after. It reports again
    the evening before today."""
    p, clock, yahoo, days = world
    hot = set(days[::-1][::20])
    yahoo.hourly["ABC"], _ = synth(days, seed=7, fade=0.0, wild=hot)
    yahoo.reports["ABC"] = [C.at(C.previous_trading_day(d), "16:05") for d in hot]
    p.track("ABC")
    return p, clock, yahoo, days


def test_spike_odds_and_ranges_rise_after_results(wild):
    p, clock, yahoo, days = wild
    clock.t = C.at(TODAY, "09:25")
    f = p.lock("ABC", TODAY)
    k = f["spike"]
    assert [e["kind"] for e in k["events"]] == ["earnings"] and "earnings" in {w["name"] for w in k["why"]}
    assert k["odds"] > 0.5 and k["day_ratio"] > 1.8 and all(h["ratio"] > 1.5 for h in k["hours"])
    calm = p.build("ABC", days[-2], C.at(days[-2], "09:25"))
    assert not calm["spike"]["events"] and calm["spike"]["odds"] < 0.4 < k["odds"]
    width = lambda x, cp: x["final"][cp]["hi"] / x["final"][cp]["lo"] - 1  # noqa: E731
    assert width(f, "16:00") > 1.5 * width(calm, "16:00") and width(f, "10:30") > 1.5 * width(calm, "10:30")
    for side, sign in (("up_case", 1), ("down_case", -1)):
        path = k[side]["path"]
        assert [m for m, _ in path] == sorted({m for m, _ in path})  # forward in time
        assert max(sign * y for _, y in path) == pytest.approx(sign * k[side]["peak"]) and sign * k[side]["peak"] >= k["size"]


def test_spike_forecast_knows_nothing_after_the_open(wild):
    p, clock, yahoo, days = wild
    s = M.sessions(yahoo.hourly["ABC"])
    before, reports = s[s.index < TODAY], yahoo.reports["ABC"]
    pm = float(s.at[TODAY, "pm"])
    vix = pd.Series(np.linspace(15, 30, len(days)), index=days)
    live = S.frame(before, reports, vix, TODAY, pm)[list(S.FEATURES)]
    later = vix.copy()
    later.loc[TODAY] = 90.0  # today's VIX close isn't known in the morning
    pd.testing.assert_series_equal(live.loc[TODAY], S.frame(before, reports, later, TODAY, pm)[list(S.FEATURES)].loc[TODAY])
    # and a day looks the same in training as it did on its own morning
    pd.testing.assert_series_equal(live.loc[TODAY], S.frame(s, reports, vix)[list(S.FEATURES)].loc[TODAY])


def test_a_fed_day_moves_the_afternoon_not_the_open(world):
    """Planted: on Fed days the 14:30 hour is four times as wide."""
    days = trading_days(TODAY, 700)
    bars, _ = synth(days, seed=9, fade=0.0)
    fed = [C.at(d, "14:30") for d in days if d in E.FOMC]
    mid = (bars.loc[fed, "high"] + bars.loc[fed, "low"]) / 2
    half = (bars.loc[fed, "high"] - bars.loc[fed, "low"]) * 2
    bars.loc[fed, "high"], bars.loc[fed, "low"] = mid + half, mid - half
    s = M.sessions(bars)
    d = date(2026, 12, 9)
    model = S.train({"ABC": S.frame(s[s.index < d], [], None)}, "ABC")
    k = S.forecast(model, S.frame(s[s.index < d], [], None, d, None), E.on(d, []))
    ratio = {h["t"]: h["ratio"] for h in k["hours"]}
    assert ratio["14:30"] > 2 and 0.7 < ratio["09:30"] < 1.4
    assert model["test"]["range_skill"]["14:30"] > 0.05


def test_the_opening_is_scored_and_kept(wild):
    p, clock, *_ = wild
    clock.t = C.at(TODAY, "09:25")
    f = p.lock("ABC", TODAY)
    clock.t = C.at(TODAY, "10:00")
    assert p.view("ABC")["deviation"]["opening"]["done"] is False
    clock.t = C.at(TODAY, "16:15")
    p.tick()
    o = p.db.evaluation(f["id"])["opening"]
    moved = max(np.log1p(o["up_pct"] / 100), -np.log1p(o["down_pct"] / 100))
    assert o["done"] and o["odds"] == pytest.approx(f["spike"]["odds"])
    assert (o["spike"] != "none") == (moved >= f["spike"]["size"])
    v = p.view("ABC")
    assert v["summary"]["spike_days"] == 1 and v["history"][0]["opening"]["spike"] == o["spike"]
    assert v["forecast"]["spike"]["up_case"]["peak"] > v["forecast"]["pm_price"] > v["forecast"]["spike"]["down_case"]["peak"]
    assert {r["kind"] for r in v["events"]["past"]} >= {"earnings", "ordinary"}


def test_without_enough_history_the_forecast_still_works(world):
    p, clock, yahoo, days = world
    s = M.sessions(yahoo.hourly["ABC"]).iloc[-160:]
    assert S.train({"ABC": S.frame(s, [], None)}, "ABC") is None
    m = M.with_spikes(M.train(M.sessions(yahoo.hourly["ABC"]), pd.DataFrame(), TODAY, "ABC"), None)
    assert M.summary(m)["spike"] is None


def test_a_database_and_model_from_before_the_spikes_still_work(world, tmp_path):
    import json
    import sqlite3
    p, clock, *_ = world
    old = tmp_path / "old.db"
    con = sqlite3.connect(old)
    con.executescript("""CREATE TABLE forecasts (id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, session TEXT NOT NULL,
        made_at TEXT NOT NULL, late INTEGER NOT NULL, model_id INTEGER, prev_close REAL, pm_price REAL, pm_time TEXT,
        raw TEXT, naive TEXT, final TEXT, adjustments TEXT, UNIQUE (ticker, session));
        CREATE TABLE evaluations (forecast_id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, session TEXT NOT NULL,
        final INTEGER NOT NULL, updated_at TEXT NOT NULL, actual TEXT, errors TEXT, mae_pct REAL, naive_mae_pct REAL,
        close_err_pct REAL, low_err_pct REAL, high_err_pct REAL, direction_hit INTEGER, in_band_pct REAL);
        INSERT INTO forecasts VALUES (1,'ABC','2026-12-21','x',0,NULL,1,1,NULL,'{}','{}','{}','{}');
        INSERT INTO evaluations VALUES (1,'ABC','2026-12-21',1,'x','{}','[]',1,1,1,1,1,1,80);""")
    con.commit()
    con.close()
    h = DB(old).history("ABC")
    assert h[0]["spike"] is None and h[0]["sigma"] is None and h[0]["opening"] is None and DB(old)

    p.track("ABC")
    model, row = p.model_for("ABC", TODAY)
    from pathlib import Path
    Path(row["path"]).write_text(json.dumps({**model, "version": 1}))
    assert p.model_for("ABC", TODAY)[0]["version"] == M.VERSION  # retrained, not an error


# ---------------------------------------------------------------- API
def test_api(world, monkeypatch):
    from seasonality.web import app as web
    p, clock, *_ = world
    monkeypatch.setattr(TR, "_predictor", p)
    c = web.app.test_client()
    assert c.post("/api/predict/track", json={"ticker": "ABC"}).status_code == 200
    assert c.post("/api/predict/track", json={"ticker": "NOPE"}).status_code == 404
    assert c.post("/api/predict/track", json={"ticker": "^GSPC"}).status_code == 422
    clock.t = C.at(TODAY, "10:45")
    d = c.get("/api/predict/ABC").get_json()
    assert d["status"] == "locked" and d["forecast"]["late"] and len(d["forecast"]["path"]) == len(M.PATH_TARGETS)
    assert c.get("/api/predict").get_json()["tracked"][0]["locked"]
    assert c.get("/api/predict/ABC?date=nope").status_code == 400
    assert c.delete("/api/predict/track/ABC").status_code == 200
    assert c.delete("/api/predict/track/ABC").status_code == 404
    assert c.get("/ideas/predict").status_code == 200
