"""Order limits: every Trading 212 order the app places is checked here first, on the server.

The rules are adapted from the trader-skill pack's trader-risk (MIT): blocked tickers, order size, the position cap
after the fill, the cash buffer, no short sales, one buy per stock per day and a daily order limit. A BLOCK stops the
order with the reasons; nothing is resized or retried. Limits are in the account's own currency and editable on
the Settings page (saved to limits.json next to the API keys). Pending orders count as if filled, so a burst of
clicks, or orders queued while the market is closed, can't slip past the caps.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from seasonality.broker import trading212 as T
from seasonality.config.paths import CACHE_DIR, HOME

log = logging.getLogger(__name__)
LIMITS_FILE = HOME / "limits.json"
ORDER_LOG = CACHE_DIR / "order_log.json"
NY = ZoneInfo("America/New_York")

DEFAULTS = {
    "max_order": 2500.0,          # biggest single buy, account currency; 0 = no limit
    "max_position_pct": 25.0,     # no stock above this % of the account after the buy; 0 = no limit
    "cash_buffer_pct": 10.0,      # keep this % of the account in cash after every buy
    "max_orders_per_day": 20,     # buys placed through the app per New York trading day; 0 = no limit. Sells
                                  # (getting out) are never limited.
    "one_buy_per_day": True,      # block a second buy of the same instrument on the same day
    "blocked": [],                # Yahoo symbols or Trading 212 tickers you never want to buy
}
LABELS = {
    "max_order": "Largest single buy (account currency, 0 = no limit)",
    "max_position_pct": "Largest position, % of the account after the buy (0 = no limit)",
    "cash_buffer_pct": "Cash to keep, % of the account",
    "max_orders_per_day": "Buys per day (0 = no limit; sells are never limited)",
    "one_buy_per_day": "Only one buy of the same stock per day",
    "blocked": "Never buy these (tickers, comma-separated)",
}
_lock = threading.Lock()  # checks and the order log are read-modify-write; one order at a time
_fx_cache: dict[tuple, tuple[float, float]] = {}


class RiskBlock(T.T212Error):
    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("Blocked by your order limits: " + "; ".join(reasons)
                         + ". Change the limits in ⚙ Settings if you mean it.", 422)


# ---------------------------------------------------------------- limits file
def limits() -> dict:
    try:
        saved = json.loads(LIMITS_FILE.read_text())
    except (FileNotFoundError, ValueError):
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


def save_limits(updates: dict) -> dict:
    cur = limits()
    for k, v in updates.items():
        if k not in DEFAULTS:
            continue
        if k == "one_buy_per_day":
            cur[k] = bool(v)
        elif k == "blocked":
            items = v.split(",") if isinstance(v, str) else v
            if not isinstance(items, list):
                raise ValueError("blocked must be a list of tickers")
            cur[k] = sorted({str(x).strip().upper() for x in items if str(x).strip()})[:200]
        else:
            try:
                num = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{LABELS[k]}: enter a number") from None
            if not math.isfinite(num) or num < 0:
                raise ValueError(f"{LABELS[k]}: must be 0 or more")
            if k in ("max_position_pct", "cash_buffer_pct") and num > 100:
                raise ValueError(f"{LABELS[k]}: must be 100 or less")
            cur[k] = int(num) if k == "max_orders_per_day" else num
    LIMITS_FILE.parent.mkdir(parents=True, exist_ok=True)
    LIMITS_FILE.write_text(json.dumps(cur, indent=2))
    return cur


# ---------------------------------------------------------------- today's orders
def trading_day(now: datetime | None = None) -> str:
    return (now or datetime.now(NY)).astimezone(NY).date().isoformat()


def _log() -> list[dict]:
    try:
        data = json.loads(ORDER_LOG.read_text())
    except (FileNotFoundError, ValueError):
        return []
    return [x for x in data if isinstance(x, dict)]


def today_orders(day: str | None = None) -> list[dict]:
    day = day or trading_day()
    return [x for x in _log() if x.get("day") == day]


def record(t212_ticker: str, side: str, quantity: float, value: float | None) -> None:
    keep = [x for x in _log() if x.get("day", "") >= trading_day()[:8]][-500:]  # this month, at most 500
    keep.append({"day": trading_day(), "time": datetime.now(NY).isoformat(timespec="seconds"),
                 "ticker": t212_ticker, "side": side, "quantity": quantity, "value": value})
    ORDER_LOG.parent.mkdir(parents=True, exist_ok=True)
    ORDER_LOG.write_text(json.dumps(keep))


# ---------------------------------------------------------------- money in the account's currency
def fx(from_ccy: str | None, to_ccy: str | None) -> float:
    """Rate to convert from_ccy into to_ccy (GBX is pence). Cached for an hour."""
    if not from_ccy or not to_ccy:
        return 1.0
    scale = 1.0
    if from_ccy == "GBX":
        from_ccy, scale = "GBP", 0.01
    if to_ccy == "GBX":
        to_ccy, scale = "GBP", scale * 100
    if from_ccy == to_ccy:
        return scale
    key = (from_ccy, to_ccy)
    hit = _fx_cache.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1] * scale
    import yfinance as yf
    try:
        hist = yf.Ticker(f"{from_ccy}{to_ccy}=X").history(period="5d")["Close"].dropna()
        rate = float(hist.iloc[-1])
    except Exception as e:  # noqa: BLE001 - yfinance raises many kinds
        raise T.T212Error(f"Couldn't get the {from_ccy}→{to_ccy} rate to check your limits ({e}). Try again.", 503) from e
    _fx_cache[key] = (time.time(), rate)
    return rate * scale


def last_price(symbol: str) -> float:
    """Latest price from Yahoo, in the stock's own currency: the server values an order itself."""
    import yfinance as yf
    try:
        hist = yf.Ticker(symbol).history(period="5d", interval="1d", prepost=False)["Close"].dropna()
        return float(hist.iloc[-1])
    except Exception as e:  # noqa: BLE001
        raise T.T212Error(f"Couldn't get a price for {symbol} to check your limits ({e}). Try again.", 503) from e


def _instrument(c: T.Trading212, t212_ticker: str) -> dict:
    return next((i for i in c.instruments() if i.get("ticker") == t212_ticker), {})


def _position_value(pos: dict, acct_ccy: str, c: T.Trading212) -> float:
    w = pos.get("walletImpact") or {}
    if isinstance(w.get("currentValue"), (int, float)):
        return float(w["currentValue"]) * fx(w.get("currency") or acct_ccy, acct_ccy)
    ins = pos.get("instrument") or {}
    ccy = ins.get("currency") or _instrument(c, ins.get("ticker", "")).get("currencyCode")
    return float(pos.get("quantity") or 0) * float(pos.get("currentPrice") or 0) * fx(ccy, acct_ccy)


def _pos_ticker(pos: dict) -> str:
    return (pos.get("instrument") or {}).get("ticker") or pos.get("ticker") or ""


def _order_ticker(o: dict) -> str:
    return (o.get("instrument") or {}).get("ticker") or o.get("ticker") or ""


# ---------------------------------------------------------------- the check
def check(c: T.Trading212, t212_ticker: str, quantity: float, price: float, symbol: str | None = None,
          batch: list[dict] | None = None) -> dict:
    """PASS (returns the numbers) or raise RiskBlock. `price` is per share in the instrument's own currency.

    `batch` lists buys already passed in this same request (as {"ticker", "value"}) so a multi-order action is
    checked as if each earlier order had filled.
    """
    lim = limits()
    side = "buy" if quantity > 0 else "sell"
    reasons = []
    today = today_orders()
    batch = batch or []
    buys_today = sum(1 for x in today if x.get("side") == "buy") + len(batch)
    if side == "buy" and lim["max_orders_per_day"] and buys_today >= lim["max_orders_per_day"]:
        reasons.append(f"{buys_today} buys already today (limit {lim['max_orders_per_day']})")

    positions = c.positions()
    held = next((p for p in positions if _pos_ticker(p) == t212_ticker), None)
    if side == "sell":
        have = float((held or {}).get("quantityAvailableForTrading") or (held or {}).get("quantity") or 0)
        if abs(quantity) > have + 1e-9:
            reasons.append(f"selling {abs(quantity):g} but you hold {have:g}: short selling is off")
        if reasons:
            raise RiskBlock(reasons)
        return {"side": side, "value": None}

    blocked = set(lim["blocked"])
    if t212_ticker.upper() in blocked or (symbol or "").upper() in blocked:
        reasons.append(f"{symbol or t212_ticker} is on your never-buy list")
    if lim["one_buy_per_day"] and (any(x["ticker"] == t212_ticker and x["side"] == "buy" for x in today)
                                   or any(x["ticker"] == t212_ticker for x in batch)):
        reasons.append(f"already bought {symbol or t212_ticker} today")

    try:
        s = c.summary()
    except T.T212Error as e:
        raise T.T212Error(f"Can't check your limits without the account summary ({e}). "
                          "Give the API key the “account data” permission.", 503) from e
    acct_ccy = s.get("currency") or "USD"
    ins = _instrument(c, t212_ticker)
    value = quantity * price * fx(ins.get("currencyCode") or "USD", acct_ccy)
    if not (value > 0 and math.isfinite(value)):
        raise T.T212Error("Couldn't work out the order's value to check your limits", 400)

    pending = [o for o in c.orders() if (o.get("quantity") or 0) > 0 and o.get("status") not in ("FILLED", "CANCELLED", "REJECTED")]

    def pending_value(o: dict) -> float:
        p = o.get("limitPrice") or o.get("stopPrice")
        if not p:  # market order: value it at the latest position price or this order's price
            p = next((float(x.get("currentPrice") or 0) for x in positions if _pos_ticker(x) == _order_ticker(o)), 0) or \
                (price if _order_ticker(o) == t212_ticker else 0)
        oi = _instrument(c, _order_ticker(o))
        return float(o.get("quantity") or 0) * float(p) * fx(oi.get("currencyCode") or "USD", acct_ccy)

    pend_total = sum(pending_value(o) for o in pending) + sum(x["value"] for x in batch)
    pend_same = sum(pending_value(o) for o in pending if _order_ticker(o) == t212_ticker) + \
        sum(x["value"] for x in batch if x["ticker"] == t212_ticker)
    total = float(s.get("totalValue") or 0)
    cash = float((s.get("cash") or {}).get("availableToTrade") or 0) - pend_total
    pos_value = (_position_value(held, acct_ccy, c) if held else 0.0) + pend_same + value

    money = lambda v: f"{v:,.0f} {acct_ccy}"  # noqa: E731
    if lim["max_order"] and value > lim["max_order"] + 0.5:
        reasons.append(f"order is {money(value)}, over your {money(lim['max_order'])} limit")
    if value > cash + 0.5:
        reasons.append(f"order is {money(value)} but only {money(max(cash, 0))} cash is free (no margin)")
    elif total and lim["cash_buffer_pct"] and cash - value < total * lim["cash_buffer_pct"] / 100 - 0.5:
        reasons.append(f"would leave {money(cash - value)} cash, under your {lim['cash_buffer_pct']:g}% buffer "
                       f"({money(total * lim['cash_buffer_pct'] / 100)})")
    if total and lim["max_position_pct"] and pos_value > total * lim["max_position_pct"] / 100 + 0.5:
        reasons.append(f"{symbol or t212_ticker} would be {pos_value / total * 100:.1f}% of the account, "
                       f"over your {lim['max_position_pct']:g}% cap")
    if reasons:
        raise RiskBlock(reasons)
    return {"side": side, "value": round(value, 2), "currency": acct_ccy, "cash_after": round(cash - value, 2),
            "position_pct_after": round(pos_value / total * 100, 1) if total else None}


def place(c: T.Trading212, t212_ticker: str, quantity: float, price: float, symbol: str | None = None,
          order=None, batch: list[dict] | None = None) -> tuple[dict, dict]:
    """Check, then place (market order unless `order` is given), then log. Returns (order response, check)."""
    with _lock:
        verdict = check(c, t212_ticker, quantity, price, symbol, batch)
        out = order() if order else c.market_order(t212_ticker, quantity)
        record(t212_ticker, verdict["side"], quantity, verdict.get("value"))
    return out, verdict


def status() -> dict:
    lim = limits()
    buys = sum(1 for x in today_orders() if x.get("side") == "buy")
    return {"limits": lim, "labels": LABELS, "today": buys,
            "remaining": (max(lim["max_orders_per_day"] - buys, 0) if lim["max_orders_per_day"] else None),
            "file": str(LIMITS_FILE)}
