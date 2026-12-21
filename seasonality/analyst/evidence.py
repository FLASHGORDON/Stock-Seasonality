"""Which stocks the analyst looks at, and the evidence bundle it builds for each.

Two stages keep each cycle cheap:
  1. every candidate gets the pick checks (prices only, the same scoring as the Stock picks tab: about a second)
  2. only the best DEEP_N of those that a style calls Favorable get the slow lookups: company facts and the analysts'
     forecast from Yahoo, the latest quarter and 8-K filings from SEC EDGAR, headlines, and the top story's text
"""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

from seasonality.analyst.store import plain
from seasonality.market import news as N

log = logging.getLogger(__name__)

HOT_N = 30       # busiest stocks taken from today's most-active / gainers / losers lists
DEEP_N = 10      # candidates that get the slow lookups each cycle
NEWS_N = 5
STORY_WORDS = 160


def candidates(hot_rows: list[dict], base: list[str], mine: list[str]) -> dict[str, list[str]]:
    """ticker -> why it's being looked at: active or trending today, a large cap in the picks universe, your list."""
    from seasonality.sec.edgar import is_company_symbol

    out: dict[str, list[str]] = {}
    for r in hot_rows[:HOT_N]:
        out.setdefault(r["symbol"].upper(), []).append("hot today" if r.get("hot") else "busy today")
    for t in base:
        out.setdefault(t.upper(), []).append("large cap")
    for t in mine:
        out.setdefault(t.upper(), []).append("your list")
    return {t: why for t, why in out.items() if is_company_symbol(t)}  # balance sheets and filings need a company


def _n(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def signals_of(row: dict) -> dict:
    """The parts of a pick row (strategies.picks.score_ticker) the analyst uses."""
    keys = ("price", "ytd", "1m", "rsi14", "trend", "expected_20d", "prob_up_20d", "target_20d", "risk_20d",
            "best_entry", "best_entry_return", "best_months", "off_3m_high", "tradable", "held")
    out = {k: row.get(k) for k in keys}
    out["strength"] = {"tone": row["tone"], "score": row["score"], "checks": row["checks"]}
    out["dip"] = row["dip"]
    return out


def prelim(row: dict) -> float:
    """Stage-1 rank: favorable styles and the outlook, before anything slow is fetched."""
    tones = {"good": 2, "mixed": 1, "bad": 0}
    best = max(tones[row["tone"]], tones[row["dip"]["tone"]])
    return best + (_n(row.get("prob_up_20d")) or 50) / 100 + max(row["score"], row["dip"]["score"]) / 10


def shortlist(rows: list[dict], n: int = DEEP_N) -> list[dict]:
    keep = [r for r in rows if r["tone"] == "good" or r["dip"]["tone"] == "good"]
    return sorted(keep, key=prelim, reverse=True)[:n]


def _company(info: dict) -> dict:
    price, target = _n(info.get("price")), _n(info.get("target"))
    keys = ("name", "sector", "industry", "market_cap", "pe", "forward_pe", "rating", "analysts", "target",
            "target_low", "target_high", "beta", "dividend_yield", "short_float", "low_52w", "high_52w", "summary")
    out = {k: info.get(k) for k in keys}
    out["upside_pct"] = (target / price - 1) * 100 if price and target else None
    return out


def _balance(info: dict) -> dict:
    cash, debt, fcf, cap = (_n(info.get(k)) for k in ("total_cash", "total_debt", "free_cashflow", "market_cap"))
    return {"total_cash": cash, "total_debt": debt, "net_cash": cash - debt if cash is not None and debt is not None else None,
            "debt_to_equity": _n(info.get("debt_to_equity")), "current_ratio": _n(info.get("current_ratio")),
            "free_cashflow": fcf, "operating_cashflow": _n(info.get("operating_cashflow")),
            "fcf_yield_pct": fcf / cap * 100 if fcf is not None and cap else None}


def _sec(fund: dict) -> dict:
    if fund.get("status") != "ok":
        return {"status": fund.get("status"), "note": fund.get("note")}
    keys = ("status", "name", "period_end", "fiscal", "form", "revenue", "revenue_yoy", "net_income", "net_income_yoy",
            "eps", "eps_yoy", "operating_margin", "operating_margin_year_ago", "gross_margin", "net_margin",
            "red_flags", "source")
    out = {k: fund.get(k) for k in keys}
    out["filings"] = [{"filed": f["filed"], "form": f["form"], "items": f["notable"] + f["red_flags"], "url": f["url"]}
                      for f in (fund.get("filings") or [])[:5]]
    return out


def _earnings(info: dict, today: date) -> tuple[str | None, int | None]:
    ts = _n(info.get("earnings_ts"))
    if ts is None:
        return None, None
    d = datetime.fromtimestamp(ts).date()
    return d.isoformat(), (d - today).days


def gather(row: dict, why: list[str], hot: dict | None, today: date | None = None) -> dict:
    """The full evidence bundle for one shortlisted stock. Never raises for a missing source: that part is empty."""
    from seasonality.sec import edgar as SD

    today = today or date.today()
    t = row["ticker"]
    with ThreadPoolExecutor(3) as pool:
        info_f = pool.submit(N.company_info, t)
        fund_f = pool.submit(lambda: row.get("fundamentals") or SD.fundamentals(t))
        news_f = pool.submit(N.ticker_news, t)
        info, fund = info_f.result(), fund_f.result()
        try:
            news = news_f.result()[:NEWS_N]
        except Exception as e:  # headlines are a nice-to-have
            log.warning("News for %s failed: %s", t, e)
            news = []
    edate, edays = _earnings(info, today)
    return plain({
        "ticker": t, "name": info.get("name") or row.get("name") or t, "why": why,
        "currency": info.get("currency") or "USD",
        "signals": signals_of(row),
        "activity": ({k: hot.get(k) for k in ("change_pct", "rvol", "dollar_volume", "hot", "sources")} if hot else None),
        "company": _company(info),
        "balance": _balance(info),
        "growth": {k: _n(info.get(k)) for k in ("revenue_growth", "earnings_growth", "profit_margin", "roe")},
        "sec": _sec(fund),
        "earnings_date": edate, "earnings_days": edays,
        "news": [{"title": n["title"], "publisher": n["publisher"], "url": n["url"], "published": n["published"],
                  "summary": (n.get("summary") or "")[:300]} for n in news],
        "story": None,
        "as_of": datetime.now().isoformat(timespec="minutes"),
    })


def about(ev: dict, title: str) -> bool:
    """Does a headline name the company? Yahoo's per-ticker feed also carries stories that only mention it."""
    t = title.lower()
    word = (ev.get("name") or "").split(",")[0].split(" ")[0].lower()
    return ev["ticker"].lower() in t.replace("(", " ").replace(")", " ").split() or (len(word) >= 3 and word in t)


def add_story(ev: dict) -> None:
    """The opening of the newest headline about the company (else the newest), so the write-up can say what the news
    actually is. Only done for a case about to be written, since it's a page fetch."""
    from seasonality.market import articles as AR

    news = ev.get("news") or []
    ranked = [n for n in news if about(ev, n["title"])] + [n for n in news if not about(ev, n["title"])]
    for n in ranked[:3]:
        a = AR.article(n["url"])
        if a.get("status") == "ok":
            words = a["text"].split()
            ev["story"] = {"title": a.get("title") or n["title"], "url": a["url"],
                           "text": " ".join(words[:STORY_WORDS]) + ("…" if len(words) > STORY_WORDS else "")}
            return
