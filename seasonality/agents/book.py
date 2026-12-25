"""An agent's wallet. Every change to its cash or shares happens here, by rules Claude can't override."""
from __future__ import annotations

import math
from datetime import date

MAX_POSITION = 0.20    # of the agent's value, in one stock, after a buy
CASH_RESERVE = 0.05    # of the agent's value, kept in cash after a buy
MAX_BUYS = 10          # per decision
MIN_ORDER = 50.0       # dollars; smaller buys are refused, and a smaller leftover holding is sold with the rest
SLIPPAGE = 0.0005      # each fill is this much worse than the quote, for the spread
MAX_DRIFT = 0.20       # a quote this far from the price the decision was based on is treated as bad data


def new_agent(id_: str, cash: float, today: date) -> dict:
    return {"id": id_, "active": True, "started": today.isoformat(), "start_cash": cash, "cash": cash, "positions": {},
            "history": [], "trades": [], "decisions": [], "last_decision": None, "attempts": None, "bench_base": None}


def position_value(p: dict) -> float:
    return p["shares"] * p["last"]


def value(agent: dict) -> float:
    return agent["cash"] + sum(position_value(p) for p in agent["positions"].values())


def _num(x) -> float:
    """A finite number, else 0 (which every order check refuses)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return 0.0
    return float(x)


def update_prices(agent: dict, quotes: dict[str, dict]) -> None:
    """Bring holdings up to date: splits, then dividends (paid in cash), then the latest price.

    Yahoo's prices and dividends are already adjusted for later splits, so splits go first. Only events after the day
    a position was last brought up to date count, which also leaves out any on or before the day it was bought."""
    for t, p in agent["positions"].items():
        q = quotes.get(t)
        if not q or q["date"] < p["last_date"]:
            continue
        for day, ratio in q["splits"]:
            if day > p["actions_through"] and ratio > 0:
                p["shares"] *= ratio
                p["cost"] /= ratio
        for day, amount in q["dividends"]:
            if day > p["actions_through"] and amount > 0:
                cash = p["shares"] * amount
                agent["cash"] += cash
                agent["trades"].append({"date": day, "ticker": t, "action": "dividend", "shares": p["shares"],
                                        "price": amount, "usd": cash, "reason": "dividend"})
        p["actions_through"] = max(p["actions_through"], q["date"])
        p["last"], p["last_date"] = q["price"], q["date"]


def apply_orders(agent: dict, orders: list[dict], quotes: dict[str, dict], allowed: dict[str, float], today: str,
                 names: dict[str, str] | None = None, limits: bool = True) -> list[dict]:
    """Carry out the orders the rules allow, sells first. Returns one result per order, with what was done and why.

    orders: {"action": "buy", "ticker", "usd", "reason"} or {"action": "sell", "ticker", "percent" of the holding, ...}.
    allowed: ticker -> the price the decision was based on; nothing else can be bought. limits=False is the benchmark's:
    everything in one fund, no cash kept back."""
    out, sold, buys = [], set(), 0

    def result(o: dict, status: str, note: str = "", **done) -> None:
        out.append({"action": o.get("action"), "ticker": o.get("ticker"), "reason": str(o.get("reason") or "")[:500],
                    "status": status, "note": note, **done})

    def fresh(t: str) -> dict | None:
        q = quotes.get(t)
        return q if q and q["date"] == today and q["price"] > 0 else None

    clean = [{**o, "ticker": str(o.get("ticker") or "").strip().upper()} for o in orders if isinstance(o, dict)]
    for o in [o for o in clean if o.get("action") == "sell"]:
        t, p, q = o["ticker"], agent["positions"].get(o["ticker"]), fresh(o["ticker"])
        pct = min(100.0, _num(o.get("percent")))
        if p is None:
            result(o, "refused", "not held")
        elif pct <= 0:
            result(o, "refused", "no amount to sell")
        elif q is None:
            result(o, "refused", "no price from today")
        else:
            price = q["price"] * (1 - SLIPPAGE)
            shares = p["shares"] * pct / 100
            if pct >= 99.9 or (p["shares"] - shares) * price < MIN_ORDER:
                shares = p["shares"]
            usd, gain = shares * price, shares * (price - p["cost"])
            agent["cash"] += usd
            if shares == p["shares"]:
                del agent["positions"][t]
            else:
                p["shares"] -= shares
            sold.add(t)
            done = {"shares": shares, "price": price, "usd": usd, "gain": gain}
            agent["trades"].append({"date": today, "ticker": t, "action": "sell", "reason": str(o.get("reason") or "")[:500], **done})
            result(o, "filled", **done)

    for o in [o for o in clean if o.get("action") == "buy"]:
        t, q, want = o["ticker"], fresh(o["ticker"]), _num(o.get("usd"))
        total, held = value(agent), agent["positions"].get(t)
        cash_room = agent["cash"] - (total * CASH_RESERVE if limits else 0)
        room = total * MAX_POSITION - (position_value(held) if held else 0) if limits else math.inf
        usd = min(want, cash_room, room)
        ref = allowed.get(t)
        if t not in allowed:
            result(o, "refused", "not one of the stocks this agent can buy today")
        elif want <= 0:
            result(o, "refused", "no amount to buy")
        elif t in sold:
            result(o, "refused", "sold in the same decision")
        elif limits and buys >= MAX_BUYS:
            result(o, "refused", f"already {MAX_BUYS} buys today")
        elif q is None:
            result(o, "refused", "no price from today")
        elif ref and abs(q["price"] / ref - 1) > MAX_DRIFT:
            result(o, "refused", f"the quote ({q['price']:.2f}) is too far from the price it was decided on ({ref:.2f})")
        elif usd < MIN_ORDER:
            why = ("the order" if want < MIN_ORDER else "the cash left above the reserve" if cash_room <= room
                   else f"the room under the {MAX_POSITION:.0%} position limit")
            result(o, "refused", f"{why} is under ${MIN_ORDER:.0f}")
        else:
            price = q["price"] * (1 + SLIPPAGE)
            shares = usd / price
            agent["cash"] -= usd
            if limits is False and abs(agent["cash"]) < 1e-6:
                agent["cash"] = 0.0
            if held:
                held["cost"] = (held["cost"] * held["shares"] + usd) / (held["shares"] + shares)
                held["shares"] += shares
                held["last"], held["last_date"] = q["price"], q["date"]
            else:
                agent["positions"][t] = {"name": (names or {}).get(t) or t, "shares": shares, "cost": price, "opened": today,
                                         "actions_through": today, "last": q["price"], "last_date": q["date"]}
            buys += 1
            done = {"shares": shares, "price": price, "usd": usd}
            agent["trades"].append({"date": today, "ticker": t, "action": "buy", "reason": str(o.get("reason") or "")[:500], **done})
            cut = "" if usd >= want - 0.01 else (f"cut from ${want:,.0f} to " + ("keep the cash reserve" if cash_room <= room
                                                 else f"stay under {MAX_POSITION:.0%} in one stock"))
            result(o, "filled", cut, **done)

    for o in [o for o in clean if o.get("action") not in ("buy", "sell")]:
        result(o, "refused", "not a buy or a sell")
    return out


def record_value(agent: dict, day: str) -> None:
    """The agent's value for a session, replacing an earlier one from the same day."""
    if day < agent["started"]:
        return
    h = agent["history"]
    if h and h[-1]["date"] > day:
        return
    if h and h[-1]["date"] == day:
        h.pop()
    h.append({"date": day, "value": value(agent)})
