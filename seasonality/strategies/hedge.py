"""Overnight tab (code name "hedge"): one-night trades in leveraged ETFs on the day's hottest names, with a fixed budget.

How picks are chosen, using the leveraged ETFs' own prices and volume (that's where traders pile in):

  heat      average cross-sectional percentile of today's return, 5-day return and relative volume
  eligible  above its 20-day average, up today, volume at or above its 20-day average, not a blow-off
            (today's move < 2.5 sigma), >= $10M average daily dollar volume, and no earnings for the
            underlying before the next close
  market    trade only when QQQ is above its 50-day average and VIX is below 25; otherwise stay in cash

The plan splits the budget across the top N picks, buys near the close and sells the next trading day:
at the stop (1 sigma below entry), at the target (1.5 sigma above), otherwise at the next close. A
position is never held more than one night. The backtest replays exactly this rule over the last year.

Trading 212 (UK/EU accounts) can't trade US leveraged ETFs, so each pick is mapped to the London-listed
leveraged ETP on the same underlying (e.g. NVDL -> Leverage Shares 2x NVIDIA). Paper (Practice) only.
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from datetime import time as dtime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from seasonality.broker import trading212 as T
from seasonality.market.prices import CACHE_DIR, fetch_earnings_dates, fetch_ohlcv

log = logging.getLogger(__name__)
ET, UK = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
JOURNAL = CACHE_DIR / "hedge_trades.json"

STOP_SIGMA = 1.0        # stop this many daily sigmas below entry
TARGET_SIGMA = 1.5      # take profit this many sigmas above
BLOWOFF_SIGMA = 2.5     # skip names already up more than this today (overnight give-backs are common)
COST_PCT = 0.10         # assumed spread + slippage per side, % of trade value
MIN_DOLLAR_VOL = 10e6   # average daily $ volume, so fills are realistic
VIX_MAX = 25.0
MIN_ETP_PRICE = 0.10    # decayed ETPs quoted at pennies have huge spreads


@dataclass(frozen=True)
class LevETF:
    etf: str
    underlying: str
    leverage: int
    name: str
    t212_pattern: str | None   # regex on Trading 212 instrument names; None = no London ETP
    index: bool = False


UNIVERSE = [
    LevETF("NVDL", "NVDA", 2, "NVIDIA", r"\bNVIDIA\b"),
    LevETF("TSLL", "TSLA", 2, "Tesla", r"\bTesla\b"),
    LevETF("MSTU", "MSTR", 2, "Strategy (MicroStrategy)", r"\bMicroStrategy\b"),
    LevETF("CONL", "COIN", 2, "Coinbase", r"\bCoinbase\b"),
    LevETF("AMDL", "AMD", 2, "AMD", r"\bAMD\b"),
    LevETF("PLTU", "PLTR", 2, "Palantir", r"\bPalantir\b"),
    LevETF("AAPU", "AAPL", 2, "Apple", r"\bApple\b"),
    LevETF("MSFU", "MSFT", 2, "Microsoft", r"\bMicrosoft\b"),
    LevETF("AMZU", "AMZN", 2, "Amazon", r"\bAmazon\b"),
    LevETF("GGLL", "GOOGL", 2, "Alphabet", r"\bAlphabet\b"),
    LevETF("METU", "META", 2, "Meta", r"\bMeta Platforms\b"),
    LevETF("AVGX", "AVGO", 2, "Broadcom", r"\bBroadcom\b"),
    LevETF("MUU", "MU", 2, "Micron", r"\bMicron\b"),
    LevETF("NFXL", "NFLX", 2, "Netflix", r"\bNetflix\b"),
    LevETF("TQQQ", "QQQ", 3, "Nasdaq-100", r"\bNasdaq[- ]?100\b", index=True),
    LevETF("UPRO", "SPY", 3, "S&P 500", r"\bS&P 500\b", index=True),
    LevETF("SOXL", "SOXX", 3, "Semiconductors", r"PHLX Semiconductor|Long Semiconductors", index=True),
    LevETF("TECL", "XLK", 3, "US tech sector", None, index=True),
    LevETF("TNA", "IWM", 3, "Russell 2000", None, index=True),
    LevETF("FAS", "XLF", 3, "US financials", None, index=True),
    LevETF("LABU", "XBI", 3, "Biotech", None, index=True),
]
BY_ETF = {x.etf: x for x in UNIVERSE}
BASELINE = "TQQQ"


# ---------------------------------------------------------------- clock
def market_clock(now: datetime | None = None) -> dict:
    """US and London session state. Ignores exchange holidays."""
    now = (now or datetime.now(ET)).astimezone(ET)
    uk = now.astimezone(UK)
    us_open = now.weekday() < 5 and dtime(9, 30) <= now.time() < dtime(16, 0)
    lse_open = uk.weekday() < 5 and dtime(8, 0) <= uk.time() < dtime(16, 30)
    mins = (now.hour * 60 + now.minute) - (9 * 60 + 30)
    frac = min(1.0, max(0.05, mins / 390)) if us_open else None
    # US extended hours (pre-market 04:00–09:30, after hours 16:00–20:00 ET), when quotes still change.
    ext_session = None
    if now.weekday() < 5 and dtime(4, 0) <= now.time() < dtime(9, 30):
        ext_session = "pre"
    elif now.weekday() < 5 and dtime(16, 0) <= now.time() < dtime(20, 0):
        ext_session = "post"
    if us_open and now.time() >= dtime(15, 30):
        phase, advice = "closing", "US closing window: the best time to buy US leveraged ETFs for the overnight hold."
    elif us_open:
        phase, advice = "open", ("US market open. Picks use live prices; volume is scaled up for the time of day. "
                                 "For US ETFs, buy in the last 30 minutes (15:30–16:00 ET).")
    elif now.weekday() < 5 and now.time() < dtime(9, 30):
        phase, advice = "pre", "Before the US open. Sell yesterday's positions after the open; new picks firm up during the day."
    else:
        phase, advice = "closed", "US market closed. Picks use the last close; orders queue for the next open."
    t212 = ("London ETPs (Trading 212) trade 08:00–16:30 UK. Trade them while both markets are open "
            "(14:30–16:30 UK), when the ETP tracks live US prices; buy and sell in the same window a day apart.")
    return {"now_et": now.strftime("%a %H:%M ET"), "now_uk": uk.strftime("%H:%M UK"), "today": now.date().isoformat(),
            "phase": phase, "us_open": us_open, "ext_session": ext_session, "lse_open": lse_open, "overlap": us_open and lse_open,
            "session_fraction": frac, "advice": advice, "t212_advice": t212}


# ---------------------------------------------------------------- signals
def features(px: dict[str, pd.DataFrame], etfs: list[str], session_frac: float | None = None) -> dict[str, pd.DataFrame]:
    """Per-date, per-ETF signals. With session_frac, the last (partial) day's volume is scaled up to a full day."""
    c, v = px["close"][etfs], px["volume"][etfs].astype(float)
    if session_frac:
        v = v.copy()
        v.iloc[-1] = v.iloc[-1] / session_frac
    ret1 = c.pct_change(fill_method=None) * 100
    ret5 = c.pct_change(5, fill_method=None) * 100
    rvol = v / v.shift(1).rolling(20, min_periods=15).mean()
    ma20 = c.rolling(20).mean()
    vol20 = ret1.rolling(20, min_periods=15).std()
    dvol = (c * v).shift(1).rolling(20, min_periods=15).mean()
    heat = (ret1.rank(axis=1, pct=True) + ret5.rank(axis=1, pct=True) + rvol.rank(axis=1, pct=True)) / 3 * 100
    checks = {
        "above_ma20": c > ma20,
        "up_today": ret1 > 0,
        "active": rvol >= 1.0,
        "not_blowoff": ret1 < BLOWOFF_SIGMA * vol20,
        "liquid": dvol >= MIN_DOLLAR_VOL,
    }
    eligible = _all(checks)
    return {"close": c, "ret1": ret1, "ret5": ret5, "rvol": rvol, "ma20": ma20, "vol20": vol20, "dvol": dvol,
            "heat": heat, "eligible": eligible & heat.notna() & vol20.notna(), **checks}


def _all(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    it = iter(frames.values())
    out = next(it).copy()
    for f in it:
        out &= f
    return out


REASONS = {"above_ma20": "below 20-day average", "up_today": "down today", "active": "volume below average",
           "not_blowoff": "already spiked (>2.5σ)", "liquid": "thin trading"}


def market_gate(px: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Risk-on when QQQ is above its 50-day average and VIX is under VIX_MAX."""
    c = px["close"]
    qqq = c["QQQ"] if "QQQ" in c else pd.Series(np.nan, c.index)
    vix = c["^VIX"].ffill() if "^VIX" in c else pd.Series(np.nan, c.index)
    ma50 = qqq.rolling(50).mean()
    qqq_ok = (qqq > ma50) | ma50.isna()
    vix_ok = (vix < VIX_MAX) | vix.isna()
    return pd.DataFrame({"qqq": qqq, "qqq_ma50": ma50, "vix": vix, "qqq_ok": qqq_ok, "vix_ok": vix_ok,
                         "risk_on": qqq_ok & vix_ok})


def earnings_block(earnings: dict[str, pd.DatetimeIndex], day: pd.Timestamp, nxt: pd.Timestamp) -> dict[str, str]:
    """ETFs whose underlying reports on `day` (possibly after the close) or `nxt`: an overnight gap risk."""
    out = {}
    for x in UNIVERSE:
        for d in earnings.get(x.underlying, []):
            if day.normalize() <= d <= nxt.normalize():
                out[x.etf] = f"earnings {d:%b %d}"
                break
    return out


def choose(feat: dict, gate: pd.DataFrame | None, day: pd.Timestamp, n: int, blocked: dict | None = None) -> list[str]:
    """Top-n eligible ETFs by heat on `day`; none when the market gate is off (pass gate=None to ignore it)."""
    if gate is not None and day in gate.index and not bool(gate.at[day, "risk_on"]):
        return []
    heat = feat["heat"].loc[day][feat["eligible"].loc[day]]
    heat = heat.drop([e for e in (blocked or {}) if e in heat.index])
    return list(heat.sort_values(ascending=False).index[:n])


def levels(entry: float, sigma_pct: float) -> tuple[float, float]:
    return entry * (1 - STOP_SIGMA * sigma_pct / 100), entry * (1 + TARGET_SIGMA * sigma_pct / 100)


def exit_price(o: float, h: float, lo: float, c: float, stop: float, target: float) -> tuple[float, str]:
    """Next-day exit from a daily bar. If both levels are touched we assume the stop came first (conservative)."""
    if o <= stop:
        return o, "gap below stop"
    if lo <= stop:
        return stop, "stop"
    if o >= target:
        return o, "gap above target"
    if h >= target:
        return target, "target"
    return c, "close"


# ---------------------------------------------------------------- backtest
def backtest(px: dict[str, pd.DataFrame], feat: dict, gate: pd.DataFrame, earnings: dict, n: int, budget: float,
             days: int = 250) -> dict:
    c = feat["close"]
    idx = c.index
    start = max(60, len(idx) - 1 - days)
    trades = []
    test_days = idx[start + 1:]
    for i in range(start, len(idx) - 1):
        day, nxt = idx[i], idx[i + 1]
        picks = choose(feat, gate, day, n, earnings_block(earnings, day, nxt))
        for etf in picks:
            entry, sigma = c.at[day, etf], feat["vol20"].at[day, etf]
            bar = [px[k].at[nxt, etf] for k in ("open", "high", "low", "close")]
            if not all(np.isfinite([entry, sigma, *bar])):
                continue
            stop, target = levels(entry, sigma)
            out, how = exit_price(*bar, stop, target)
            ret = (out / entry - 1) * 100 - 2 * COST_PCT
            trades.append({"date": day, "exit_date": nxt, "etf": etf, "entry": entry, "exit": out, "how": how,
                           "ret_pct": ret, "pnl": budget / len(picks) * ret / 100})
    tr = pd.DataFrame(trades, columns=["date", "exit_date", "etf", "entry", "exit", "how", "ret_pct", "pnl"])
    daily = tr.groupby("exit_date")["pnl"].sum().reindex(test_days, fill_value=0.0)
    equity = daily.cumsum()

    base = BASELINE if BASELINE in px["close"] else None
    base_daily = pd.Series(0.0, test_days)
    if base:
        r = px["close"][base].pct_change(fill_method=None).reindex(test_days) * 100 - 2 * COST_PCT
        base_daily = (budget * r.fillna(0) / 100)
    base_eq = base_daily.cumsum()

    wins, losses = tr.loc[tr.pnl > 0, "pnl"].sum(), -tr.loc[tr.pnl < 0, "pnl"].sum()
    traded = daily[daily != 0]
    summary = {
        "days_tested": len(test_days),
        "days_traded": int(tr["exit_date"].nunique()) if len(tr) else 0,
        "trades": len(tr),
        "win_rate": float((tr.pnl > 0).mean() * 100) if len(tr) else np.nan,
        "day_win_rate": float((traded > 0).mean() * 100) if len(traded) else np.nan,
        "avg_trade_pct": float(tr.ret_pct.mean()) if len(tr) else np.nan,
        "avg_day_pnl": float(traded.mean()) if len(traded) else np.nan,
        "total_pnl": float(equity.iloc[-1]) if len(equity) else 0.0,
        "best_day": float(daily.max()) if len(daily) else np.nan,
        "worst_day": float(daily.min()) if len(daily) else np.nan,
        "max_drawdown": float((equity - equity.cummax()).min()) if len(equity) else 0.0,
        "profit_factor": float(wins / losses) if losses > 0 else np.nan,
        "exits": tr["how"].value_counts().to_dict() if len(tr) else {},
        "baseline": base,
        "baseline_total_pnl": float(base_eq.iloc[-1]) if len(base_eq) else 0.0,
        "baseline_max_drawdown": float((base_eq - base_eq.cummax()).min()) if len(base_eq) else 0.0,
        "from": test_days[0] if len(test_days) else None,
        "to": test_days[-1] if len(test_days) else None,
    }
    by_etf = (tr.groupby("etf").agg(trades=("pnl", "size"), win_rate=("pnl", lambda s: (s > 0).mean() * 100),
                                    avg_ret=("ret_pct", "mean")) if len(tr) else pd.DataFrame())
    return {"summary": summary, "trades": tr, "by_etf": by_etf,
            "equity": pd.DataFrame({"strategy": equity, "baseline": base_eq})}


# ---------------------------------------------------------------- Trading 212 mapping
def _leverage(name: str) -> int | None:
    m = re.search(r"(?<![-\d])(\d)x\b", name)
    return int(m.group(1)) if m else None


def t212_matches(instruments: list[dict]) -> dict[str, dict]:
    """ETF -> best London-listed long leveraged ETP on the same underlying (2x or 3x; USD lines first)."""
    out = {}
    for x in UNIVERSE:
        if not x.t212_pattern:
            continue
        cands = []
        for ins in instruments:
            name, tk = ins.get("name") or "", ins.get("ticker") or ""
            if ins.get("type") != "ETF" or not tk.endswith("l_EQ") or not re.search(x.t212_pattern, name):
                continue
            if re.search(r"short|inverse|-\d", name, re.I):
                continue
            lev = _leverage(name)
            ccy = ins.get("currencyCode")
            if lev not in (2, 3) or ccy not in ("USD", "GBX"):
                continue
            cands.append((ccy != "USD", abs(lev - x.leverage), tk, {**ins, "leverage": lev}))
        if cands:
            ins = min(cands, key=lambda c: c[:3])[3]
            out[x.etf] = {"ticker": ins["ticker"], "name": ins.get("name"), "currency": ins.get("currencyCode"),
                          "leverage": ins["leverage"], "yahoo": f"{ins.get('shortName') or ins['ticker'][:-4]}.L"}
    return out


def etp_quotes(matches: dict[str, dict]) -> dict[str, dict]:
    """Latest London price for each mapped ETP, plus its value in USD (GBX lines are converted)."""
    syms = [m["yahoo"] for m in matches.values()]
    if not syms:
        return {}
    try:
        px = fetch_ohlcv([*syms, "GBPUSD=X"], period="10d", min_rows=1)["close"]
    except Exception as e:
        log.warning("ETP quotes failed: %s", e)
        return {}
    gbpusd = px["GBPUSD=X"].dropna().iloc[-1] if "GBPUSD=X" in px and px["GBPUSD=X"].notna().any() else np.nan
    out = {}
    for etf, m in matches.items():
        s = px[m["yahoo"].upper()].dropna() if m["yahoo"].upper() in px else pd.Series(dtype=float)
        if s.empty or (pd.Timestamp.today().normalize() - s.index[-1]).days > 5:
            continue
        last = float(s.iloc[-1])
        usd = last if m["currency"] == "USD" else last / 100 * gbpusd
        if not (usd >= MIN_ETP_PRICE):
            continue
        out[etf] = {"price": last, "price_usd": usd, "as_of": s.index[-1],
                    "ret1": float((s.iloc[-1] / s.iloc[-2] - 1) * 100) if len(s) > 1 else np.nan}
    return out


def live_quotes(tickers: list[str]) -> dict[str, dict]:
    """Latest price and change vs the previous close. During US hours Yahoo's daily bar holds the live price."""
    out = {}

    def add(symbols: list[str], period: str) -> None:
        try:
            px = fetch_ohlcv(symbols, period=period, min_rows=2)["close"]
        except Exception as e:
            log.warning("Live quotes failed: %s", e)
            return
        for t in px.columns:
            s = px[t].dropna()
            if len(s) >= 2:
                out[t] = {"price": float(s.iloc[-1]), "change_pct": float((s.iloc[-1] / s.iloc[-2] - 1) * 100),
                          "as_of": s.index[-1]}
    add(tickers, "5d")
    # Yahoo at times has no week for futures (gold, oil), though its month holds the same days
    if futures := [t for t in tickers if t.endswith("=F") and t not in out]:
        add(futures, "1mo")
    return out


def ticker_items(r: HedgeResult, quotes: dict[str, dict], n: int = 10) -> list[dict]:
    """Hottest names from the plan (tonight's picks first), with live ETF and underlying prices."""
    picks = {p["etf"] for p in r.picks}
    rows = sorted(r.watchlist, key=lambda w: (w["etf"] not in picks, -np.nan_to_num(w["heat"], nan=-1)))[:n]
    out = []
    for w in rows:
        e, u = quotes.get(w["etf"], {}), quotes.get(w["underlying"], {})
        out.append({"etf": w["etf"], "underlying": w["underlying"], "name": w["name"], "leverage": w["leverage"],
                    "heat": w["heat"], "hot": w["eligible"], "pick": w["etf"] in picks,
                    "would_pick": w["etf"] in r.market.get("would_pick", []),
                    "etf_price": e.get("price", w["price"]), "etf_change": e.get("change_pct", w["ret1"]),
                    "price": u.get("price"), "change": u.get("change_pct")})
    return out


# ---------------------------------------------------------------- trade journal (which T212 positions are hedge trades)
_journal_lock = threading.Lock()


def journal() -> list[dict]:
    try:
        return json.loads(JOURNAL.read_text())
    except (FileNotFoundError, ValueError):
        return []


def _save(rows: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    JOURNAL.write_text(json.dumps(rows, indent=1))


def record_buy(row: dict) -> dict:
    with _journal_lock:
        rows = journal()
        row = {"id": uuid.uuid4().hex[:8], "bought_on": market_clock()["today"], "sold_on": None, **row}
        rows.append(row)
        _save(rows)
        return row


def mark_sold(t212_ticker: str, result: str = "sold") -> None:
    with _journal_lock:
        rows = journal()
        for r in rows:
            if r["t212_ticker"] == t212_ticker and not r["sold_on"]:
                r["sold_on"], r["result"] = market_clock()["today"], result
        _save(rows)


def open_trades(positions: list[dict] | None) -> list[dict]:
    """Unsold journal entries joined with live T212 positions. Entries whose position is gone are closed."""
    today = market_clock()["today"]
    pos = {(p.get("instrument") or {}).get("ticker"): p for p in (positions or [])}
    out = []
    for r in journal():
        if r["sold_on"]:
            continue
        p = pos.get(r["t212_ticker"])
        if positions is not None and p is None and r["bought_on"] < today:
            mark_sold(r["t212_ticker"], "position closed outside the app")
            continue
        price = (p or {}).get("currentPrice")
        avg = (p or {}).get("averagePricePaid") or r.get("ref_price")
        chg = (price / avg - 1) * 100 if price and avg else np.nan
        status = ("stop hit" if isinstance(chg, float) and chg <= -r["stop_pct"] else
                  "target hit" if isinstance(chg, float) and chg >= r["target_pct"] else "")
        out.append({**r, "position_quantity": (p or {}).get("quantityAvailableForTrading", (p or {}).get("quantity")),
                    "current_price": price, "avg_price": avg, "change_pct": chg,
                    "unrealized": ((p or {}).get("walletImpact") or {}).get("unrealizedProfitLoss"),
                    "due": r["bought_on"] < today, "status": status, "filled": p is not None})
    return out


# ---------------------------------------------------------------- run
@dataclass
class HedgeResult:
    picks: list[dict]
    watchlist: list[dict]
    market: dict
    clock: dict
    backtest: dict
    t212: dict
    settings: dict
    as_of: pd.Timestamp | None = None
    partial_day: bool = False
    warnings: list[str] = field(default_factory=list)


def _earnings() -> dict[str, pd.DatetimeIndex]:
    stocks = [x.underlying for x in UNIVERSE if not x.index]
    with ThreadPoolExecutor(8) as ex:
        return dict(zip(stocks, ex.map(fetch_earnings_dates, stocks)))


def hedge_plan(budget: float = 1000, n: int = 2, days: int = 250) -> HedgeResult:
    clock = market_clock()
    px = fetch_ohlcv([*BY_ETF, "QQQ", "^VIX"], period="2y")
    us_days = px["close"]["QQQ"].dropna().index  # VIX also prints on US holidays; keep US trading days only
    px = {k: v.loc[us_days] for k, v in px.items()}
    etfs = [e for e in BY_ETF if e in px["close"]]
    earnings = _earnings()
    gate = market_gate(px)

    last = px["close"].index[-1]
    partial = clock["us_open"] and last.date().isoformat() == clock["today"]
    feat = features(px, etfs, clock["session_fraction"] if partial else None)
    # Backtest on complete days only: a partial bar would be treated as a finished exit day.
    full = {k: v.iloc[:-1] for k, v in px.items()} if partial else px
    bt_feat = {k: v.iloc[:-1] for k, v in feat.items()} if partial else feat
    bt = backtest(full, bt_feat, gate.reindex(full["close"].index), earnings, n, budget, days)

    nxt = last + pd.offsets.BDay(1)
    blocked = earnings_block(earnings, last, nxt)
    chosen = choose(feat, gate, last, n, blocked)
    would_pick = choose(feat, None, last, n, blocked)  # what it would buy if the market filter were on

    t212 = {"configured": T.configured(), "environment": T.ENVIRONMENT, "error": None, "matches": {}, "quotes": {}}
    if t212["configured"]:
        try:
            t212["matches"] = t212_matches(T.client().instruments())
        except T.T212Error as e:
            t212["error"] = str(e)
    t212["quotes"] = etp_quotes(t212["matches"])

    def row(etf: str) -> dict:
        x, f = BY_ETF[etf], {k: v.at[last, etf] for k, v in feat.items()}
        stop, target = levels(f["close"], f["vol20"]) if np.isfinite(f["vol20"]) else (np.nan, np.nan)
        hist = bt["by_etf"].loc[etf].to_dict() if etf in bt["by_etf"].index else {}
        why = [REASONS[k] for k in REASONS if not bool(f[k])]
        if etf in blocked:
            why.append(blocked[etf])
        m, q = t212["matches"].get(etf), t212["quotes"].get(etf)
        return {"etf": etf, "underlying": x.underlying, "name": x.name, "leverage": x.leverage,
                "price": f["close"], "ret1": f["ret1"], "ret5": f["ret5"], "rvol": f["rvol"], "heat": f["heat"],
                "sigma": f["vol20"], "stop": stop, "target": target,
                "stop_pct": STOP_SIGMA * f["vol20"], "target_pct": TARGET_SIGMA * f["vol20"],
                "eligible": bool(f["eligible"]) and etf not in blocked, "why_not": why,
                "hist_trades": hist.get("trades", 0), "hist_win_rate": hist.get("win_rate", np.nan),
                "hist_avg_ret": hist.get("avg_ret", np.nan),
                "t212": ({**m, **q, "ratio": m["leverage"] / x.leverage} if m and q else
                         {**m, "unquoted": True} if m else None)}

    picks = []
    for etf in chosen:
        r = row(etf)
        alloc = budget / len(chosen)
        r["alloc"] = alloc
        r["shares"] = T.shares_for(alloc, r["price"])
        e = r["t212"]
        if e and not e.get("unquoted"):
            e["quantity"] = T.shares_for(alloc / e["price_usd"] * e["price"], e["price"])
            e["stop_pct"], e["target_pct"] = r["stop_pct"] * e["ratio"], r["target_pct"] * e["ratio"]
        picks.append(r)
    watch = sorted((row(e) for e in etfs), key=lambda r: -np.nan_to_num(r["heat"], nan=-1))

    g = gate.loc[last]
    market = {"risk_on": bool(g["risk_on"]), "qqq": g["qqq"], "qqq_ma50": g["qqq_ma50"], "vix": g["vix"],
              "qqq_ok": bool(g["qqq_ok"]), "vix_ok": bool(g["vix_ok"]), "vix_max": VIX_MAX,
              "next_day": nxt, "would_pick": would_pick}
    warnings = []
    if partial:
        warnings.append(f"Using live prices from today's session ({clock['now_et']}); picks can change until the close.")
    missing = [e for e in BY_ETF if e not in etfs]
    if missing:
        warnings.append(f"No price data for {', '.join(missing)}; skipped.")
    settings = {"budget": budget, "n": n, "days": days, "stop_sigma": STOP_SIGMA, "target_sigma": TARGET_SIGMA,
                "cost_pct": COST_PCT, "blowoff_sigma": BLOWOFF_SIGMA, "min_dollar_vol": MIN_DOLLAR_VOL}
    return HedgeResult(picks, watch, market, clock, bt, t212, settings, last, partial, warnings)


# ---------------------------------------------------------------- paper orders (Trading 212 Practice only)
def _position(c: T.Trading212, t212_ticker: str) -> dict | None:
    return next((p for p in c.positions() if (p.get("instrument") or {}).get("ticker") == t212_ticker), None)


def place_buy(t212_ticker: str, quantity: float, etf: str, ref_price: float, stop_pct: float, target_pct: float,
              batch: list[dict] | None = None) -> dict:
    """Paper market buy of a mapped ETP, recorded in the journal so it's sold the next day.
    Checked against your order limits first (risk.py); `batch` holds buys already made in the same Execute."""
    from seasonality.broker import risk as R

    c = T.client()
    if t212_ticker not in {m["ticker"] for m in t212_matches(c.instruments()).values()}:
        raise T.T212Error(f"{t212_ticker} isn't one of the Overnight tab's leveraged ETPs", 400)
    if not (ref_price > 0):
        raise T.T212Error("A price is needed to check the order against your limits", 400)
    filled = {"qty": quantity}

    def order_fn():
        try:
            return c.market_order(t212_ticker, quantity)
        except T.T212Error as e:
            whole = math.floor(quantity)
            if e.status != 400 or whole < 1 or whole == quantity:
                raise
            log.info("Fractional order rejected (%s); retrying with %d whole shares", e, whole)
            filled["qty"] = whole
            return c.market_order(t212_ticker, whole)

    order, verdict = R.place(c, t212_ticker, quantity, ref_price, etf, order=order_fn, batch=batch)
    quantity = filled["qty"]
    if batch is not None:
        batch.append({"ticker": t212_ticker, "value": verdict["value"]})
    trade = record_buy({"t212_ticker": t212_ticker, "etf": etf, "quantity": quantity, "ref_price": ref_price,
                        "stop_pct": stop_pct, "target_pct": target_pct, "order_id": (order or {}).get("id")})
    return {"order": order, "trade": trade}


def place_sell(t212_ticker: str) -> dict:
    """Paper market sell of the whole position in a hedge ETP."""
    c = T.client()
    pos = _position(c, t212_ticker)
    if pos is None:
        raise T.T212Error(f"No open Trading 212 position in {t212_ticker} (the buy may still be queued)", 404)
    from seasonality.broker import risk as R

    qty = pos.get("quantityAvailableForTrading") or pos.get("quantity")
    order, _ = R.place(c, t212_ticker, -float(qty), 0.0)
    mark_sold(t212_ticker)
    return {"order": order, "quantity": qty}


def sell_due() -> list[dict]:
    """Sell every hedge position bought before today. Returns one row per attempt."""
    out = []
    for t in [t for t in open_trades(T.client().positions()) if t["due"] and t["filled"]]:
        try:
            out.append({"ticker": t["t212_ticker"], **place_sell(t["t212_ticker"]), "error": None})
        except T.T212Error as e:
            out.append({"ticker": t["t212_ticker"], "error": str(e)})
    return out


def execute(r: HedgeResult) -> dict:
    """Run the daily routine on the paper account: sell positions bought on an earlier day, then buy tonight's
    picks. Picks already bought today (or still queued) are skipped, so running it twice can't double up."""
    c = T.client()
    sold = sell_due()
    held_today = {t["t212_ticker"] for t in open_trades(c.positions()) if not t["due"]}
    bought, skipped, batch = [], [], []
    if not r.market["risk_on"]:
        skipped.append({"ticker": None, "reason": "market filter is off: staying in cash"})
    for p in r.picks:
        e = p["t212"]
        if not e or e.get("unquoted") or not e.get("quantity"):
            skipped.append({"ticker": p["etf"], "reason": "no Trading 212 ETP to buy"})
        elif e["ticker"] in held_today:
            skipped.append({"ticker": e["ticker"], "reason": "already bought today"})
        else:
            try:
                out = place_buy(e["ticker"], e["quantity"], p["etf"], e["price"], e["stop_pct"], e["target_pct"], batch)
                bought.append({"ticker": e["ticker"], "etf": p["etf"], "quantity": out["trade"]["quantity"], "error": None})
            except T.T212Error as err:
                bought.append({"ticker": e["ticker"], "etf": p["etf"], "quantity": e["quantity"], "error": str(err)})
    return {"sold": sold, "bought": bought, "skipped": skipped}
