"""The intraday model: from what is known before the open, the day's price path at the open, at the end of each
hour and at the close, plus the day's low (the drop) and high.

Every target is a log return from the reference price: the last pre-market trade (the previous close when there was
none). The baseline it has to beat ("naive") says the price stays where pre-market left it all day, and that the low
and high sit their average distance away.

Features, all known before 09:30 ET on the day forecast:
    pm_gap, abs_pm_gap    the pre-market move from the previous close (and its size)
    ret_1d/5d/20d         returns to the previous close
    range_1d              the previous day's high-low range
    vol_20d               20-day volatility of daily returns
    ma20_dist             the previous close against its 20-day average
    rsi14                 14-day RSI, centred on 50
    last_hour             the previous day's last half hour (momentum into the close)
    mkt_pm_gap, mkt_ret_1d  the same pre-market move and day return for the market (SPY)
    monday                first trading day of the week

One ridge regression per target on standardized features, recent sessions weighted more. The penalty is chosen per
target by a walk-forward test (train on the past only, predict the next block of sessions, repeat), and that test's
out-of-sample errors set how far the model is trusted over the baseline (the blend weight) and the width of the 80%
band. Days you tracked live add to both, and correct any bias the model shows (`corrections`).

That test finds almost no skill in the path: which way a day goes can't be known before the open. How far it goes can,
so the volatility model in spikes.py takes over the band, the low and the high whenever it has enough history, and adds
the odds of an opening spike (`with_spikes`, and `predict`'s `spike`).
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from seasonality.predictor import calendar as C

VERSION = 2              # 2: the volatility model (spikes.py) sets the ranges, the low and the high
PATH_TARGETS = C.CHECKPOINTS
TARGETS = (*PATH_TARGETS, "low", "high")
FEATURES = ("pm_gap", "abs_pm_gap", "ret_1d", "ret_5d", "ret_20d", "range_1d", "vol_20d", "ma20_dist", "rsi14",
            "last_hour", "mkt_pm_gap", "mkt_ret_1d", "monday")
REGULAR_STARTS = ("09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:30")  # Yahoo's hourly bars in a full day
ALPHAS = (0.01, 0.1, 0.3, 1.0, 3.0, 10.0, 100.0)
HALF_LIFE = 250          # sessions: a session this old counts half as much as the latest
MIN_SESSIONS = 150       # complete sessions needed to train
MIN_TRAIN = 120          # the walk-forward test's first training window
TEST_BLOCK = 20          # ... then it predicts this many sessions at a time
Z80 = 1.2816             # the 80% band is ±1.28 standard deviations
LIVE_WEIGHT = 3.0        # a tracked day counts this much against one walk-forward test day (the latest weighs 1)
BIAS_PRIOR = 10.0        # bias corrections are shrunk as if this many unbiased days came before
BAND_PRIOR = 10.0
BAND_LIMITS = (0.6, 2.5)
STALE_BAR = timedelta(minutes=5)  # during the day, a checkpoint waits for a bar this close to it


class NotEnoughData(ValueError):
    pass


# ---------------------------------------------------------------- sessions, features and targets
def sessions(bars: pd.DataFrame) -> pd.DataFrame:
    """One row per trading day from hourly bars (New York time index, pre/post included).

    full: the day has every regular hourly bar (early closes and gappy days are not trained on)
    cp_<HH:MM>: price at each checkpoint; hi_/lo_<HH:MM>: the high and low of the hour starting then;
    low/high/close/last_open: the regular session's
    pm: the last pre-market trade (NaN when there was none)
    """
    if bars.empty:
        return pd.DataFrame()
    b = bars.dropna(subset=["close"])
    hm = pd.Index(b.index.strftime("%H:%M"))
    day = pd.Index(b.index.date)
    pre_mask = (hm >= "04:00") & (hm < "09:30")
    reg_mask = (hm >= "09:30") & (hm < "16:00")
    pm = b["close"][pre_mask].groupby(day[pre_mask]).last()
    rows = {}
    for d, g in b[reg_mask].groupby(day[reg_mask]):
        starts = tuple(g.index.strftime("%H:%M"))
        row = {"full": starts == REGULAR_STARTS, "open": g["open"].iloc[0], "close": g["close"].iloc[-1],
               "low": g["low"].min(), "high": g["high"].max(), "last_open": g["open"].iloc[-1]}
        if row["full"]:
            row["cp_09:30"] = g["open"].iloc[0]
            for start, cp in zip(REGULAR_STARTS, PATH_TARGETS[1:]):
                bar = g.iloc[starts.index(start)]
                row[f"cp_{cp}"], row[f"hi_{start}"], row[f"lo_{start}"] = bar["close"], bar["high"], bar["low"]
        rows[d] = row
    out = pd.DataFrame.from_dict(rows, orient="index").sort_index()
    out["pm"] = pm.reindex(out.index)
    out.index = pd.Index(out.index, name="session")
    return out


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _state(s: pd.DataFrame) -> pd.DataFrame:
    """Each day's indicators as of its close: what the next morning's forecast knows."""
    c = s["close"]
    lr = np.log(c).diff()
    return pd.DataFrame({
        "close": c,
        "ret_1d": lr,
        "ret_5d": np.log(c / c.shift(5)),
        "ret_20d": np.log(c / c.shift(20)),
        "range_1d": np.log(s["high"] / s["low"]),
        "vol_20d": lr.rolling(20).std(),
        "ma20_dist": np.log(c / c.rolling(20).mean()),
        "rsi14": (_rsi(c) - 50) / 50,
        "last_hour": np.log(c / s["last_open"]),
    }, index=s.index)


def _asof(state: pd.DataFrame, days: list[date]) -> pd.DataFrame:
    """For each day, the state at the last close strictly before it."""
    pos = np.searchsorted(np.array(state.index, dtype="datetime64[D]"), np.array(days, dtype="datetime64[D]"),
                          side="left") - 1
    out = state.iloc[np.clip(pos, 0, None)].copy()
    out.loc[pos < 0] = np.nan
    out.index = pd.Index(days)
    return out


def features(stock: pd.DataFrame, market: pd.DataFrame, days: list[date], pm: dict | pd.Series,
             mkt_pm: dict | pd.Series) -> pd.DataFrame:
    """Feature rows for `days` from the sessions before each one and that morning's pre-market prices.
    Also returns ref (the price targets are measured from) and prev_close."""
    st = _asof(_state(stock), days)
    mk = _asof(_state(market), days) if not market.empty else pd.DataFrame(index=pd.Index(days), columns=["close", "ret_1d"])
    pm = pd.Series(pm, dtype=float).reindex(days)
    mkt_pm = pd.Series(mkt_pm, dtype=float).reindex(days)
    ref = pm.where(pm > 0, st["close"])
    gap = np.log(ref / st["close"])
    mgap = np.log(mkt_pm.where(mkt_pm > 0) / mk["close"].astype(float)).fillna(0.0)
    f = pd.DataFrame({
        "pm_gap": gap, "abs_pm_gap": gap.abs(),
        **{k: st[k] for k in ("ret_1d", "ret_5d", "ret_20d", "range_1d", "vol_20d", "ma20_dist", "rsi14", "last_hour")},
        "mkt_pm_gap": mgap, "mkt_ret_1d": mk["ret_1d"].astype(float).fillna(0.0),
        "monday": [float(pd.Timestamp(d).weekday() == 0) for d in days],
        "ref": ref, "prev_close": st["close"], "has_pm": pm.notna() & (pm > 0),
    }, index=pd.Index(days, name="session"))
    return f


def targets(stock: pd.DataFrame, ref: pd.Series) -> pd.DataFrame:
    s = stock.reindex(ref.index)
    out = {cp: np.log(s[f"cp_{cp}"] / ref) for cp in PATH_TARGETS}
    out["low"], out["high"] = np.log(s["low"] / ref), np.log(s["high"] / ref)
    t = pd.DataFrame(out, index=ref.index)
    return t[s["full"].fillna(False).astype(bool).values]


def dataset(stock: pd.DataFrame, market: pd.DataFrame, before: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Training rows: every complete session before `before` with its features and targets."""
    days = [d for d in stock.index if d < before and stock.at[d, "full"]]
    mkt_pm = market["pm"] if "pm" in market else {}
    f = features(stock, market, days, stock["pm"], mkt_pm)
    y = targets(stock, f["ref"])
    ok = f[list(FEATURES)].notna().all(axis=1) & y.notna().all(axis=1).reindex(f.index, fill_value=False)
    return f[ok], y[ok.reindex(y.index, fill_value=False)]


# ---------------------------------------------------------------- ridge
def _recency(n: int) -> np.ndarray:
    return 0.5 ** ((n - 1 - np.arange(n)) / HALF_LIFE)


def _scale(X: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    sw = w / w.sum()
    mean = sw @ X
    std = np.sqrt(sw @ (X - mean) ** 2)
    return mean, np.where(std > 1e-12, std, 1.0)


def _fit(Xs: np.ndarray, Y: np.ndarray, w: np.ndarray, alpha: float) -> tuple[np.ndarray, np.ndarray]:
    """Weighted ridge on standardized X with an unpenalized intercept. Y: (n, targets). Returns (coef (F, T), intercept)."""
    sw = w / w.sum()
    xm, ym = sw @ Xs, sw @ Y
    Xc, Yc = Xs - xm, Y - ym
    A = (Xc * sw[:, None]).T @ Xc + alpha * np.eye(Xs.shape[1])
    coef = np.linalg.solve(A, (Xc * sw[:, None]).T @ Yc)
    return coef, ym - xm @ coef


def _naive(Y: np.ndarray, w: np.ndarray) -> np.ndarray:
    """The baseline: no move from the reference price along the path; the average distance for low and high."""
    out = np.zeros(Y.shape[1])
    for j, name in enumerate(TARGETS):
        if name in ("low", "high"):
            out[j] = (w / w.sum()) @ Y[:, j]
    return out


def walk_forward(X: np.ndarray, Y: np.ndarray) -> dict:
    """Out-of-sample predictions for every alpha: train on sessions before each block, predict the block."""
    n = len(X)
    start = max(MIN_TRAIN, n // 4)
    preds = {a: [] for a in ALPHAS}
    naive, idx = [], []
    for lo in range(start, n, TEST_BLOCK):
        hi = min(lo + TEST_BLOCK, n)
        w = _recency(lo)
        mean, std = _scale(X[:lo], w)
        Xs, Xt = (X[:lo] - mean) / std, (X[lo:hi] - mean) / std
        for a in ALPHAS:
            coef, b = _fit(Xs, Y[:lo], w, a)
            preds[a].append(Xt @ coef + b)
        naive.append(np.tile(_naive(Y[:lo], w), (hi - lo, 1)))
        idx.extend(range(lo, hi))
    return {"pred": {a: np.vstack(p) for a, p in preds.items()}, "naive": np.vstack(naive), "idx": np.array(idx)}


def train(stock: pd.DataFrame, market: pd.DataFrame, session: date, ticker: str = "") -> dict:
    """Fit the model for `session` on every complete session before it. Returns the model as a plain dict."""
    f, y = dataset(stock, market, session)
    if len(f) < MIN_SESSIONS:
        raise NotEnoughData(f"{ticker or 'This stock'} has {len(f)} complete trading days of hourly history; "
                            f"the model needs {MIN_SESSIONS}.")
    X, Y = f[list(FEATURES)].to_numpy(float), y[list(TARGETS)].to_numpy(float)
    cv = walk_forward(X, Y)
    Yt = Y[cv["idx"]]
    wt = _recency(len(Yt))  # the latest test sessions count most, as they will for tomorrow
    wt_n = wt / wt.sum()
    out_targets, best_alpha = {}, {}
    for j, name in enumerate(TARGETS):
        mse = {a: float(wt_n @ (Yt[:, j] - cv["pred"][a][:, j]) ** 2) for a in ALPHAS}
        a = min(mse, key=mse.get)
        m, nv, yy = cv["pred"][a][:, j], cv["naive"][:, j], Yt[:, j]
        num, den = float(wt_n @ ((m - nv) * (yy - nv))), float(wt_n @ (m - nv) ** 2)
        blend = float(np.clip(num / den, 0, 1)) if den > 0 else 0.0
        p = nv + blend * (m - nv)
        rmse, naive_rmse = math.sqrt(wt_n @ (yy - p) ** 2), math.sqrt(wt_n @ (yy - nv) ** 2)
        best_alpha[name] = a
        out_targets[name] = {"alpha": a, "blend": blend, "blend_num": num, "blend_den": den, "sigma": rmse,
                             "rmse": rmse, "naive_rmse": naive_rmse,
                             "skill": 1 - (rmse / naive_rmse) ** 2 if naive_rmse > 0 else 0.0}
        if name in PATH_TARGETS:
            moved = np.abs(p) > 1e-6
            out_targets[name]["direction_hit"] = float(np.mean(np.sign(p[moved]) == np.sign(yy[moved]))) if moved.any() else None

    w = _recency(len(X))
    mean, std = _scale(X, w)
    Xs = (X - mean) / std
    naive = _naive(Y, w)
    for a in set(best_alpha.values()):
        coef, b = _fit(Xs, Y, w, a)
        for j, name in enumerate(TARGETS):
            if best_alpha[name] == a:
                out_targets[name].update(coef=coef[:, j].tolist(), intercept=float(b[j]), naive=float(naive[j]))
    return {
        "version": VERSION, "ticker": ticker, "session": session.isoformat(),
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "data_from": f.index[0].isoformat(), "data_to": f.index[-1].isoformat(),
        "n_sessions": len(f), "n_test": len(cv["idx"]), "test_weight": float(wt.sum()), "half_life": HALF_LIFE,
        "features": list(FEATURES), "x_mean": mean.tolist(), "x_std": std.tolist(), "targets": out_targets,
    }


def with_spikes(model: dict, spike: dict | None) -> dict:
    """Attach the volatility model: the low and high targets are then judged on its test instead of the ridge's."""
    model["spike"] = spike
    for name, t in ((spike or {}).get("trust") or {}).items():
        model["targets"][name] |= t
    return model


# ---------------------------------------------------------------- learning from tracked days
def corrections(model: dict, live: list[dict]) -> dict:
    """Adjustments from the days you tracked (newest first; each with the forecast's raw model output, its baseline and
    what really happened, all as log returns from the reference price, and its own sigmas when it had them):

    blend:      the walk-forward test's trust in the model over the baseline, with each tracked day added to it
    bias:       the average error the model still makes on those days, shrunk toward zero while there are few
    band_scale: how much wider (or narrower) the 80% band has to be to hold the real prices as often as it should
    """
    out = {"live_days": len(live), "targets": {}}
    for name in TARGETS:
        t = model["targets"][name]
        rows = [(d["raw"][name], d["naive"][name], d["actual"][name], (d.get("sigma") or {}).get(name) or t["sigma"])
                for d in live
                if all(isinstance(d.get(k), dict) and d[k].get(name) is not None for k in ("raw", "naive", "actual"))]
        n = len(rows)
        num, den = t["blend_num"], t["blend_den"]
        if n:
            m, nv, y, sig = (np.array(c, dtype=float) for c in zip(*rows))
            k = LIVE_WEIGHT / model["test_weight"]  # the test's sums are per unit of weight; its latest day weighs 1
            num += k * float(np.sum((m - nv) * (y - nv)))
            den += k * float(np.sum((m - nv) ** 2))
        blend = float(np.clip(num / den, 0, 1)) if den > 0 else t["blend"]
        bias, scale = 0.0, 1.0
        if n:
            resid = y - (nv + blend * (m - nv))
            bias = float(resid.mean() * n / (n + BIAS_PRIOR))
            z2 = ((resid - bias) / np.maximum(sig, 1e-9)) ** 2
            scale = float(np.clip(math.sqrt((z2.sum() + BAND_PRIOR) / (n + BAND_PRIOR)), *BAND_LIMITS))
        out["targets"][name] = {"blend": blend, "bias": bias, "band_scale": scale, "days": n}
    return out


def predict(model: dict, x: dict, adj: dict | None = None, spike: dict | None = None) -> dict:
    """{target: {"raw", "naive", "y", "sigma"}} in log returns from the reference price, for one feature row.
    spike: this morning's volatility forecast (spikes.forecast), which sets the sigmas, the low and the high."""
    xv = (np.array([x[k] for k in model["features"]], dtype=float) - np.array(model["x_mean"])) / np.array(model["x_std"])
    out = {}
    for name in TARGETS:
        t = model["targets"][name]
        a = (adj or {}).get("targets", {}).get(name, {})
        raw = float(t["intercept"] + xv @ np.array(t["coef"]))
        sigma = t["sigma"]
        if spike:
            sigma = spike["sigma"][name]
            raw = spike.get(name, raw)  # low and high only: the path keeps the ridge's
        blend = a.get("blend", t["blend"])
        y = t["naive"] + blend * (raw - t["naive"]) + a.get("bias", 0.0)
        out[name] = {"raw": raw, "naive": t["naive"], "y": y, "sigma": sigma * a.get("band_scale", 1.0)}
    # the day's low can't be above any point on the expected path, nor its high below one
    path = [out[c]["y"] for c in PATH_TARGETS]
    out["low"]["y"] = min(out["low"]["y"], min(path))
    out["high"]["y"] = max(out["high"]["y"], max(path))
    return out


def prices(pred: dict, ref: float) -> dict:
    """Prices from predicted log returns: the expected price and its 80% band per target."""
    return {k: {"price": ref * math.exp(v["y"]), "lo": ref * math.exp(v["y"] - Z80 * v["sigma"]),
                "hi": ref * math.exp(v["y"] + Z80 * v["sigma"]), "naive": ref * math.exp(v["naive"])}
            for k, v in pred.items()}


# ---------------------------------------------------------------- saving
def save(model: dict, folder: Path) -> Path:
    """Write the model as JSON: <folder>/<TICKER>/<session>.json, plus latest.json."""
    d = folder / model["ticker"].replace("^", "_")
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{model['session']}.json"
    text = json.dumps(model, indent=1)
    path.write_text(text)
    (d / "latest.json").write_text(text)
    return path


def load(path: Path | str) -> dict:
    m = json.loads(Path(path).read_text())
    if m.get("version") != VERSION:
        raise ValueError(f"model file {path} is version {m.get('version')}; this app reads version {VERSION}")
    return m


def summary(model: dict) -> dict:
    """What the page shows about a model: when, on what, and how its walk-forward test went."""
    return {k: model[k] for k in ("ticker", "session", "trained_at", "data_from", "data_to", "n_sessions", "n_test")} | {
        "targets": {n: {k: t.get(k) for k in ("alpha", "blend", "rmse", "naive_rmse", "skill", "direction_hit")}
                    for n, t in model["targets"].items()},
        "spike": model.get("spike") and {k: model["spike"][k] for k in ("stocks", "n_rows", "spike_size", "test")}}


# ---------------------------------------------------------------- scoring a day
def score(forecast: dict, day_bars: pd.DataFrame, now: datetime, final: bool) -> dict:
    """How far the day has strayed from its forecast so far. day_bars: that day's minute bars (New York time).

    A checkpoint counts once its time has passed: the open is the first regular bar's open, each later checkpoint
    the close of the last bar that started before it."""
    session = date.fromisoformat(forecast["session"])
    ref, pred = forecast["pm_price"], forecast["final"]
    b = day_bars[(day_bars.index >= C.at(session, C.OPEN)) & (day_bars.index < C.at(session, C.close_time(session)))]
    b = b.dropna(subset=["close"])
    rows, actual = [], {}
    for cp in PATH_TARGETS:
        p = pred[cp]
        t = C.at(session, cp)
        a = None
        if not b.empty and (final or now >= t):
            if cp == "09:30":
                a = float(b["open"].iloc[0])
            else:
                before = b[b.index < t]
                fresh = len(before) and (final or before.index[-1] >= t - STALE_BAR)  # a lagging feed waits
                a = float(before["close"].iloc[-1]) if fresh else None
        if a is not None:
            actual[cp] = math.log(a / ref)
        rows.append({"t": cp, "minute": C.minute(cp), "predicted": p["price"], "lo": p["lo"], "hi": p["hi"],
                     "naive": p["naive"], "actual": a,
                     "err_pct": None if a is None else (a / p["price"] - 1) * 100,
                     "naive_err_pct": None if a is None else (a / p["naive"] - 1) * 100,
                     "in_band": None if a is None else bool(p["lo"] <= a <= p["hi"])})
    done = [r for r in rows if r["actual"] is not None]
    low = float(b["low"].min()) if not b.empty else None
    high = float(b["high"].max()) if not b.empty else None
    if final and low is not None:
        actual["low"], actual["high"] = math.log(low / ref), math.log(high / ref)
    close = next((r for r in rows if r["t"] == "16:00" and r["actual"] is not None), None)
    pc = pred["16:00"]["price"]
    return {
        "final": final, "actual": actual, "errors": rows,
        "mae_pct": float(np.mean([abs(r["err_pct"]) for r in done])) if done else None,
        "naive_mae_pct": float(np.mean([abs(r["naive_err_pct"]) for r in done])) if done else None,
        "close_err_pct": close["err_pct"] if close else None,
        "low_so_far": low, "high_so_far": high,
        "low_err_pct": (low / pred["low"]["price"] - 1) * 100 if final and low else None,
        "high_err_pct": (high / pred["high"]["price"] - 1) * 100 if final and high else None,
        "direction_hit": (None if not close or abs(pc / ref - 1) < 1e-6
                          else bool(np.sign(pc - ref) == np.sign(close["actual"] - ref))),
        "in_band_pct": float(np.mean([r["in_band"] for r in done]) * 100) if done else None,
        "opening": _opening(forecast, b, session, final),
    }


def _opening(forecast: dict, regular: pd.DataFrame, session: date, final: bool) -> dict | None:
    """The first hour against the forecast odds of a spike: how far the price got from pre-market, and whether that was
    a spike (up, down or none)."""
    spike, ref = forecast.get("spike"), forecast["pm_price"]
    end = C.at(session, PATH_TARGETS[1])
    b = regular[regular.index < end]
    if not spike or b.empty:
        return None
    up, down = math.log(float(b["high"].max()) / ref), -math.log(float(b["low"].min()) / ref)
    done = final or bool((regular.index >= end).any())
    side = "up" if up >= down else "down"
    hit = max(up, down) >= spike["size"]
    return {"up_pct": math.expm1(up) * 100, "down_pct": math.expm1(-down) * 100, "done": done,
            "spike": side if hit else "none" if done else None, "odds": spike["odds"]}
