"""Browser dashboard: a Flask JSON API over the analysis pipeline plus a static frontend."""
from __future__ import annotations

import json
import math
import mimetypes
import queue
import re
import socket
import sys
import threading
import time
from datetime import date, datetime
from functools import wraps
from hashlib import sha1
from pathlib import Path

import numpy as np
import pandas as pd
from flask import Flask, Response, abort, jsonify, request, send_file, stream_with_context
from werkzeug.exceptions import HTTPException

from seasonality.analysis import seasonal as A
from seasonality.analyst.store import plain
from seasonality.market import activity as AC
from seasonality.market import currency as CCY
from seasonality.web import ask as Q
from seasonality.strategies import hedge as H
from seasonality.market import news as N
from seasonality.web import simple as S
from seasonality.web import today as TD
from seasonality.broker import trading212 as T
from seasonality.market import universe as U
from seasonality.strategies import picks as P
from seasonality.broker import risk as R
from seasonality.strategies.picks import check_ticker, stock_picks
from seasonality.analysis.pipeline import StockResult, analyze_stock, scan_group
from seasonality.analysis.strategy import STRATEGIES, plan
from seasonality.config.paths import CACHE_DIR

CACHE_TTL = 15 * 60  # seconds; switching strategy or tabs reuses data, "Refresh" forces a new download

# Browsers refuse a JavaScript module sent as text/plain, which is what some Windows registries say .js is.
mimetypes.add_type("text/javascript", ".js")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.sort_keys = False  # keep table rows in the order the analysis produced them
# Browsers re-check the page and scripts on every load (a cheap 304 when unchanged), so a server update shows up
# straight away instead of leaving a cached app.js that no longer matches the page.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
_cache: dict[tuple, tuple[float, object]] = {}
_locks_guard = threading.Lock()
_key_locks: dict[tuple, threading.Lock] = {}  # one per cache key: a quick single-stock check never queues behind a ranking
_pdf_lock = threading.Lock()  # matplotlib's pyplot is not thread-safe


def clean(x):
    """Make pandas/numpy values JSON-safe (NaN -> null, timestamps -> ISO dates)."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, pd.Index, np.ndarray)):
        return [clean(v) for v in x]
    if isinstance(x, (pd.Timestamp, datetime, date)):
        return x.strftime("%Y-%m-%d")
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not math.isfinite(x) else round(float(x), 4)
    if x is None or isinstance(x, (str, int)):
        return x
    if pd.isna(x):
        return None
    return str(x)


def _records(df: pd.DataFrame, index_name: str) -> list[dict]:
    return clean(df.reset_index(names=index_name).to_dict(orient="records")) if not df.empty else []


def _cached(key: tuple, refresh: bool, compute, ttl: float = CACHE_TTL):
    hit = _cache.get(key)
    if hit and not refresh and time.time() - hit[0] < ttl:
        return hit[1], hit[0]
    with _locks_guard:
        lock = _key_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _cache.get(key)
        if hit and not refresh and time.time() - hit[0] < ttl:
            return hit[1], hit[0]
        value = compute()
        _cache[key] = (time.time(), value)
        return value, _cache[key][0]


# ---------------------------------------------------------------- instant answers for the dashboard (?fast=1)
_SAVED = CACHE_DIR / "pages"      # last answer to each request, so a fresh start has something to show at once
_SAVED_MAX = 300


def _code_version() -> str:
    """Changes whenever the app's code does. An answer saved by other code may lack what this one's pages need, and an older
    copy of the dashboard left running would keep saving those."""
    files = sorted(Path(__file__).resolve().parents[1].rglob("*.py")) or [Path(sys.executable)]      # packaged: no .py files
    return sha1(repr([(f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files]).encode()).hexdigest()


_VERSION = _code_version()
_refreshing: set[str] = set()


def _save_answer(name: str, answer) -> Response:
    r = app.make_response(answer)
    if r.status_code == 200:
        try:
            _SAVED.mkdir(parents=True, exist_ok=True)
            tmp = _SAVED / f"{name}.{threading.get_ident()}.tmp"
            tmp.write_bytes(r.get_data())
            tmp.replace(_SAVED / f"{name}.json")
            old = sorted(_SAVED.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-_SAVED_MAX]
            for f in old:
                f.unlink(missing_ok=True)
        except OSError as e:
            app.logger.warning("Couldn't save an answer: %s", e)
    return r


def _fast(ttl: float, also=lambda: None):
    """With ?fast=1, answer from the last saved result straight away. Past `ttl` seconds it's sent with X-Stale: 1 while
    a new one is worked out in the background, and the page asks again. Without ?fast=1 nothing changes, except that
    ?refresh=1 also replaces the saved answer. `also` is anything else the answer depends on, such as your list."""
    def wrap(view):
        @wraps(view)
        def run(*args, **kw):
            asked = sorted((k, v) for k, v in request.args.items() if k not in ("fast", "refresh"))
            name = sha1(repr((_VERSION, request.path, asked, also())).encode()).hexdigest()
            if request.args.get("refresh") == "1":
                return _save_answer(name, view(*args, **kw))
            if request.args.get("fast") != "1":
                return view(*args, **kw)
            try:
                saved = _SAVED / f"{name}.json"
                body, stale = saved.read_bytes(), time.time() - saved.stat().st_mtime > ttl
            except OSError:
                return _save_answer(name, view(*args, **kw))
            if stale and request.environ.get("seasonality.wait"):      # warming up: do it now, one at a time
                return _save_answer(name, view(*args, **kw))
            if stale:
                url = request.url

                def refresh():
                    try:
                        with app.test_request_context(url):
                            _save_answer(name, view(*args, **kw))
                    except Exception as e:  # keep the saved answer; the next request tries again
                        app.logger.warning("Refreshing %s failed: %s", url, e)
                    finally:
                        _refreshing.discard(name)
                with _locks_guard:
                    start = name not in _refreshing
                    _refreshing.add(name)
                if start:
                    threading.Thread(target=refresh, name="refresh", daemon=True).start()
            return Response(body, mimetype="application/json", headers={"X-Stale": "1" if stale else "0"})
        return run
    return wrap


def _warm_up() -> None:
    """Prepare what the Today, Hot, Picks and Scan pages ask for, at start and then hourly, so opening it never waits for Yahoo. The list
    comes first: it downloads every market's 20 years in one go."""
    c = app.test_client()
    while True:
        symbols = [s for s, _, _ in TD.BOARD] + P.my_tickers()
        for path, query in [("/api/today", {}), ("/api/outlooks", {}), ("/api/sectors", {}),
                            *(("/api/season", {"symbol": s}) for s in symbols),
                            ("/api/hot", {}), ("/api/picks", {"years": 5, "market": "us"}), ("/api/scan", {"group": "mag7", "years": 5})]:
            try:
                c.get(path, query_string={**query, "fast": 1}, environ_overrides={"seasonality.wait": True})
            except Exception as e:
                app.logger.warning("Warming up %s failed: %s", path, e)
        time.sleep(3600)


def _stock(ticker: str, years: int, refresh: bool) -> tuple[StockResult, float]:
    def compute():
        company = U.lookup(ticker)
        if company is None:
            abort(404, f"Unknown ticker {ticker}")
        return analyze_stock(company, years)
    return _cached(("stock", ticker.upper(), years), refresh, compute)


def stock_payload(r: StockResult, fetched_at: float) -> dict:
    from seasonality.reports.pdf import _backtest_verdict, summary_lines  # report imports matplotlib; keep it lazy

    p = r.prices
    paths = r.ytd
    ma50, ma200 = p.rolling(50).mean(), p.rolling(200).mean()
    earn = [d for d in r.events.get("Earnings", []) if p.index[0] <= d <= p.index[-1]]
    m = r.context.macro[r.context.macro.index >= p.index[0]]
    monthly = p.resample("ME").last()
    return clean({
        "company": vars(r.company),
        "currency": CCY.of(r.company.ticker),
        "benchmark": U.benchmark(r.company.ticker)[1],
        "fetched_at": datetime.fromtimestamp(fetched_at).strftime("%Y-%m-%d %H:%M"),
        "state": r.state,
        "beta": r.beta,
        "summary": summary_lines(r),
        "plans": {s: plan(r, s) for s in STRATEGIES},
        "outlooks": [vars(o) for o in r.outlooks],
        "prices": {"dates": p.index, "close": p.values, "ma50": ma50.values, "ma200": ma200.values,
                   "earnings": earn},
        "grid": {"years": r.grid.index, "months": r.grid.columns, "values": r.grid.values},
        "stats": _records(r.stats, "month"),
        "best_months": r.best_months,
        "worst_months": r.worst_months,
        "weeks": _records(r.weeks, "window"),
        "yearly": _records(r.yearly, "year"),
        "ytd": {"years": [{"year": y, "days": paths[y].dropna().index, "values": paths[y].dropna().values}
                          for y in paths.columns],
                "average": {"days": (avg := A.ytd_average(paths)).index, "values": avg.values}},
        "entry": {"dates": r.entry.index, "values": r.entry.values},
        "macro_now": r.macro_now,
        "macro_table": r.macro_table.to_dict(orient="records"),
        "macro_series": {"dates": m.index, **{c: m[c].values for c in ("cpi_yoy", "fed_funds", "y10") if c in m},
                         "stock_index": (monthly / monthly.iloc[0] * 100).reindex(m.index).values},
        "events": r.event_table.to_dict(orient="records"),
        "upcoming": [{"date": d, "event": n} for d, n in r.upcoming],
        "backtest": r.backtest.to_dict(orient="records"),
        "backtest_verdict": _backtest_verdict(r.backtest) if not r.backtest.empty else None,
        "peers": _records(r.peers, "ticker"),
    })


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/universe")
def universe():
    return jsonify({name: [{"ticker": t, "name": n, "sector": s} for t, (n, s) in g.items()]
                    for name, g in (("Mag 7", U.MAG7), ("Private equity", U.PRIVATE_EQUITY),
                                    ("Mega caps", U.MEGA_CAP), ("UK (London)", U.UK), ("Commodities", U.COMMODITIES),
                                    ("Benchmarks", U.BENCHMARKS))})


@app.get("/api/lookup")
def lookup():
    """Same flow as the terminal: a best guess to confirm, plus alternatives to pick from."""
    q = request.args.get("q", "").strip()
    if not q:
        abort(400, "Enter a ticker or company name")
    match = U.lookup(q) if " " not in q or U.alias(q) else None  # "GBP to INR", "crude oil" resolve directly
    alts = [c for c in U.search(q) if not match or c.ticker != match.ticker]
    return jsonify({"match": vars(match) if match else None, "alternatives": [vars(c) for c in alts]})


@app.get("/api/analyze")
@_fast(CACHE_TTL)
def analyze():
    ticker = request.args.get("ticker", "").strip().upper()
    if not ticker:
        abort(400, "ticker is required")
    years = int(request.args.get("years", 5))
    try:
        r, ts = _stock(ticker, years, request.args.get("refresh") == "1")
    except ValueError as e:
        abort(422, str(e))
    return jsonify(stock_payload(r, ts))


@app.post("/api/ask")
def ask():
    """Stream Claude's answer to a question about an analyzed symbol, as plain text."""
    # JSON-only, so a page on another site can't spend API credits without a CORS preflight (which we never allow).
    if not request.is_json:
        abort(415, "Send JSON")
    body = request.get_json()
    ticker = str(body.get("ticker", "")).strip().upper()
    question = str(body.get("question", "")).strip()
    if not ticker or not question:
        abort(400, "ticker and question are required")
    if len(question) > Q.MAX_QUESTION:
        abort(400, f"Keep questions under {Q.MAX_QUESTION} characters")
    try:
        r, _ = _stock(ticker, int(body.get("years", 5)), False)
    except ValueError as e:
        abort(422, str(e))
    answer = Q.stream_answer(r, question, Q.clean_history(body.get("history")))
    return Response(stream_with_context(answer), mimetype="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/scan")
@_fast(CACHE_TTL)
def scan():
    group = request.args.get("group", "mag7")
    if group not in (*U.GROUPS, "all"):
        abort(400, "unknown group")
    years = int(request.args.get("years", 5))
    s, ts = _cached(("scan", group, years), request.args.get("refresh") == "1", lambda: scan_group(group, years))
    return jsonify(clean({
        "group": group,
        "fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
        "tickers": s.avg_grid.index, "months": s.avg_grid.columns,
        "avg": s.avg_grid.values, "win": s.win_grid.values,
        "peers": _records(s.peers, "ticker"),
        "macro_now": s.macro_now,
        "upcoming": [{"date": d, "event": n} for d, n in s.upcoming],
    }))


def _picks_key(years: int, extra: list[str] | tuple = (), market: str = "us") -> tuple:
    """Cache key for a picks ranking: the years plus every extra ticker (your saved list + ?extra=), sorted.
    The UK ranking only takes London ones."""
    mine = {t for t in (*P.my_tickers(), *extra) if market == "us" or U.is_uk(t)}
    return ("picks", years, tuple(sorted(mine)), market)


def _market_arg() -> str:
    market = request.args.get("market", "us").lower()
    if market not in P.MARKETS:
        abort(400, f"market must be one of {', '.join(P.MARKETS)}")
    return market


@app.get("/api/picks")
@_fast(CACHE_TTL, lambda: sorted(P.my_tickers()))
def picks():
    years = int(request.args.get("years", 5))
    extra = [x for x in request.args.get("extra", "").upper().replace(",", " ").split() if x][:20]
    market = _market_arg()
    key = _picks_key(years, extra, market)
    r, ts = _cached(key, request.args.get("refresh") == "1", lambda: stock_picks(years, list(key[2]), market))
    mine = set(P.my_tickers())
    return jsonify(clean({"fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"), "market": market, "mine": P.my_tickers(),
                          "picks": [{**p, "mine": p["ticker"] in mine} for p in r.picks],
                          "macro_now": r.macro_now, "t212": r.t212}))


@app.get("/api/picks/backtest")
def picks_backtest():
    """Both pick styles replayed over the last two years. Slow (~15 s) and it only changes daily, so kept 12 hours."""
    years = int(request.args.get("years", 5))
    try:
        market = _market_arg()
        bt, ts = _cached(("picks-backtest", years, market), request.args.get("refresh") == "1",
                         lambda: P.backtest(years, market=market), ttl=12 * 3600)
    except ValueError as e:
        abort(422, str(e))
    return jsonify(clean({"fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"), **bt}))


def _check(ticker: str, years: int, refresh: bool = False) -> tuple[dict, float]:
    def compute():
        known = U.all_known().get(ticker)
        company = None if known else U.lookup(ticker)
        if not known and company is None:
            abort(404, f"Unknown ticker {ticker}")
        return check_ticker(ticker, years, known[0] if known else company.name)
    try:
        return _cached(("pick-check", ticker, years), refresh, compute)
    except ValueError as e:
        abort(422, str(e))


def _ticker_arg(raw) -> str:
    ticker = str(raw or "").strip().upper()
    if not ticker or len(ticker) > 15 or not N.valid_symbol(ticker):
        abort(400, "ticker is required")
    return ticker


def _update_cached_picks(old_keys: dict[tuple, tuple], change) -> None:
    """Carry each cached ranking over to the new list's key, changed by `change(result, years)`, keeping its timestamp."""
    for (years, market), old in old_keys.items():
        new, hit = _picks_key(years, market=market), _cache.get(old)
        if hit and new != old:      # a US stock changes nothing in the UK ranking
            _cache[new] = (hit[0], change(hit[1], years))


def _cached_picks_keys() -> dict[tuple, tuple]:
    return {(k[1], k[3]): k for k in list(_cache) if k[0] == "picks" and k == _picks_key(k[1], market=k[3])}


@app.get("/api/picks/mine")
def picks_mine():
    return jsonify({"tickers": P.my_tickers(), "max": P.MAX_MY_PICKS})


@app.post("/api/picks/mine")
def picks_mine_add():
    """Add a ticker to your saved list (shared by the dashboard and the widget). It's scored first, so a typo can't be saved."""
    if not request.is_json:
        abort(415, "Send JSON")
    body = request.get_json()
    ticker, years = _ticker_arg(body.get("ticker")), int(body.get("years", 5))
    hit = _cache.get(("pick-check", ticker, years))
    row = hit[1] if hit else None
    if row is None and ticker not in U.all_known() and U.lookup(ticker) is None:  # quick check so a typo isn't saved
        abort(404, f"Unknown ticker {ticker}")
    before = _cached_picks_keys()
    try:
        tickers = P.add_my_ticker(ticker)
    except ValueError as e:
        abort(422, str(e))
    if row is not None:
        _update_cached_picks(before, lambda r, y: P.with_row(r, row) if y == years else r)
    return jsonify({"tickers": tickers, "max": P.MAX_MY_PICKS})


@app.put("/api/picks/mine")
def picks_mine_order():
    """Put your saved list in the order of {"tickers": [...]}."""
    order = (request.get_json() or {}).get("tickers") if request.is_json else None
    if not isinstance(order, list):
        abort(400, "Send JSON with a list of tickers")
    return jsonify({"tickers": P.order_my_tickers([str(t).upper() for t in order]), "max": P.MAX_MY_PICKS})


@app.delete("/api/picks/mine/<ticker>")
def picks_mine_remove(ticker: str):
    ticker = _ticker_arg(ticker)
    before = _cached_picks_keys()
    tickers = P.remove_my_ticker(ticker)
    _update_cached_picks(before, lambda r, y: P.without_ticker(r, ticker))
    return jsonify({"tickers": tickers, "max": P.MAX_MY_PICKS})


@app.get("/api/picks/check")
def picks_check():
    """Score one searched ticker with the picks checks: is it favorable to buy now?"""
    ticker, years = _ticker_arg(request.args.get("ticker")), int(request.args.get("years", 5))
    row, ts = _check(ticker, years, request.args.get("refresh") == "1")
    return jsonify(clean({"fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
                          "mine": ticker in P.my_tickers(), **row}))


@app.get("/api/picks/score")
def picks_score():
    """Score a list of tickers with both styles (an investor's holdings, say). Up to 30."""
    tickers = [t for t in request.args.get("tickers", "").upper().replace(",", " ").split() if N.valid_symbol(t)][:30]
    if not tickers:
        abort(400, "tickers is required")
    years = int(request.args.get("years", 5))
    rows, ts = _cached(("pick-score", years, tuple(sorted(tickers))), request.args.get("refresh") == "1",
                       lambda: P.score_list(tickers, years))
    return jsonify(clean({"fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"), "rows": rows}))


# ---------------------------------------------------------------- investors (13F) and SEC filings
@app.get("/api/investors")
def investors():
    from seasonality.sec import edgar as SD
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        abort(400, "Type at least two letters of a fund or investor")
    out, _ = _cached(("investors", q.lower()), False, lambda: SD.search_investors(q), ttl=6 * 3600)
    return jsonify(out)


@app.get("/api/investors/analysis")
def investors_analysis():
    """The big investors ranked, the stocks they hold most and those they bought lately (seasonality/sec/investors.py, once a day)."""
    from seasonality.sec import investors as IV
    return jsonify(clean(IV.get().view()))


@app.get("/api/investors/<cik>")
def investor(cik: str):
    from seasonality.sec import edgar as SD
    from seasonality.sec import edgar13f as E
    if not cik.isdigit() or len(cik) > 10:
        abort(400, "Not a CIK")
    try:
        out, ts = _cached(("investor", cik.zfill(10)), request.args.get("refresh") == "1",
                          lambda: SD.investor_holdings(cik), ttl=12 * 3600)
    except E.EdgarError as e:
        abort(422, str(e))
    return jsonify(clean({"fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"), **out}))


@app.get("/api/filings/<symbol>")
def filings(symbol: str):
    """A company's SEC fundamentals and its 8-Ks from the last 120 days (red flags marked)."""
    from seasonality.sec import edgar as SD
    symbol = _ticker_arg(symbol)
    return jsonify(clean({"symbol": symbol, **SD.fundamentals(symbol)}))


# ---------------------------------------------------------------- a year of SEC filings, read into cache/filings.db
@app.get("/api/library")
def library_latest():
    """The newest reports and events filed by the companies you follow."""
    from seasonality.filings import runner as FR
    return jsonify(clean(FR.get().latest()))


@app.get("/api/library/stock/<symbol>")
def library_stock(symbol: str):
    """One company's filings of the last year. Asking reads its filings next; counts.waiting says how many are left that matter
    to ?q=, the question being asked, if any."""
    from seasonality.filings import runner as FR
    return jsonify(clean(FR.get().stock(_symbols_arg([symbol])[0], request.args.get("q", "")[:500])))


@app.get("/api/library/filing/<accession>")
def library_filing(accession: str):
    """The opening of one stored filing, to read in place."""
    from seasonality.filings import runner as FR
    out = FR.get().store.text(accession, 12) if re.fullmatch(r"\d{10}-\d\d-\d{6}", accession) else None
    if out is None:
        abort(404, "That filing isn't stored")
    return jsonify(out)


# ---------------------------------------------------------------- hedge: overnight leveraged-ETF trades
HEDGE_TTL = 5 * 60  # intraday picks move; don't reuse them as long as the seasonality results


@app.get("/api/hedge")
def hedge():
    try:
        budget = float(request.args.get("budget", 1000))
        n = int(request.args.get("n", 2))
    except ValueError:
        abort(400, "budget and n must be numbers")
    if not (1 <= budget <= 1_000_000 and 1 <= n <= 5):
        abort(400, "budget must be 1–1,000,000 and picks 1–5")
    r, ts = _cached(("hedge", budget, n), request.args.get("refresh") == "1", lambda: H.hedge_plan(budget, n),
                    ttl=HEDGE_TTL)
    bt = r.backtest
    eq = bt["equity"]
    return jsonify(clean({
        "fetched_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
        "as_of": r.as_of, "partial_day": r.partial_day, "clock": H.market_clock(), "warnings": r.warnings,
        "settings": r.settings, "market": r.market, "picks": r.picks, "watchlist": r.watchlist,
        "t212": {k: r.t212[k] for k in ("configured", "environment", "error")} | {"mapped": len(r.t212["matches"])},
        "backtest": {"summary": bt["summary"],
                     "equity": {"dates": eq.index, "strategy": eq["strategy"].values, "baseline": eq["baseline"].values},
                     "recent": bt["trades"].iloc[::-1].head(40).to_dict(orient="records")},
    }))


QUOTES_TTL = 20  # seconds; the ticker polls every 30s while the market is open


@app.get("/api/hedge/ticker")
def hedge_ticker():
    """Live ticker of the hottest names. Rankings come from the cached plan (5 min); prices refresh every ~20s."""
    n = min(max(int(request.args.get("n", 10)), 1), 21)
    r, ts = _cached(("hedge", 1000.0, 2), False, lambda: H.hedge_plan(1000, 2), ttl=HEDGE_TTL)
    names = [w["etf"] for w in r.watchlist[:n]] + [p["etf"] for p in r.picks]
    syms = tuple(sorted({s for w in r.watchlist if w["etf"] in names for s in (w["etf"], w["underlying"])}))
    quotes, _ = _cached(("quotes", syms), False, lambda: H.live_quotes(list(syms)), ttl=QUOTES_TTL)
    s = r.backtest["summary"]
    return jsonify(clean({
        "updated": datetime.now().strftime("%H:%M:%S"), "ranked_at": datetime.fromtimestamp(ts).strftime("%H:%M"),
        "clock": H.market_clock(), "risk_on": r.market["risk_on"], "would_pick": r.market["would_pick"],
        "picks": [{"etf": p["etf"], "name": p["name"], "leverage": p["leverage"], "alloc": p["alloc"],
                   "t212": (p["t212"] or {}).get("ticker")} for p in r.picks],
        "items": H.ticker_items(r, quotes, n),
        "backtest": {k: s[k] for k in ("total_pnl", "baseline", "baseline_total_pnl", "day_win_rate", "days_tested")},
    }))


HOT_TTL = 60  # seconds; Yahoo's screeners update through the session


def _hot_rows(clock: dict, refresh: bool = False):
    """(hedge plan, hot-stock rows, fetched-at) shared by the Activity tab and Simple mode."""
    # Fetch the plan first: _cached holds a non-reentrant lock, so it can't be called from inside another compute.
    plan, _ = _cached(("hedge", 1000.0, 2), False, lambda: H.hedge_plan(1000, 2), ttl=HEDGE_TTL)
    t212 = None
    if T.configured():
        try:
            t212 = set(T.client().symbol_map())
        except T.T212Error:
            t212 = None
    rows, ts = _cached(("hot",), refresh, lambda: AC.hot_stocks(clock["session_fraction"], plan.watchlist, t212,
                                                                clock["today"]), ttl=HOT_TTL)
    return plan, rows, ts


@app.get("/api/hot")
@_fast(60)
def hot():
    """Hot stocks by activity (volume vs normal, $ volume, size of move), cross-referenced with the Overnight plan."""
    clock = H.market_clock()
    plan, rows, ts = _hot_rows(clock, request.args.get("refresh") == "1")
    return jsonify(clean({"updated": datetime.fromtimestamp(ts).strftime("%H:%M:%S"), "clock": clock,
                          "hedge_risk_on": plan.market["risk_on"], "stocks": rows,
                          "rules": {"min_market_cap": AC.MIN_MARKET_CAP, "min_price": AC.MIN_PRICE,
                                    "hot_rvol": AC.HOT_RVOL, "hot_move": AC.HOT_MOVE}}))


@app.get("/api/simple")
def simple():
    """Simple mode: the market, busy stocks, seasonal picks and headlines in plain words for beginners.
    Picks are included only once /api/picks has computed them (it takes a while); until then "picks" is null."""
    clock = H.market_clock()
    plan, rows, ts = _hot_rows(clock)
    quotes, _ = _cached(("quotes", tuple(S.QUOTE_SYMBOLS)), False, lambda: H.live_quotes(S.QUOTE_SYMBOLS), ttl=QUOTES_TTL)
    market = S.market_view(quotes, clock, plan.market)
    hot = [r for r in rows if r["hot"]][:5]
    hit = _cache.get(_picks_key(5))
    picks = None if not hit else [p for p in hit[1].picks if p["tone"] == "good"][:4]
    headlines = N.news_for([*(h["symbol"] for h in hot), *(p["ticker"] for p in picks or [])], limit=12)
    first = {}  # each stock's newest headline, shown under it
    for h in headlines:
        for sym in h["symbols"]:
            first.setdefault(sym, h)
    return jsonify(clean({
        "updated": datetime.fromtimestamp(ts).strftime("%H:%M:%S"),
        **market,
        "briefing": S.briefing(market, hot, picks, headlines),
        "hot": [{"symbol": h["symbol"], "name": h["name"], "change_pct": h["change_pct"], "rvol": h["rvol"],
                 "text": S.hot_text(h, market["when"]), "headline": first.get(h["symbol"])} for h in hot],
        "picks": None if picks is None else [
            {"ticker": p["ticker"], "name": p["name"], "expected_20d": p["expected_20d"],
             "prob_up_20d": p["prob_up_20d"], "text": S.pick_text(p), "headline": first.get(p["ticker"])} for p in picks],
        "news": headlines[:6],
    }))


SEASON_TTL = 15 * 60  # the past doesn't move, but the recent prices do


@app.get("/api/today")
@_fast(60, lambda: P.my_tickers())
def today_board():
    """The market board (indexes, currencies, commodities) and your own list, with each one's latest move."""
    clock, mine = H.market_clock(), P.my_tickers()
    symbols = tuple([s for s, _, _ in TD.BOARD] + mine)
    quotes, ts = _cached(("board", symbols), False, lambda: H.live_quotes(list(symbols)), ttl=HOT_TTL)
    names = {t: n for t, (n, _) in U.all_known().items()}
    return jsonify(clean({"updated": datetime.fromtimestamp(ts).strftime("%H:%M:%S"), "clock": clock,
                          **TD.board(quotes, clock, mine, names)}))


@app.get("/api/ticks")
def ticks():
    """The last trade of ?symbols=AAPL,MSFT from Yahoo's stream, for the Today page to ask every second: {symbol: {"price", "at"}}, only
    those that are trading right now. It answers from memory."""
    from seasonality.market import ticks as TK
    return jsonify(TK.latest(_symbols_arg(request.args.get("symbols", "").split(","))))


@app.get("/api/season")
@_fast(SEASON_TTL)
def season():
    """How ?symbol= went on from today's date in each of up to 20 past years, with its recent prices."""
    symbol = request.args.get("symbol", "").strip().upper()
    if not N.valid_symbol(symbol):
        abort(400, "Not a ticker symbol")
    r, _ = _cached(("season", symbol, date.today()), False, lambda: TD.season(symbol), ttl=SEASON_TTL)
    if r is None:
        _cache.pop(("season", symbol, date.today()), None)  # a failed download shouldn't stick for hours
        abort(404, f"Not enough price history for {symbol}")
    return jsonify(clean(r))


@app.get("/api/outlooks")
@_fast(SEASON_TTL, lambda: sorted(P.my_tickers()))
def outlooks():
    """The market list's sparklines and seasonal odds, for the board and your own stocks."""
    symbols = tuple(dict.fromkeys([s for s, _, _ in TD.BOARD] + P.my_tickers()))
    key = ("outlooks", symbols, date.today())
    r, _ = _cached(key, False, lambda: TD.outlooks(list(symbols)), ttl=SEASON_TTL)
    if not r:
        _cache.pop(key, None)
    return jsonify(clean(r))


@app.get("/api/sectors")
@_fast(6 * 3600)
def sectors():
    """Average monthly return of the 11 US sector funds: which sectors have a season, and when."""
    r, _ = _cached(("sectors", date.today()), False, TD.sectors, ttl=SEASON_TTL)
    if r is None:
        _cache.pop(("sectors", date.today()), None)
        abort(404, "Sector prices are unavailable; try again in a minute.")
    return jsonify(clean(r))


@app.get("/api/news")
def news():
    """Latest headlines for a comma-separated list of symbols (the ones on screen in the widget), newest first."""
    symbols = [s.strip().upper() for s in request.args.get("symbols", "").split(",") if s.strip()]
    if not symbols:
        abort(400, "Pass ?symbols=AAPL,MSFT")
    bad = [s for s in symbols if not N.valid_symbol(s)]
    if bad:
        abort(400, f"Not a ticker symbol: {', '.join(bad[:3])}")
    try:
        limit = min(max(int(request.args.get("limit", 40)), 1), 100)
    except ValueError:
        abort(400, "limit must be a number")
    brokers = request.args.get("brokers") == "1"
    newsletters = request.args.get("newsletters") == "1"
    return jsonify(clean({"updated": datetime.now().strftime("%H:%M:%S"), "symbols": symbols[:N.MAX_SYMBOLS],
                          "items": N.news_for(symbols, limit, brokers, newsletters)}))


# ---------------------------------------------------------------- the news desk: stories read by a local model
def _symbols_arg(raw) -> list[str]:
    symbols = [str(s).strip().upper() for s in raw if str(s).strip()]
    bad = [s for s in symbols if not N.valid_symbol(s)]
    if bad:
        abort(400, f"Not a ticker symbol: {', '.join(bad[:3])}")
    return list(dict.fromkeys(symbols))[:N.MAX_SYMBOLS]


@app.get("/api/newsdesk")
def newsdesk_feed():
    """What's worth knowing about ?symbols=AAPL,MSFT: items the local model kept, and one broker line per stock."""
    from seasonality.newsdesk import runner as ND
    symbols = _symbols_arg(request.args.get("symbols", "").split(","))
    return jsonify(clean({"updated": datetime.now().strftime("%H:%M:%S"), **ND.get().feed(symbols)}))


@app.get("/api/newsdesk/status")
def newsdesk_status():
    """{"ok", "note", ...}: ok is false when there's no local model, and the pages then show the original headlines."""
    from seasonality.newsdesk import runner as ND
    return jsonify(ND.get().status())


TIMELINE_DEFAULT = ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "TSLA"]     # until you have stocks of your own


@app.get("/api/newsdesk/timeline")
def newsdesk_timeline():
    """The "What happened" list: the last ?days=14 of stories per company, newest first. Your own stocks, plus ?symbols=;
    with ?only=1 just those (a chosen stock). ?aside=1 adds the stories the model set aside, ?ratings=1 the latest broker
    ratings: with only=1 all of the last 90 days."""
    from seasonality.newsdesk import runner as ND
    try:
        days = min(max(int(request.args.get("days", ND.TIMELINE_DAYS)), 1), ND.TIMELINE_DAYS)
    except ValueError:
        abort(400, "days must be a number")
    markets = {s: name for s, name, _ in TD.BOARD}
    asked = request.args.get("symbols", "").split(",")
    only = request.args.get("only") == "1"
    symbols = _symbols_arg(asked if only else [*(P.my_tickers() or TIMELINE_DEFAULT), *asked])
    if not symbols:
        abort(400, "Pass ?symbols=AAPL with only=1")
    out = ND.get().timeline(symbols, days, request.args.get("aside") == "1",
                            (None if only else ND.RATINGS) if request.args.get("ratings") == "1" else 0)
    for c in out["companies"]:
        c["name"] = markets.get(c["ticker"], c["name"])
        c["market"] = ND.is_market(c["ticker"])
    return jsonify(clean({"updated": datetime.now().strftime("%H:%M"), **out}))


@app.get("/api/newsdesk/stock/<symbol>")
def newsdesk_stock(symbol: str):
    """One stock's stored news. Asking moves its unread stories to the front; counts.waiting says how many are left."""
    from seasonality.newsdesk import runner as ND
    return jsonify(clean({"updated": datetime.now().strftime("%H:%M:%S"), **ND.get().ticker(_symbols_arg([symbol])[0])}))


@app.get("/api/newsdesk/find")
def newsdesk_find():
    """What the search box was asked: {"question", "symbols", "alternatives"}. ?on=NVDA is the stock on screen, meant by
    "why did it fall?". ?chat=<its id>&turn=2: a follow-up, always a question, in a conversation
    about ?on=NVDA,AMD. "means" is then the question in full. "tv": it asks what was said on Bloomberg, so there's no need to look in filings."""
    from seasonality.livenotes import find as LF
    from seasonality.newsdesk import answer as NA
    from seasonality.newsdesk import llm, reader
    q, on = request.args.get("q", "").strip()[:NA.MAX_QUESTION], request.args.get("on", "").strip().upper()
    if not q:
        abort(400, "Type a stock or a question")
    if chat := request.args.get("chat"):
        from seasonality.newsdesk import runner as ND
        try:
            history = ND.get().metrics.chat(chat, int(request.args.get("turn", 2)))
        except ValueError:
            abort(400, "turn must be a number")
        names, about = reader.listed(), [s for s in on.split(",") if N.valid_symbol(s)][:3]
        found = NA.follow_up(q, about, names)
        try:
            means = NA.full_question(q, history, found, names)
        except llm.LLMError as e:
            abort(422, str(e))
        return jsonify({"question": q, "means": means, "symbols": [{"ticker": t, "name": names.get(t, "")} for t in found], "alternatives": [], "tv": _is_local() and LF.about_tv(means)})
    if not NA.is_question(q):
        match = U.lookup(q) if " " not in q or U.alias(q) else None
        alts = [] if match else U.search(q)
        # The best match is it when it's the only one, or a US or London listing with that name ("Rivian": RIVN, not RIVN.MX)
        if alts and (len(alts) == 1 or (("." not in alts[0].ticker or U.is_uk(alts[0].ticker)) and q.lower() in alts[0].name.lower())):
            match, alts = alts[0], []
        return jsonify({"question": None, "symbols": [vars(match)] if match else [], "alternatives": [vars(c) for c in alts]})
    found, tv = NA.find_symbols(q, reader.listed()), _is_local() and LF.about_tv(q)
    if not found and not tv:            # "what did Bloomberg say about Cuba?" is about no company
        try:
            name = NA.name_in(q)
        except llm.LLMError:
            name = ""
        found = [c.ticker for c in U.search(name)[:1]] if name else []
    if not found and not tv and N.valid_symbol(on):
        found = [on]
    names = reader.listed()
    return jsonify({"question": q, "symbols": [{"ticker": t, "name": names.get(t, "")} for t in found], "alternatives": [], "tv": tv})


class _Gone(Exception):
    """The page that asked has left, or asked something else."""


def _told(work):
    """Lines of JSON from work(on_point), which runs beside this. When the page goes away, the model is stopped too."""
    from seasonality.newsdesk import llm
    lines, gone = queue.Queue(), threading.Event()

    def on_point(point, sources):
        if gone.is_set():
            raise _Gone
        if point:
            lines.put({"point": point, "sources": sources})

    def run():
        try:
            lines.put({"done": work(on_point)})
        except _Gone:
            pass
        except llm.LLMError as e:
            lines.put({"error": str(e)})
        except Exception:
            app.logger.exception("Streaming an answer failed")
            lines.put({"error": "Something went wrong while writing the answer."})

    threading.Thread(target=run, name="answer", daemon=True).start()
    try:
        while True:
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                yield "\n"              # fails when nobody is listening any more
                continue
            yield json.dumps(clean(line)) + "\n"
            if "point" not in line:
                return
    finally:
        gone.set()


@app.post("/api/newsdesk/ask")
def newsdesk_ask():
    """{"symbols": [...], "question": "..."} -> points with their sources. No question: the brief on that one stock.
    No symbols: a question about everything stored. "scope": "news" or "filings" for only that kind of source.
    "stream": true answers a question a sentence at a time, each once it has passed the check, as lines of JSON:
    {"point", "sources"}..., then {"done": the whole answer} or {"error"}. Empty lines mean it's still working.
    "chat": the page's id for a conversation, "turn": this question's place in it, "means": a follow-up in full, from /find."""
    from seasonality.newsdesk import answer as NA
    from seasonality.newsdesk import llm
    from seasonality.newsdesk import runner as ND
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("symbols", []), list) or not isinstance(body.get("question") or "", str):
        abort(400, 'Send {"symbols": [...], "question": "..."}')
    symbols, question = _symbols_arg(body.get("symbols", []))[:3], (body.get("question") or "").strip()
    if not question and len(symbols) != 1:
        abort(400, "Ask a question, or name one stock for its brief")
    waited = body.get("waited", 0)      # seconds the page spent on new stories first, for Settings → Metrics
    if isinstance(waited, bool) or not isinstance(waited, (int, float)) or not 0 <= waited <= 3600:
        abort(400, "waited must be a number of seconds")
    scope = body.get("scope", "all")    # the page's two panes ask separately: "filings" and "news"
    if scope not in NA.SCOPES:
        abort(400, f"scope must be one of: {', '.join(NA.SCOPES)}")
    chat, turn = body.get("chat"), body.get("turn", 1)
    if chat is not None and not (isinstance(chat, str) and re.fullmatch(r"[0-9a-f]{16,64}", chat)):
        abort(400, "chat must be 16 to 64 hexadecimal digits")
    if isinstance(turn, bool) or not isinstance(turn, int) or not 1 <= turn <= 1000 or turn > 1 and not chat:
        abort(400, "turn counts a chat's questions from 1")
    means = body.get("means") or None
    if means is not None and (not isinstance(means, str) or len(means) > 2 * NA.MAX_QUESTION):
        abort(400, "means must be a question")
    if not ND.enabled():
        abort(422, "The news desk is turned off (NEWSDESK=off).")
    if scope == "all" and question:     # the widget doesn't open the filings itself; have them read for the next question
        from seasonality.filings import runner as FR
        for s in symbols if FR.enabled() else []:
            FR.get().want(s)
    tv = _is_local()                    # transcripts stay on this computer
    if question and body.get("stream") is True:
        return Response(_told(lambda on_point: ND.get().answer(symbols, question, waited, scope, on_point, chat, turn, means, tv)),
                        mimetype="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    try:
        out = (ND.get().answer(symbols, question, waited, scope, None, chat, turn, means, tv) if question
               else ND.get().brief(symbols[0], str(body.get("name") or "")[:80], waited, scope))
    except llm.LLMError as e:
        abort(422, str(e))
    return jsonify(clean(out))


@app.get("/api/newsletters")
def newsletters():
    """Investors' own latest posts (Michael Burry's Cassandra Unchained), newest first."""
    from seasonality.market import newsletters as NL
    feeds = [{"id": f[0], "name": f[1], "author": f[2], "label": f[3], "home": f[4].removesuffix("/feed")} for f in NL.FEEDS]
    return jsonify({"feeds": feeds, "items": NL.latest(8), "updated": datetime.now().strftime("%H:%M:%S")})


@app.get("/api/brokers/<symbol>")
def brokers(symbol: str):
    """What brokers and analysts are saying: rating and target changes, consensus drift, estimate revisions,
    earnings surprises, and plain-English takeaways."""
    from seasonality.market import brokers as B

    symbol = symbol.strip().upper()
    if not N.valid_symbol(symbol):
        abort(400, "Not a ticker symbol")
    return jsonify(clean(B.view(symbol)))


@app.get("/api/article")
def article():
    """The opening 300-400 words of a news story, to expand its headline in place."""
    from seasonality.market import articles as AR

    url = request.args.get("url", "").strip()
    if not url.startswith(("https://", "http://")) or len(url) > 2000:
        abort(400, "Pass ?url=https://...")
    return jsonify(AR.article(url))


@app.get("/api/details/<symbol>")
def details(symbol: str):
    """Company facts, a 1-month price line and the latest headlines for one stock (the widget's detail panel)."""
    symbol = symbol.strip().upper()
    if not N.valid_symbol(symbol):
        abort(400, "Not a ticker symbol")
    return jsonify(clean(N.details(symbol)))


@app.get("/api/chart/<symbol>")
def chart(symbol: str):
    """Closes for the price charts of the widget and the Today page; ?range=1d|3d|1w|1m|3m|6m."""
    symbol, rng = symbol.strip().upper(), request.args.get("range", "1m").lower()
    if not N.valid_symbol(symbol):
        abort(400, "Not a ticker symbol")
    if rng not in N.CHART_RANGES:
        abort(400, f"range must be one of {', '.join(N.CHART_RANGES)}")
    return jsonify(clean(N.chart(symbol, rng)))


@app.get("/ideas")
def ideas_page():
    """The background analyst's cases, opened in its own tab from the widget's Ideas button or the dashboard."""
    return app.send_static_file("ideas.html")


@app.get("/api/ideas")
def ideas():
    """Every case (open ones first) with the analyst's status. `new` = open cases you haven't opened yet."""
    from seasonality.analyst import runner as AN
    a = AN.get()
    cases = a.summaries()
    return jsonify(clean({"status": a.status(), "cases": cases,
                          "new": sum(1 for c in cases if c["active"] and not c["seen"]),
                          "open": sum(1 for c in cases if c["active"])}))


@app.get("/api/ideas/<ticker>")
def idea(ticker: str):
    from seasonality.analyst import runner as AN
    c = AN.get().store.cases().get(_ticker_arg(ticker))
    if c is None:
        abort(404, f"No case for {ticker}")
    return jsonify(clean(c))


@app.post("/api/ideas/seen")
def ideas_seen():
    """Mark cases as read: {"tickers": [...]}, or every case when tickers is left out."""
    from seasonality.analyst import runner as AN
    body = _json_body()
    tickers = body.get("tickers") if isinstance(body, dict) else None
    if tickers is not None and not (isinstance(tickers, list) and all(isinstance(t, str) for t in tickers)):
        abort(400, "tickers must be a list of strings")
    return jsonify({"marked": AN.get().store.mark_seen([t.upper() for t in tickers] if tickers is not None else None)})


@app.post("/api/ideas/run")
def ideas_run():
    """Scan now instead of waiting for the schedule. Only from this Mac, since a scan can spend Claude calls."""
    from seasonality.analyst import runner as AN
    _local_only()
    _json_body()
    if not AN.enabled():
        abort(422, "The analyst is turned off (ANALYST=off).")
    a = AN.get()
    a.start()
    a.run_now()
    return jsonify({"started": True})


# ---------------------------------------------------------------- Ideas: the intraday predictor
@app.get("/ideas/predict")
def predict_page():
    return app.send_static_file("predict.html")


@app.get("/api/predict")
def predict_tracked():
    """The stocks you track, each with the current session's forecast at a glance."""
    from seasonality.predictor import tracker as PR
    p = PR.get()
    return jsonify(clean({"tracked": p.tracked(), "status": p.status()}))


@app.post("/api/predict/track")
def predict_track():
    """Start tracking {"ticker": "NVDA"}. Its model trains and its forecast locks when you next open it."""
    from seasonality.predictor import tracker as PR
    body = _json_body()
    try:
        return jsonify(clean(PR.get().track(str((body or {}).get("ticker") or ""))))
    except LookupError as e:
        abort(404, str(e))
    except ValueError as e:
        abort(422, str(e))


@app.delete("/api/predict/track/<ticker>")
def predict_untrack(ticker: str):
    """Stop tracking. Its forecasts, errors and saved models stay, so tracking it again carries on."""
    from seasonality.predictor import tracker as PR
    if not PR.get().untrack(_ticker_arg(ticker)):
        abort(404, f"{ticker} isn't tracked")
    return jsonify(clean({"tracked": PR.get().tracked()}))


@app.get("/api/predict/<ticker>")
def predict_view(ticker: str):
    """One stock's day: the locked forecast, the live price, how far it has strayed, and every scored day so far.
    ?date=YYYY-MM-DD replays an earlier session."""
    from seasonality.predictor import tracker as PR
    ticker = _ticker_arg(ticker)
    if not PR.valid_ticker(ticker):
        abort(400, "The predictor covers US-listed stocks and ETFs")
    day = None
    if request.args.get("date"):
        try:
            day = date.fromisoformat(request.args["date"])
        except ValueError:
            abort(400, "date must be YYYY-MM-DD")
    return jsonify(clean(PR.get().view(ticker, day)))


# ---------------------------------------------------------------- Agents: virtual money, traded by Claude or by rules
@app.get("/agents")
def agents_page():
    return app.send_static_file("agents.html")


@app.get("/api/agents")
def agents_view():
    """Every agent with its cash, holdings, trades, decisions and daily values, plus the loop's status."""
    from seasonality.agents import runner as AG
    return jsonify(plain(AG.get().view()))


def _agents_change(change):
    """Only from this computer: a start leads to Claude requests, and a reset clears a record."""
    from seasonality.agents import runner as AG
    _local_only()
    body = _json_body()
    r = AG.get()
    try:
        change(r, body if isinstance(body, dict) else {})
    except LookupError as e:
        abort(404, str(e))
    except (ValueError, TypeError) as e:
        abort(422, str(e))
    return jsonify(plain(r.view()))


@app.post("/api/agents/start")
def agents_start():
    """{"ids": ["claude", ...], "cash": 10000}: give each its virtual cash. The benchmark starts with them."""
    def change(r, b):
        ids = b.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("ids must be a list of agents")
        r.launch(ids, float(b.get("cash", 10_000)))
    return _agents_change(change)


@app.post("/api/agents/backend")
def agents_backend():
    """{"backend": "plan" | "api"}: ask Claude through your Claude plan (Claude Code) or with the API key."""
    return _agents_change(lambda r, b: r.set_backend(b.get("backend")))


@app.post("/api/agents/<id_>/<action>")
def agents_action(id_: str, action: str):
    if action not in ("pause", "resume", "reset"):
        abort(404, "Unknown action")
    return _agents_change(lambda r, b: r.reset(id_) if action == "reset" else r.set_active(id_, action == "resume"))


@app.get("/api/live")
def live_channels():
    """The widget's Live tab: official 24/7 news streams with their live status, then your own streams."""
    from seasonality.market import live as LV
    return jsonify({"channels": LV.channels(), "updated": datetime.now().strftime("%H:%M:%S")})


@app.post("/api/live/custom")
def live_add():
    """Save a stream of your own: {"name": ..., "url": a YouTube link, .m3u8 or video URL}. Only from this Mac."""
    from seasonality.market import live as LV
    _local_only()
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("url"), str):
        abort(400, "Send {name, url}")
    try:
        return jsonify(LV.add_custom(str(body.get("name") or ""), body["url"]))
    except ValueError as e:
        abort(422, str(e))


@app.delete("/api/live/custom/<item_id>")
def live_remove(item_id: str):
    from seasonality.market import live as LV
    _local_only()
    if not LV.remove_custom(item_id):
        abort(404, "No such stream")
    return jsonify({"removed": item_id})


@app.get("/api/live/notes")
def live_notes():
    """Notes on what was said on Bloomberg in the last 24 hours (seasonality/livenotes), and whether that's turned on."""
    from seasonality.livenotes import runner as LR
    return jsonify(LR.get().view())


@app.post("/api/live/notes")
def live_notes_turn():
    """{"on": true or false}. Only from this computer."""
    from seasonality.livenotes import runner as LR
    _local_only()
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
        abort(400, 'Send {"on": true} or false')
    try:
        LR.get().turn(body["on"])
    except ValueError as e:
        abort(422, str(e))
    return jsonify(LR.get().view())


@app.get("/api/live/said/<int:window_id>")
def live_said(window_id: int):
    """The transcript a note was written from. Only on this computer."""
    from seasonality.livenotes import runner as LR
    _local_only()
    said = LR.get().store.said(window_id)
    if said is None:
        abort(404, "That was erased: transcripts are kept for 24 hours.")
    return jsonify(said)


@app.get("/widget")
def widget():
    """Compact panel for the macOS desktop widget (Übersicht) or any small browser window."""
    return app.send_static_file("widget.html")


@app.get("/settings")
def settings_page():
    return app.send_static_file("settings.html")


def _is_local() -> bool:
    host = (request.host or "").rsplit(":", 1)[0].strip("[]").lower()
    return request.remote_addr in ("127.0.0.1", "::1") and host in ("127.0.0.1", "localhost", "::1")


def _local_only() -> None:
    """API keys can only be viewed or changed from the Mac running the server, even when it serves the LAN.
    The Host check stops a page on another site from reaching us through DNS rebinding."""
    if not _is_local():
        abort(403, "Settings can only be changed on the Mac running Stock Seasonality, at http://127.0.0.1.")


@app.get("/api/settings")
def settings_get():
    from seasonality.config import settings as ST
    _local_only()
    return jsonify({"keys": ST.status(), "file": str(ST.ENV_FILE)})


@app.post("/api/settings")
def settings_post():
    from seasonality.config import settings as ST
    _local_only()
    if not request.is_json:  # JSON-only: other sites can't post here without a CORS preflight
        abort(415, "Send JSON")
    body = request.get_json()
    if not isinstance(body, dict) or not all(isinstance(v, (str, type(None))) for v in body.values()):
        abort(400, "Send an object of key names to values")
    try:
        ST.save(body)
    except ValueError as e:
        abort(400, str(e))
    _cache.clear()  # e.g. picks are filtered by Trading 212 availability once a key is set
    return jsonify({"keys": ST.status()})


def _news_models() -> Response:
    from seasonality.config import settings as ST
    from seasonality.newsdesk import llm
    try:
        models, note = llm.installed(), None
    except llm.LLMError as e:
        models, note = [], str(e)
    return jsonify({"models": models, "current": llm.model(), "default": llm.DEFAULT_MODEL, "from_shell": ST.news_model()[1], "note": note})


@app.get("/api/newsdesk/models")
def news_models_get():
    """The models Ollama has on this computer, and the one the news desk uses."""
    _local_only()
    return _news_models()


@app.post("/api/newsdesk/models")
def news_models_post():
    """{"model": "qwen3.5:2b"}: read and answer with this one from now on."""
    from seasonality.config import settings as ST
    from seasonality.newsdesk import llm
    from seasonality.newsdesk import runner as ND
    _local_only()
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("model"), str):
        abort(400, 'Send {"model": "name"}')
    if ST.news_model()[1]:
        abort(409, "NEWS_MODEL is set in your shell; change it there.")
    try:
        llm.choose(body["model"])
    except ValueError as e:
        abort(400, str(e))
    except llm.LLMError as e:
        abort(422, str(e))
    ND.get().wake.set()
    return _news_models()


@app.get("/api/metrics")
def metrics_get():
    """How the news answers are doing. ?days=30 (0 for all), ?kind=question or brief, ?turn=single, multi, or a
    question's place in its conversation: 1, 2, 3, 4 (and later). This computer only: it lists what
    you asked."""
    from seasonality.newsdesk import runner as ND
    _local_only()
    from seasonality.newsdesk.metrics import TURNS
    kind, turn = request.args.get("kind") or None, request.args.get("turn") or None
    try:
        days = int(request.args.get("days", 30))
    except ValueError:
        abort(400, "days must be a number")
    if days < 0 or kind not in (None, "question", "brief") or turn not in (None, "multi", *TURNS):
        abort(400, "days can't be negative, kind is question or brief, and turn is single, multi, 1, 2, 3 or 4")
    d = ND.get()
    return jsonify(clean({"status": d.status(), **d.metrics.report(days or None, kind, turn)}))


@app.post("/api/metrics/fact/<int:fact_id>")
def metrics_fact(fact_id: int):
    """{"yours": "true" | "wrong" | null}: your verdict on one fact, which replaces the checker's. null takes it back."""
    from seasonality.newsdesk import runner as ND
    _local_only()
    body = _json_body()
    if not isinstance(body, dict) or "yours" not in body or body["yours"] not in ("true", "wrong", None):
        abort(400, 'Send {"yours": "true"}, "wrong" or null')
    if not ND.get().metrics.overrule(fact_id, body["yours"]):
        abort(404, "No such fact")
    return jsonify({"ok": True})


@app.post("/api/hedge/execute")
def hedge_execute():
    """Sell what's due, then buy tonight's picks (paper). Uses the same plan the page is showing."""
    b = _json_body()
    try:
        budget, n = float(b.get("budget", 1000)), int(b.get("n", 2))
    except (TypeError, ValueError):
        abort(400, "budget and n must be numbers")
    if not (1 <= budget <= 1_000_000 and 1 <= n <= 5):
        abort(400, "budget must be 1–1,000,000 and picks 1–5")
    r, _ = _cached(("hedge", budget, n), False, lambda: H.hedge_plan(budget, n), ttl=HEDGE_TTL)
    return jsonify(clean(H.execute(r)))


@app.get("/api/hedge/trades")
def hedge_trades():
    positions = T.client().positions() if T.configured() else None
    return jsonify(clean({"configured": T.configured(), "trades": H.open_trades(positions)}))


def _json_body() -> dict:
    # JSON-only, so a page on another site can't submit orders without a CORS preflight (which we never allow).
    if not request.is_json:
        abort(415, "Send JSON")
    return request.get_json()


@app.post("/api/hedge/buy")
def hedge_buy():
    b = _json_body()
    try:
        args = (str(b["t212_ticker"]), float(b["quantity"]), str(b.get("etf", "")), float(b.get("ref_price") or 0),
                float(b.get("stop_pct") or 0), float(b.get("target_pct") or 0))
    except (KeyError, TypeError, ValueError):
        abort(400, "t212_ticker and a numeric quantity are required")
    return jsonify(clean(H.place_buy(*args)))


@app.post("/api/hedge/sell")
def hedge_sell():
    b = _json_body()
    if b.get("all_due"):
        return jsonify(clean({"results": H.sell_due()}))
    if not b.get("t212_ticker"):
        abort(400, "t212_ticker is required")
    return jsonify(clean(H.place_sell(str(b["t212_ticker"]))))


# ---------------------------------------------------------------- Trading 212 paper account
@app.get("/api/t212/account")
def t212_account():
    if not T.configured():
        return jsonify({"configured": False, "environment": T.ENVIRONMENT})
    c = T.client()
    try:
        summary, summary_error = c.summary(), None
    except T.T212Error as e:  # e.g. key lacks the "account data" permission; positions/orders still work
        summary, summary_error = None, str(e)
    return jsonify(clean({"configured": True, "environment": T.ENVIRONMENT, "limits": R.status(),
                          "summary": summary, "summary_error": summary_error,
                          "positions": [{**pos, "symbol": T.position_symbol(pos)} for pos in c.positions()],
                          "orders": c.orders()}))


@app.post("/api/t212/order")
def t212_order():
    # JSON-only, so a page on another site can't submit orders without a CORS preflight (which we never allow).
    if not request.is_json:
        abort(415, "Send JSON")
    body = request.get_json()
    symbol = str(body.get("ticker", "")).strip().upper()
    try:
        qty = float(body.get("quantity"))
    except (TypeError, ValueError):
        abort(400, "quantity must be a number")
    c = T.client()
    ins = c.symbol_map().get(symbol)
    if ins is None:
        abort(404, f"{symbol} isn't tradable on your Trading 212 account")
    if body.get("type", "market") == "limit":
        limit_price = float(body.get("limit_price") or 0)
        order, verdict = R.place(c, ins["ticker"], qty, limit_price, symbol, order=lambda: c.limit_order(
            ins["ticker"], qty, limit_price, body.get("time_validity", "DAY")))
    else:
        price = R.last_price(symbol) if qty > 0 else 0.0  # sells only need the share count
        order, verdict = R.place(c, ins["ticker"], qty, price, symbol)
    return jsonify(clean({"environment": T.ENVIRONMENT, "order": order, "check": verdict}))


@app.get("/api/limits")
def limits_get():
    return jsonify(R.status())


@app.post("/api/limits")
def limits_post():
    _local_only()
    try:
        R.save_limits(_json_body())
    except ValueError as e:
        abort(400, str(e))
    return jsonify(R.status())


@app.delete("/api/t212/orders/<int:order_id>")
def t212_cancel(order_id: int):
    T.client().cancel_order(order_id)
    return jsonify({"cancelled": order_id})


@app.errorhandler(T.T212Error)
def _t212_error(e: T.T212Error):
    return jsonify({"error": str(e)}), e.status


@app.get("/api/report.pdf")
def report_pdf():
    from seasonality.reports.pdf import build_stock_report

    ticker = request.args.get("ticker", "").strip().upper()
    r, _ = _stock(ticker, int(request.args.get("years", 5)), False)
    with _pdf_lock:
        path = build_stock_report(r)
    return send_file(path, as_attachment=True, download_name=path.name)


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(415)
@app.errorhandler(422)
def _error(e):
    return jsonify({"error": e.description}), e.code


@app.errorhandler(Exception)
def _crash(e):
    if isinstance(e, HTTPException):
        return e
    app.logger.exception(e)
    return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


def lan_ip() -> str:
    """Best guess at this machine's address on the local network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packets are sent; this just picks the outbound interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def start_background() -> None:
    """Work the server does on its own between requests: the background analyst (seasonality/analyst), the intraday
    predictor, which locks each tracked stock's forecast before the open and scores it after the close, the trading
    agents (seasonality/agents), which each decide once per trading day, the news desk (seasonality/newsdesk), which
    has the local model read new stories, the reader of SEC filings (seasonality/filings), the daily analysis of big investors' filings (seasonality/sec/investors.py), and the notes from live TV, when turned on (seasonality/livenotes)."""
    from seasonality.agents import runner as AG
    from seasonality.analyst import runner as AN
    from seasonality.filings import runner as FR
    from seasonality.livenotes import runner as LR
    from seasonality.newsdesk import runner as ND
    from seasonality.predictor import tracker as PR
    from seasonality.sec import investors as IV
    AN.start()
    PR.start()
    AG.start()
    ND.start()
    FR.start()
    IV.start()
    LR.start()
    threading.Thread(target=_warm_up, name="warm-up", daemon=True).start()


def serve(host: str = "0.0.0.0", port: int = 8050) -> None:
    from waitress import serve as waitress_serve

    print(f"Dashboard running:\n  this computer:  http://localhost:{port}")
    if host == "0.0.0.0":
        print(f"  other devices:  http://{lan_ip()}:{port}  (same Wi-Fi/network)")
    print("Press Ctrl+C to stop.")
    start_background()
    waitress_serve(app, host=host, port=port, threads=8)
