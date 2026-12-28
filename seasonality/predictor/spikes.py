"""How violent the day will be, hour by hour, and the odds and size of a spike at the open.

Which way a stock goes after the open can hardly be known before it (see model.py: about zero skill). How *far* it goes
can: volatility clusters, comes in the first hour, follows a big overnight gap, and jumps on schedule with earnings and
Fed decisions. So this model forecasts the high-low range of each regular hour, and everything else follows from it:

    the 80% range      wider on days (and after hours) that will move, tighter on calm ones
    the low and high   their usual distance in units of the day's forecast volatility
    the opening spike  the odds that the price gets unusually far from the pre-market price in the first hour, and what
                       the price did on past mornings when it did: one path for a spike up, one for a spike down

One ridge regression per hour on log(range / the stock's own 60-day normal for that hour). Because that ratio is
comparable between stocks, it's trained on every stock in the database at once: one stock has only four earnings days a
year. Odds, paths and test results all come from walk-forward predictions, i.e. days the model hadn't seen.

Tested and left out: the jobs report and CPI. They're out at 08:30, so the pre-market gap already carries them, and
adding them didn't improve the forecast.
"""
from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd

from seasonality.predictor import calendar as C
from seasonality.predictor import events as E

HOURS = ("09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:30")
CHECKPOINTS = C.CHECKPOINTS
FEATURES = ("range_1d", "range_5d", "open_range_1d", "gap_root", "gap", "vix", "vix_1d", "earnings", "fomc", "monday")
NORMAL = 60              # sessions that define a stock's normal range for each hour
MIN_NORMAL = 20
HALF_LIFE = 250          # sessions
ALPHA = 0.003
TEST_BLOCK = 20
MIN_TRAIN_DAYS = 120     # sessions before the walk-forward test's first prediction
MIN_ROWS = 250           # out-of-sample stock-days needed to use the model at all
MIN_OWN = 60             # ... and of the stock itself, to calibrate on it rather than on every stock
SPIKE_RATE = 0.20        # a spike is a first-hour move this stock makes on 1 morning in 5
SPIKE_DAYS = 250
MIN_LIKE = 40            # past spike mornings behind a scenario path
# Inside the first hour, from 5-minute bars of 28 large stocks, Oct-Dec 2026 (330 spike mornings): the median share of
# the way to the extreme that the price had covered 5 and 15 minutes after the open, and when the extreme came.
SHAPE = {"up": {"5": 0.36, "15": 0.61, "peak": 32}, "down": {"5": 0.38, "15": 0.50, "peak": 52}}


# ---------------------------------------------------------------- features
def frame(s: pd.DataFrame, earnings: list, vix: pd.Series | None, session: date | None = None,
          pm: float | None = None) -> pd.DataFrame:
    """One row per complete session (features known before its open, then what happened), plus one for `session` with
    this morning's pre-market price. s: model.sessions of bars before that session's open."""
    if s.empty:
        return pd.DataFrame()
    last_close = float(s["close"].iloc[-1])
    s = s.assign(prev_close=s["close"].shift(1))[s["full"].astype(bool)].drop(columns="full").astype(float)
    if session is not None:
        s = pd.concat([s, pd.DataFrame({"pm": float(pm) if pm else np.nan, "prev_close": last_close}, index=[session])])
    L = pd.DataFrame({h: np.log(np.log(s[f"hi_{h}"] / s[f"lo_{h}"]).clip(lower=1e-5))
                      for h in HOURS}, index=s.index)
    normal = L.rolling(NORMAL, min_periods=MIN_NORMAL).mean().shift(1)
    day = L.mean(axis=1)
    day_normal = day.rolling(NORMAL, min_periods=MIN_NORMAL).mean()
    vol = np.log(s["close"]).diff().rolling(NORMAL, min_periods=MIN_NORMAL).std().shift(1)
    ref = s["pm"].where(s["pm"] > 0, s["prev_close"])
    gap = (np.log(ref / s["prev_close"]).abs() / vol).clip(upper=6)
    f = pd.DataFrame(index=s.index)
    f["range_1d"] = (day - day_normal).shift(1)
    f["range_5d"] = (day.rolling(5).mean() - day_normal).shift(1)
    f["open_range_1d"] = (L["09:30"] - L["09:30"].rolling(NORMAL, min_periods=MIN_NORMAL).mean()).shift(1)
    f["gap_root"], f["gap"] = np.sqrt(gap), gap
    f["vix"], f["vix_1d"] = _vix(vix, s.index)
    done = [d for d in s.index if d != session]
    mine = E.earnings_sessions(earnings, done, session)
    f["earnings"] = [float(d in mine) for d in s.index]
    f["fomc"] = [float(d in E.FOMC) for d in s.index]
    f["monday"] = [float(d.weekday() == 0) for d in s.index]
    for h in HOURS:
        f[f"n_{h}"], f[f"y_{h}"] = normal[h], L[h] - normal[h]
    for cp in CHECKPOINTS:
        f[f"p_{cp}"] = np.log(s[f"cp_{cp}"] / ref)
    f["low"], f["high"] = np.log(s["low"] / ref), np.log(s["high"] / ref)
    f["up"], f["down"] = np.log(s["hi_09:30"] / ref), -np.log(s["lo_09:30"] / ref)
    f["pm_gap"] = np.log(ref / s["prev_close"])
    return f


def _vix(vix: pd.Series | None, days: pd.Index) -> tuple[np.ndarray, np.ndarray]:
    """The VIX at the last close before each day against its own 60-day normal, and its last daily change (logs)."""
    zero = np.zeros(len(days))
    if vix is None or len(vix) < MIN_NORMAL + 2:
        return zero, zero
    v = np.log(vix.sort_index())
    t = pd.DataFrame({"level": v - v.rolling(NORMAL, min_periods=MIN_NORMAL).mean(), "chg": v.diff()}).fillna(0.0)
    pos = np.searchsorted(np.array(v.index, dtype="datetime64[D]"), np.array(days, dtype="datetime64[D]"), side="left") - 1
    ok = pos >= 0
    return (np.where(ok, t["level"].to_numpy()[pos], 0.0), np.where(ok, t["chg"].to_numpy()[pos], 0.0))


# ---------------------------------------------------------------- the regression
def _fit(f: pd.DataFrame, days: np.ndarray) -> dict:
    X, Y = f[list(FEATURES)].to_numpy(float), f[[f"y_{h}" for h in HOURS]].to_numpy(float)
    age = len(days) - 1 - np.searchsorted(days, f["day"].to_numpy())
    w = 0.5 ** (age / HALF_LIFE)
    w /= w.sum()
    mean = w @ X
    std = np.sqrt(w @ (X - mean) ** 2)
    std = np.where(std > 1e-9, std, 1.0)
    Z = (X - mean) / std
    ym = w @ Y
    coef = np.linalg.solve((Z * w[:, None]).T @ Z + ALPHA * np.eye(Z.shape[1]), (Z * w[:, None]).T @ (Y - ym))
    return {"x_mean": mean.tolist(), "x_std": std.tolist(), "coef": coef.tolist(), "intercept": ym.tolist()}


def _ranges(fit: dict, f: pd.DataFrame) -> np.ndarray:
    """The forecast high-low range of each hour (log), one row per day."""
    Z = (f[list(FEATURES)].to_numpy(float) - np.array(fit["x_mean"])) / np.array(fit["x_std"])
    return np.exp(Z @ np.array(fit["coef"]) + np.array(fit["intercept"]) + f[[f"n_{h}" for h in HOURS]].to_numpy(float))


def _spread(R: np.ndarray) -> np.ndarray:
    """The day's volatility up to each checkpoint: hours add up as independent moves do. The open counts as a first hour
    in miniature (its own scale is calibrated)."""
    cum = np.sqrt(np.cumsum(R ** 2, axis=1))
    return np.column_stack([R[:, 0], cum])


def _auc(y: np.ndarray, p: np.ndarray) -> float | None:
    """The chance that a morning with a spike was given higher odds than one without."""
    n = int(y.sum())
    if n == 0 or n == len(y):
        return None
    rank = pd.Series(p).rank().to_numpy()
    return float((rank[y].sum() - n * (n + 1) / 2) / (n * (len(y) - n)))


def train(pool: dict[str, pd.DataFrame], ticker: str) -> dict | None:
    """Fit on every stock's frame() and test it walk-forward. None when there isn't enough history to test it."""
    need = [*FEATURES, *(f"{k}_{h}" for h in HOURS for k in "ny"), *(f"p_{c}" for c in CHECKPOINTS), "low", "high", "up", "down"]
    parts = [f.assign(ticker=t, day=np.array(f.index, dtype="datetime64[D]")).dropna(subset=need)
             for t, f in pool.items() if not f.empty]
    parts = [p for p in parts if len(p)]
    if ticker not in {p["ticker"].iloc[0] for p in parts}:
        return None
    f = pd.concat(parts).sort_values(["day", "ticker"], kind="stable").reset_index(drop=True)
    days = np.unique(f["day"].to_numpy())
    pos = np.searchsorted(days, f["day"].to_numpy())
    tests = []
    for lo in range(max(MIN_TRAIN_DAYS, len(days) // 4), len(days), TEST_BLOCK):
        tr, te = f[pos < lo], f[(pos >= lo) & (pos < lo + TEST_BLOCK)]
        if len(tr) < MIN_TRAIN_DAYS or te.empty:
            continue
        tests.append((te, _ranges(_fit(tr, days[:lo]), te)))
    if sum(len(te) for te, _ in tests) < MIN_ROWS:
        return None
    t = pd.concat([te for te, _ in tests]).reset_index(drop=True)
    R = np.vstack([r for _, r in tests])
    Q = _spread(R)
    mine = (t["ticker"] == ticker).to_numpy()
    own = mine if mine.sum() >= MIN_OWN else np.ones(len(t), bool)
    age = len(days) - 1 - np.searchsorted(days, t["day"].to_numpy())
    w = 0.5 ** (age / HALF_LIFE)

    def mean(x, m):
        return float(np.average(x[m], weights=w[m]))

    P = t[[f"p_{c}" for c in CHECKPOINTS]].to_numpy(float)
    path_scale = {c: math.sqrt(mean((P[:, i] / Q[:, i]) ** 2, own)) for i, c in enumerate(CHECKPOINTS)}
    D = Q[:, -1]
    ends = {}
    for k in ("low", "high"):
        z = t[k].to_numpy(float) / D
        m = mean(z, own)
        ends[k] = {"mean": m, "std": math.sqrt(mean((z - m) ** 2, own))}

    # the opening spike, in units of the forecast first-hour range
    up, down = t["up"].to_numpy(float), t["down"].to_numpy(float)
    zu, zd, zp = up / R[:, 0], down / R[:, 0], P / Q
    latest = f[f["ticker"] == ticker].tail(SPIKE_DAYS)
    size = float(np.quantile(np.maximum(latest["up"], latest["down"]), 1 - SPIKE_RATE))
    model = {"features": list(FEATURES), **_fit(f, days), "stocks": sorted(f["ticker"].unique()), "n_rows": len(f),
             "path_scale": path_scale, **ends, "spike_size": size, "odds": _odds(zu, zd, zp)}
    model["test"] = _test(model, t, R, mine)
    model["trust"] = _trust(t[mine], R[mine], f[f["ticker"] == ticker], ends, w[mine])
    return model


GRID = [round(0.2 + 0.1 * i, 1) for i in range(29)]  # spike sizes, in forecast first-hour ranges


def _odds(zu: np.ndarray, zd: np.ndarray, zp: np.ndarray) -> list[dict]:
    """For a spike of each size: how often it came, up and down, how far it went and what the price then did."""
    out, big = [], np.maximum(zu, zd)
    for z in GRID:
        row = {"z": z}
        for side, m, ext in (("up", zu >= zd, zu), ("down", zd > zu, zd)):
            hit = m & (big >= z)
            row[side] = float(hit.mean())
            like = hit if hit.sum() >= MIN_LIKE else m & (big >= np.sort(big[m])[-min(MIN_LIKE, int(m.sum()))]) if m.any() else hit
            row[f"{side}_peak"] = max(z, float(np.median(ext[like]))) if like.any() else z
            row[f"{side}_path"] = np.median(zp[like], axis=0).round(4).tolist() if like.any() else [0.0] * len(CHECKPOINTS)
        out.append(row)
    return out


def _at(odds: list[dict], z: float) -> dict:
    """The table's row for a spike of size z, interpolated."""
    zs = [r["z"] for r in odds]
    z = min(max(z, zs[0]), zs[-1])
    i = min(max(int(np.searchsorted(zs, z)), 1), len(zs) - 1)
    a, b = odds[i - 1], odds[i]
    k = (z - a["z"]) / (b["z"] - a["z"])
    mix = lambda x, y: ([mix(p, q) for p, q in zip(x, y)] if isinstance(x, list) else x * (1 - k) + y * k)  # noqa: E731
    return {n: mix(a[n], b[n]) for n in a}


def _test(model: dict, t: pd.DataFrame, R: np.ndarray, mine: np.ndarray) -> dict:
    """How the walk-forward predictions did. A spike in the test is measured with the stock's trailing size, as live."""
    y = t[[f"y_{h}" for h in HOURS]].to_numpy(float)
    pred = np.log(R) - t[[f"n_{h}" for h in HOURS]].to_numpy(float)
    skill = lambda m: (1 - ((y[m] - pred[m]) ** 2).sum(0) / np.maximum((y[m] ** 2).sum(0), 1e-12))  # noqa: E731
    big = np.maximum(t["up"], t["down"])
    size = big.groupby(t["ticker"]).transform(lambda x: x.rolling(SPIKE_DAYS, min_periods=60).quantile(1 - SPIKE_RATE).shift(1))
    ok = size.notna().to_numpy()
    out = {"days": int(len(t)), "own_days": int(mine.sum()), "from": str(t["day"].min())[:10], "to": str(t["day"].max())[:10],
           "range_skill": dict(zip(HOURS, skill(np.ones(len(t), bool)).tolist()))}
    if mine.any():
        out["own_range_skill"] = dict(zip(HOURS, skill(mine).tolist()))
    if ok.sum() >= 100:
        hit = (big >= size).to_numpy()[ok]
        p = np.array([(lambda r: r["up"] + r["down"])(_at(model["odds"], z)) for z in (size.to_numpy()[ok] / R[ok, 0])])
        base = hit.mean()
        out |= {"spikes": int(hit.sum()), "spike_rate": float(base), "auc": _auc(hit, p),
                "brier_skill": float(1 - ((p - hit) ** 2).mean() / max(base * (1 - base), 1e-12))}
        top, low = p >= np.quantile(p, 0.8), p <= np.quantile(p, 0.2)
        out |= {"top_odds": float(p[top].mean()), "top_rate": float(hit[top].mean()),
                "low_odds": float(p[low].mean()), "low_rate": float(hit[low].mean())}
        g = t["pm_gap"].to_numpy(float)[ok][hit]
        went = np.where(t["up"].to_numpy()[ok][hit] >= t["down"].to_numpy()[ok][hit], 1, -1)
        if (g != 0).sum() >= 20:
            out["with_gap"] = float((np.sign(g[g != 0]) == went[g != 0]).mean())
    return out


def _trust(t: pd.DataFrame, R: np.ndarray, own: pd.DataFrame, ends: dict, w: np.ndarray) -> dict | None:
    """The low and high in the same terms as model.train's targets: how far to believe this forecast over the baseline
    (the stock's average distance on the days before)."""
    if len(t) < MIN_OWN:
        return None
    D, w = _spread(R)[:, -1], w / w.sum()
    out = {}
    for k in ("low", "high"):
        naive = own[k].shift(1).expanding(20).mean().set_axis(own["day"]).reindex(t["day"]).to_numpy(float)
        y, m = t[k].to_numpy(float), ends[k]["mean"] * D
        ok = np.isfinite(naive)
        y, m, nv, ww = y[ok], m[ok], naive[ok], w[ok] / w[ok].sum()
        num, den = float(ww @ ((m - nv) * (y - nv))), float(ww @ (m - nv) ** 2)
        b = float(np.clip(num / den, 0, 1)) if den > 0 else 0.0
        rmse, base = (math.sqrt(ww @ (y - x) ** 2) for x in (nv + b * (m - nv), nv))
        out[k] = {"blend": b, "blend_num": num, "blend_den": den, "sigma": rmse, "rmse": rmse, "naive_rmse": base,
                  "skill": 1 - (rmse / base) ** 2 if base > 0 else 0.0}
    return out


# ---------------------------------------------------------------- one morning's forecast
def forecast(model: dict, f: pd.DataFrame, events: list[dict]) -> dict | None:
    """What the model says for frame()'s last row (this morning), in log returns from the pre-market price."""
    x = f.iloc[-1:]
    if x[[*FEATURES, *(f"n_{h}" for h in HOURS)]].isna().any(axis=None):
        return None
    R = _ranges(model, x)
    Q, r = _spread(R)[0], R[0]
    normal = np.exp(x[[f"n_{h}" for h in HOURS]].to_numpy(float)[0])
    size = model["spike_size"]
    row = _at(model["odds"], size / r[0])
    out = {
        "hours": [{"t": h, "range": float(a), "normal": float(n), "ratio": float(a / n)} for h, a, n in zip(HOURS, r, normal)],
        "day_ratio": float(np.sqrt((r ** 2).sum() / (normal ** 2).sum())),
        "sigma": {c: float(model["path_scale"][c] * q) for c, q in zip(CHECKPOINTS, Q)}
                 | {k: float(model[k]["std"] * Q[-1]) for k in ("low", "high")},
        "low": float(model["low"]["mean"] * Q[-1]), "high": float(model["high"]["mean"] * Q[-1]),
        "size": size, "odds": row["up"] + row["down"], "normal_odds": SPIKE_RATE, "up": row["up"], "down": row["down"],
        "events": events, "why": _why(model, x, events),
    }
    for side, sign in (("up", 1), ("down", -1)):
        path = [float(z * q) for z, q in zip(row[f"{side}_path"], Q)]
        peak = max(row[f"{side}_peak"] * r[0], sign * path[0], sign * path[1], size)
        shape = SHAPE[side]
        pts = [[570, path[0]], [575, sign * shape["5"] * peak], [585, sign * shape["15"] * peak],
               [570 + shape["peak"], sign * peak]]
        pts += [[C.minute(c), y] for c, y in zip(CHECKPOINTS[1:], path[1:])]
        out[f"{side}_case"] = {"peak": sign * peak, "path": pts}
    return out


def _why(model: dict, x: pd.DataFrame, events: list[dict]) -> list[dict]:
    """What moves this morning's opening odds away from normal: each input's push on the first hour's range, in %."""
    z = (x[list(FEATURES)].to_numpy(float)[0] - np.array(model["x_mean"])) / np.array(model["x_std"])
    push = dict(zip(FEATURES, z * np.array(model["coef"])[:, 0]))
    groups = {"overnight gap": ("gap", "gap_root"), "recent volatility": ("range_1d", "range_5d", "open_range_1d"),
              "VIX": ("vix", "vix_1d"), "earnings": ("earnings",), "Fed day": ("fomc",), "Monday": ("monday",)}
    on = {e["kind"] for e in events}
    out = [{"name": n, "push_pct": float(math.expm1(sum(push[k] for k in ks)) * 100)} for n, ks in groups.items()
           if not (n == "earnings" and "earnings" not in on) and not (n == "Fed day" and "fomc" not in on)
           and not (n == "Monday" and not x["monday"].iloc[0])]
    return sorted((o for o in out if abs(o["push_pct"]) >= 2), key=lambda o: -abs(o["push_pct"]))
