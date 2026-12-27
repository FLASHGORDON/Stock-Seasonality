"""What brokers and Wall Street analysts are saying about a stock, from Yahoo Finance's analyst data.

- actions: each firm's rating change and price-target change (upgrades, downgrades, initiations, target raises and cuts)
- consensus: buy / hold / sell counts now and over the last three months
- targets: the analysts' mean, median, high and low price targets against the price
- estimates: how this year's and next year's EPS estimates have moved, and how many analysts raised or cut them
- surprises: actual EPS against the estimate for the last four quarters
- takeaways: the above in plain English, including where the signals disagree (targets cut, ratings kept)

Everything here is free and delayed; it's the broker conversation as it shows up in the data, not the research notes.
"""
from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

from seasonality.market import currency as CCY
from seasonality.market.news import _cached, valid_symbol

log = logging.getLogger(__name__)

TTL = 30 * 60
RETRY = 60
FEED_DAYS = 14          # broker actions shown in the news feed
VIEW_DAYS = 90          # broker actions listed on a stock's broker view
MAX_ACTIONS = 30

BULL = {"buy", "strong buy", "outperform", "overweight", "accumulate", "positive", "sector outperform",
        "market outperform", "add", "long-term buy", "top pick", "conviction buy", "speculative buy"}
BEAR = {"sell", "strong sell", "underperform", "underweight", "reduce", "negative", "sector underperform",
        "market underperform"}
VERB = {"up": "upgrades", "down": "downgrades", "init": "starts coverage", "main": "keeps", "reit": "reiterates"}


def covered(symbol: str) -> bool:
    """Analysts cover companies, not currencies, futures or indexes."""
    return valid_symbol(symbol) and not any(c in symbol for c in "=^")


def stance(grade: str | None) -> str:
    g = (grade or "").strip().lower()
    return "bull" if g in BULL else "bear" if g in BEAR else "neutral" if g else ""


def _num(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def _money(x: float | None, ccy: str = "USD") -> str:
    return CCY.fmt(x, ccy, 0 if x is not None and x >= 100 else 2)


def describe(symbol: str, when: datetime, firm: str, action: str, to: str, frm: str, pt_action: str,
             pt: float | None, prior: float | None) -> dict:
    """One broker action as a feed item: a plain title, its tone and the target change."""
    change = (pt / prior - 1) * 100 if pt and prior else None
    target, ccy = "", CCY.of(symbol) if pt else "USD"
    if pt and prior and abs(pt - prior) > 0.005:
        target = f"{'raises' if pt > prior else 'cuts'} target to {_money(pt, ccy)} from {_money(prior, ccy)} ({change:+.0f}%)"
    elif pt:
        target = f"target {_money(pt, ccy)}"
    if action == "up":
        title = f"{firm} upgrades to {to}" + (f" from {frm}" if frm else "")
    elif action == "down":
        title = f"{firm} downgrades to {to}" + (f" from {frm}" if frm else "")
    elif action == "init":
        title = f"{firm} starts coverage at {to}"
    elif target.startswith(("raises", "cuts")):
        title = f"{firm} {target}" + (f", keeps {to}" if to else "")
        target = ""
    else:
        title = f"{firm} reiterates {to}" if to else f"{firm} keeps its rating"
    if target:
        title += f", {target}"
    if action == "up" or (action in ("main", "reit") and change and change > 0):
        tone = "good"
    elif action == "down" or (action in ("main", "reit") and change and change < 0):
        tone = "bad"
    elif action == "init":
        tone = {"bull": "good", "bear": "bad"}.get(stance(to), "neutral")
    else:
        tone = "neutral"
    kind = {"up": "upgrade", "down": "downgrade", "init": "initiation"}.get(action) or (
        "target_up" if change and change > 0 else "target_down" if change and change < 0 else "reiterate")
    return {"id": f"broker:{symbol}:{when.isoformat()}:{firm}", "type": "broker", "kind": kind, "tone": tone,
            "title": title, "summary": "", "publisher": firm, "url": None, "published": when.isoformat(),
            "symbols": [symbol], "firm": firm, "to_grade": to or None, "from_grade": frm or None,
            "target": pt, "prior_target": prior, "target_change_pct": change, "pt_action": pt_action or None}


def parse_actions(df: pd.DataFrame | None, symbol: str, days: int, now: datetime | None = None) -> list[dict]:
    if df is None or df.empty:
        return []
    now = now or datetime.now(timezone.utc)
    out = []
    for when, r in df.iterrows():
        ts = pd.Timestamp(when)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        if ts < now - timedelta(days=days):
            continue
        out.append(describe(symbol, ts.to_pydatetime(), str(r.get("Firm") or "A broker").strip(),
                            str(r.get("Action") or "").strip().lower(), str(r.get("ToGrade") or "").strip(),
                            str(r.get("FromGrade") or "").strip(), str(r.get("priceTargetAction") or "").strip(),
                            _num(r.get("currentPriceTarget")), _num(r.get("priorPriceTarget"))))
    out.sort(key=lambda a: a["published"], reverse=True)
    return out


_last: dict[str, tuple[float, pd.DataFrame | None]] = {}      # symbol -> (good until, its actions)


def _raw_actions(symbol: str) -> pd.DataFrame | None:
    """Yahoo's table of broker actions. A failed lookup often comes back empty rather than as an error, so an empty answer
    never replaces a real one, and is tried again after RETRY."""
    until, known = _last.get(symbol, (0.0, None))
    if time.time() < until:
        return known
    try:
        got = yf.Ticker(symbol).upgrades_downgrades
    except Exception as e:
        log.warning("Broker actions for %s failed: %s", symbol, e)
        got = None
    ok = got is not None and not got.empty
    _last[symbol] = (time.time() + (TTL if ok else RETRY), got if ok else known)
    return _last[symbol][1]


def feed_items(symbol: str, days: int = FEED_DAYS) -> list[dict]:
    """Recent broker actions as news-feed items (none for currencies, futures or indexes)."""
    return parse_actions(_raw_actions(symbol), symbol, days) if covered(symbol) else []


# ---------------------------------------------------------------- the broker view of one stock
def _consensus(rec: pd.DataFrame | None) -> list[dict]:
    if rec is None or rec.empty:
        return []
    out = []
    for _, r in rec.iterrows():
        c = {k: int(r.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
        total = sum(c.values())
        if total:
            out.append({"period": str(r.get("period")), **c, "total": total,
                        "buy_pct": (c["strongBuy"] + c["buy"]) / total * 100,
                        "sell_pct": (c["sell"] + c["strongSell"]) / total * 100})
    return out


def _estimates(trend: pd.DataFrame | None, rev: pd.DataFrame | None) -> list[dict]:
    if trend is None or trend.empty:
        return []
    names = {"0q": "this quarter", "+1q": "next quarter", "0y": "this year", "+1y": "next year"}
    out = []
    for period, r in trend.iterrows():
        cur = _num(r.get("current"))
        if cur is None or period not in names:
            continue
        d30, d90 = _num(r.get("30daysAgo")), _num(r.get("90daysAgo"))
        rv = rev.loc[period] if rev is not None and period in rev.index else {}
        out.append({"period": period, "label": names[period], "eps": cur,
                    "change_30d_pct": (cur / d30 - 1) * 100 if d30 else None,
                    "change_90d_pct": (cur / d90 - 1) * 100 if d90 else None,
                    "up_30d": int(rv.get("upLast30days") or 0) if len(rv) else None,
                    "down_30d": int(rv.get("downLast30days") or 0) if len(rv) else None})
    return out


def _surprises(hist: pd.DataFrame | None) -> list[dict]:
    if hist is None or hist.empty:
        return []
    out = []
    for q, r in hist.iterrows():
        act, est = r.get("epsActual"), r.get("epsEstimate")
        if pd.isna(act) or pd.isna(est):
            continue
        sp = r.get("surprisePercent")
        out.append({"quarter": str(pd.Timestamp(q).date()) if not isinstance(q, str) else q, "actual": float(act),
                    "estimate": float(est), "surprise_pct": float(sp) * 100 if not pd.isna(sp) else None})
    return out[-4:]


def takeaways(actions: list[dict], consensus: list[dict], targets: dict, estimates: list[dict],
              surprises: list[dict], now: datetime | None = None, ccy: str = "USD") -> tuple[list[dict], str]:
    """Plain-English lines ({text, tone}) and a one-word mood: warming, cooling, mixed or quiet."""
    now = now or datetime.now(timezone.utc)
    lines: list[dict] = []
    score = 0.0

    def say(text: str, tone: str = "neutral"):
        lines.append({"text": text, "tone": tone})

    recent = [a for a in actions if datetime.fromisoformat(a["published"]) >= now - timedelta(days=30)]
    raised = [a for a in recent if a["kind"] == "target_up" or (a["target_change_pct"] or 0) > 0]
    cut = [a for a in recent if a["kind"] == "target_down" or (a["target_change_pct"] or 0) < 0]
    changes = sorted(a["target_change_pct"] for a in raised + cut)
    if changes:
        med = changes[len(changes) // 2]
        tone = "good" if len(raised) > len(cut) else "bad" if len(cut) > len(raised) else "neutral"
        say(f"Price targets, last 30 days: {len(raised)} raised, {len(cut)} cut (typical change {med:+.0f}%).", tone)
        score += (len(raised) - len(cut)) / max(len(changes), 1) * 2

    q = [a for a in actions if datetime.fromisoformat(a["published"]) >= now - timedelta(days=90)]
    ups, downs, inits = ([a for a in q if a["kind"] == k] for k in ("upgrade", "downgrade", "initiation"))
    if ups:
        say(f"Upgraded by {', '.join(a['firm'] for a in ups[:4])} in the last 90 days.", "good")
    if downs:
        say(f"Downgraded by {', '.join(a['firm'] for a in downs[:4])} in the last 90 days.", "bad")
    if inits:
        names = ", ".join(f"{a['firm']} ({a['to_grade']})" for a in inits[:4])
        say(f"New coverage: {names}.")
    score += len(ups) - len(downs)
    if len(cut) >= 3 and not downs and len(cut) > len(raised):
        say("Targets are being cut but nobody is downgrading: firms are marking the price down after a fall while keeping "
            "their view of the business.", "neutral")
    if len(raised) >= 3 and not ups and len(raised) > len(cut):
        say("Targets are rising without upgrades: firms are catching up with the price rather than changing their view.")

    if len(consensus) >= 2:
        now_c, old = consensus[0], consensus[-1]
        drift = now_c["buy_pct"] - old["buy_pct"]
        months = {"-1m": "a month", "-2m": "two months", "-3m": "three months"}.get(old["period"], "earlier")
        text = (f"Buy ratings: {now_c['strongBuy'] + now_c['buy']} of {now_c['total']} analysts ({now_c['buy_pct']:.0f}%)"
                + (f", {'up' if drift > 0 else 'down'} from {old['buy_pct']:.0f}% {months} ago" if abs(drift) >= 3 else
                   f", about the same as {months} ago")
                + (f"; {now_c['sell'] + now_c['strongSell']} say sell." if now_c["sell_pct"] else "."))
        say(text, "good" if drift >= 3 else "bad" if drift <= -3 else "neutral")
        score += max(-2, min(2, drift / 5))

    price, mean = targets.get("current"), targets.get("mean")
    if price and mean:
        up = (mean / price - 1) * 100
        rng = f" (range {_money(targets.get('low'), ccy)}–{_money(targets.get('high'), ccy)})" if targets.get("low") else ""
        say(f"Mean target {_money(mean, ccy)} is {abs(up):.0f}% {'above' if up >= 0 else 'below'} the price{rng}."
            + (" The stock trades above most targets." if price > (targets.get("median") or mean) else ""),
            "good" if up >= 10 else "bad" if up < 0 else "neutral")

    for e in estimates:
        if e["period"] not in ("0y", "+1y") or e["change_30d_pct"] is None:
            continue
        ch = e["change_30d_pct"]
        rev = f" ({e['up_30d']} raised, {e['down_30d']} cut)" if e.get("up_30d") is not None else ""
        if abs(ch) >= 0.5 or (e.get("up_30d") or 0) + (e.get("down_30d") or 0):
            say(f"EPS estimate for {e['label']}: {'$' if ccy == 'USD' else ''}{e['eps']:.2f}, {'up' if ch >= 0 else 'down'} {abs(ch):.1f}% in 30 days{rev}.",
                "good" if ch >= 1 else "bad" if ch <= -1 else "neutral")
            score += max(-1.5, min(1.5, ch / 2)) if e["period"] == "0y" else 0

    if surprises:
        beats = [s for s in surprises if s["actual"] > s["estimate"]]
        sps = [s["surprise_pct"] for s in surprises if s["surprise_pct"] is not None]
        avg = sum(sps) / len(sps) if sps else None
        say(f"Beat the EPS estimate in {len(beats)} of the last {len(surprises)} quarters"
            + (f", by {avg:+.1f}% on average." if avg is not None else "."),
            "good" if len(beats) == len(surprises) else "bad" if len(beats) <= len(surprises) / 2 else "neutral")

    mood = "quiet" if not lines else "warming" if score >= 1.5 else "cooling" if score <= -1.5 else "mixed"
    return lines, mood


def view(symbol: str) -> dict:
    """Everything above for one stock. status: ok | not_covered | empty. Never raises."""
    symbol = symbol.strip().upper()
    if not covered(symbol):
        return {"status": "not_covered", "symbol": symbol,
                "note": "Brokers rate companies; there's no analyst coverage for currencies, futures or indexes."}

    def compute():
        t = yf.Ticker(symbol)

        def get(attr):
            try:
                return getattr(t, attr)
            except Exception as e:
                log.warning("Broker %s for %s failed: %s", attr, symbol, e)
                return None
        with ThreadPoolExecutor(6) as pool:
            fut = {a: pool.submit(get, a) for a in ("recommendations", "analyst_price_targets", "eps_trend",
                                                     "eps_revisions", "earnings_history")}
            raw = _raw_actions(symbol)
            got = {a: f.result() for a, f in fut.items()}
        actions = parse_actions(raw, symbol, VIEW_DAYS)
        consensus = _consensus(got["recommendations"])
        targets = {k: _num(v) for k, v in (got["analyst_price_targets"] or {}).items()}
        if targets.get("current") and targets.get("mean"):
            targets["upside_pct"] = (targets["mean"] / targets["current"] - 1) * 100
        estimates = _estimates(got["eps_trend"], got["eps_revisions"])
        surprises = _surprises(got["earnings_history"])
        lines, mood = takeaways(actions, consensus, targets, estimates, surprises, ccy=CCY.of(symbol))
        status = "ok" if lines or actions else "empty"
        return {"status": status, "symbol": symbol, "currency": CCY.of(symbol), "mood": mood, "takeaways": lines,
                "actions": actions[:MAX_ACTIONS], "consensus": consensus, "targets": targets,
                "estimates": estimates, "surprises": surprises,
                "note": None if status == "ok" else "No analyst coverage found on Yahoo Finance.",
                "source": "Yahoo Finance analyst data (delayed)"}
    return _cached(("brokers-view", symbol), TTL, compute)
