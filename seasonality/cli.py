"""Command-line entry point."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import warnings

from seasonality.market import currency as CCY
from seasonality.market import universe as U
from seasonality.analysis.pipeline import analyze_stock, scan_group
from seasonality.reports.pdf import DISCLAIMER, build_scan_report, build_stock_report, summary_lines
from seasonality.analysis.strategy import STRATEGIES, plan


def _print_plan(r, strategy: str) -> None:
    p = plan(r, strategy)
    print(f"\n  {strategy.capitalize()} strategy: {p['verdict']}")
    for c in p["checks"]:
        mark = "+" if c["score"] > 0 else "-" if c["score"] < 0 else "·"
        print(f"    {mark} {c['label']}: {c['detail']}")
    if p["windows"]:
        print(f"    {p['windows_label']}: " +
              ", ".join(f"{w['date']:%b %d} ({w['avg_return']:+.1f}%)" for w in p["windows"]))


def _ask_strategy() -> str:
    answer = input("Strategy — (1) bullish: buy/hold, (2) bearish: trim/hedge/short [1]: ").strip().lower()
    return "bearish" if answer in ("2", "bearish", "bear") else "bullish"


def _print_stock(r, strategy: str) -> None:
    print(f"\n=== {r.company.name} ({r.company.ticker}) ===")
    for line in summary_lines(r):
        print(f"  • {line}")
    _print_plan(r, strategy)
    ccy = CCY.of(r.company.ticker)
    if r.outlooks:
        print("\n  Horizon   Expected   Target       10–90% range              P(up)  Signal")
        for o in r.outlooks:
            print(f"  {o.horizon:>3} days  {o.expected_pct:+6.1f}%   {CCY.fmt(o.target_price, ccy):>11}  "
                  f"{CCY.fmt(o.low_price, ccy):>11} – {CCY.fmt(o.high_price, ccy):>11}  {o.prob_up:4.0f}%  {o.signal}")
    print("\n  Month  Avg     Median  Up-years  View")
    for m, x in r.stats.iterrows():
        print(f"  {m:<5} {x['mean']:+6.1f}%  {x['median']:+6.1f}%  {x['win_rate']:5.0f}%    {x['view']}")
    if not r.backtest.empty:
        print("\n  Backtest: " + "; ".join(
            f"{x.horizon} direction right {x.direction_hit_rate:.0f}% (always-up {x.always_up_hit_rate:.0f}%)"
            for x in r.backtest.itertuples()))
    print(f"\n  {DISCLAIMER}")


def cmd_analyze(ticker: str | None, years: int, assume_yes: bool, backtest: bool, pdf: bool,
                strategy: str | None = None) -> int:
    query = ticker or input("Enter a stock ticker or company name: ")
    if assume_yes:
        company = U.lookup(query)
        if company is None:
            print(f"Couldn't find ticker '{query}'.")
            return 1
    else:
        company = U.confirm_ticker(query)
        if company is None:
            print("Cancelled.")
            return 1
    strategy = strategy or ("bullish" if assume_yes else _ask_strategy())
    print(f"Analyzing {company.name} ({company.ticker}); refreshing Mag 7 and related stocks...")
    try:
        result = analyze_stock(company, years, run_backtest=backtest)
    except ValueError as e:
        print(e)
        return 1
    _print_stock(result, strategy)
    if pdf:
        print(f"\nPDF report: {build_stock_report(result)}")
    return 0


def cmd_scan(group: str, years: int, pdf: bool) -> int:
    print(f"Scanning {group} ({len(U.group_tickers(group))} tickers)...")
    s = scan_group(group, years)
    if not s.peers.empty:
        print(s.peers[["name", "ytd", "this_month_avg", "next_month_avg", "best_month", "outlook_20d", "signal_20d"]]
              .sort_values("outlook_20d", ascending=False).round(1).to_string())
    if pdf:
        print(f"\nPDF report: {build_scan_report(s)}")
    return 0


TONES = {"good": "Favorable", "bad": "Unfavorable", "mixed": "Mixed"}


def cmd_picks_backtest(years: int, market: str = "us") -> int:
    from seasonality.strategies.picks import backtest

    print("Replaying both pick styles every 10 trading days over the last two years...")
    b = backtest(years, market=market)
    print(f"\n  {b['start']:%b %d %Y} – {b['end']:%b %d %Y}: {b['dates']} dates × {b['stocks']} stocks, "
          f"each held {b['hold_days']} trading days\n")
    print(f"  {'Picks':<36} {'Signals':>7}  {'Avg':>7}  {'Median':>7}  {'Rose':>5}  {'Worst':>7}")
    for name, s in [("Buy strength: favorable", b["styles"]["strength"]), ("Buy the dip: favorable", b["styles"]["dip"]),
                    ("Every stock, every date (baseline)", b["all"])]:
        if not s["signals"]:
            print(f"  {name:<36} {0:>7}")
            continue
        print(f"  {name:<36} {s['signals']:>7}  {s['avg_return']:+6.2f}%  {s['median_return']:+6.2f}%  "
              f"{s['win_rate']:4.0f}%  {s['worst']:+6.1f}%")
    print("\n  Signals overlap and today's large caps flatter every row (survivorship); small differences are noise.")
    print(f"  {DISCLAIMER}")
    return 0


def cmd_picks(years: int, extra: list[str], buy: bool, budget: float, assume_yes: bool, style: str = "strength",
              market: str = "us") -> int:
    from seasonality.broker import trading212 as T
    from seasonality.strategies.picks import buy_favorable, ranked, stock_picks

    label = "buying the dip" if style == "dip" else "the Bullish plan"
    print(f"Scoring stocks for {label}" + (" (filtered to Trading 212 instruments)..." if T.configured() else
                                          " (Trading 212 not configured, so no availability filter)..."))
    r = stock_picks(years, extra, market)
    picks = ranked(r, style)
    if r.t212["error"]:
        print(f"Trading 212: {r.t212['error']}")
    print(f"\n  {'#':>2}  {'Ticker':<7} {'Verdict':<12} Score  20d exp  P(up)  {'Trend':<11} Off 3m  RSI  Best entry  Held")
    for i, p in enumerate(picks, 1):
        entry = f"{p['best_entry']:%b %d}" if p["best_entry"] is not None else "–"
        print(f"  {i:>2}  {p['ticker']:<7} {TONES[p['tone']]:<12} "
              f"{p['score']:+5.1f}  {p['expected_20d']:+6.1f}%  {p['prob_up_20d']:4.0f}%  {p['trend']:<11} "
              f"{p['off_3m_high']:+5.1f}%  {p['rsi14']:3.0f}  {entry:<10}  {p['held'] or ''}")
    if style == "dip":
        print("\n  Favorable dip = above the 200-day average, 5–20% below the 3-month high, and RSI or seasonality agrees.")
    if r.t212["skipped"]:
        print(f"\n  Not on Trading 212 (skipped): {', '.join(r.t212['skipped'])}")
    if buy:
        if not T.configured():
            print("\nSet T212_API_KEY and T212_API_SECRET (Practice-mode key) to place paper orders.")
            return 1
        targets = [p for p in picks if p["tone"] == "good" and not p["held"] and p["t212_ticker"]][:5]
        if not targets:
            print("\nNo favorable picks that you don't already hold.")
            return 0
        print("\nPaper orders (Trading 212 Practice account):")
        for p in targets:
            print(f"  BUY {T.shares_for(budget, CCY.major(p['price'], p['currency']))} {p['ticker']} (~{'£' if p['currency'] in CCY.PENCE else '$'}{budget:,.0f})")
        if not assume_yes and input("Place these paper market orders? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 0
        for o in buy_favorable(r, budget, style=style):
            print(f"  {o['ticker']}: " + (f"order {o['order_id']} placed" if not o["error"] else o["error"]))
    print(f"\n  {DISCLAIMER}")
    return 0


def cmd_hedge(budget: float, n: int, buy: bool, sell_due: bool, assume_yes: bool, execute: bool = False) -> int:
    from seasonality.strategies import hedge as H
    from seasonality.broker import trading212 as T

    if execute:
        if not T.configured():
            print("Set T212_API_KEY and T212_API_SECRET (Practice-mode key) to place paper orders.")
            return 1
        r = H.hedge_plan(budget, n)
        due = [t["t212_ticker"] for t in H.open_trades(T.client().positions()) if t["due"] and t["filled"]]
        buys = [p["t212"]["ticker"] for p in r.picks if p["t212"] and not p["t212"].get("unquoted")]
        print(f"Market filter: {'RISK ON' if r.market['risk_on'] else 'RISK OFF (no new buys)'}")
        print(f"  sell (due): {', '.join(due) or 'nothing'}\n  buy: {', '.join(buys) or 'nothing'}")
        if not due and not buys:
            print("Nothing to do.")
            return 0
        if not assume_yes and input("Execute in your PAPER account? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 0
        out = H.execute(r)
        for x in out["sold"]:
            print(f"  SELL {x['ticker']}: " + (x["error"] or f"sold {x['quantity']}"))
        for x in out["bought"]:
            print(f"  BUY  {x['ticker']}: " + (x["error"] or f"bought {x['quantity']}; sell next trading day"))
        for x in out["skipped"]:
            print(f"  skip {x['ticker'] or ''}: {x['reason']}")
        return 0

    if sell_due:
        if not T.configured():
            print("Set T212_API_KEY and T212_API_SECRET (Practice-mode key) to place paper orders.")
            return 1
        due = [t for t in H.open_trades(T.client().positions()) if t["due"] and t["filled"]]
        if not due:
            print("No overnight positions are due to sell.")
            return 0
        print("Due to sell (bought on an earlier day): " + ", ".join(t["t212_ticker"] for t in due))
        if not assume_yes and input("Sell them at market in your PAPER account? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 0
        for o in H.sell_due():
            print(f"  {o['ticker']}: " + (o["error"] or f"sold {o['quantity']}"))
        return 0

    r = H.hedge_plan(budget, n)
    m, s = r.market, r.backtest["summary"]
    print(f"Leveraged ETFs as of {r.as_of:%a %b %d}{' (live)' if r.partial_day else ' close'} · {r.clock['now_et']}")
    print(f"Market filter: {'RISK ON' if m['risk_on'] else 'RISK OFF'}  "
          f"(QQQ {m['qqq']:.2f} vs 50d {m['qqq_ma50']:.2f}, VIX {m['vix']:.1f} < {m['vix_max']:.0f})")
    for w in r.warnings:
        print(f"  {w}")
    if not r.picks:
        print("\nNo trade tonight." + (f" Would pick {', '.join(m['would_pick'])} if the filter were on."
                                       if not m["risk_on"] and m["would_pick"] else ""))
    for p in r.picks:
        print(f"\n  {p['etf']} ({p['leverage']}x {p['name']})  heat {p['heat']:.0f}  today {p['ret1']:+.1f}%  "
              f"5d {p['ret5']:+.1f}%  vol {p['rvol']:.1f}x")
        print(f"    buy {p['shares']} @ ${p['price']:.2f} (${p['alloc']:,.0f})  stop ${p['stop']:.2f} (-{p['stop_pct']:.1f}%)  "
              f"target ${p['target']:.2f} (+{p['target_pct']:.1f}%)  sell by {m['next_day']:%a %b %d} close")
        e = p["t212"]
        if e and not e.get("unquoted"):
            print(f"    Trading 212: {e['quantity']} x {e['name']} ({e['ticker']}) @ {e['price']:.3f} {e['currency']}")
    print(f"\nBacktest, last {s['days_tested']} days at ${budget:,.0f}/night: P/L ${s['total_pnl']:+,.0f} "
          f"(buy {s['baseline']} every night: ${s['baseline_total_pnl']:+,.0f}), {s['days_traded']} nights traded, "
          f"{s['day_win_rate']:.0f}% winning, max drawdown ${s['max_drawdown']:,.0f}")
    if buy and r.picks:
        if not T.configured():
            print("\nSet T212_API_KEY and T212_API_SECRET (Practice-mode key) to place paper orders.")
            return 1
        orders = [p for p in r.picks if p["t212"] and not p["t212"].get("unquoted") and p["t212"]["quantity"] > 0]
        if not orders:
            print("\nNone of tonight's picks has a Trading 212 ETP to buy.")
            return 0
        if not r.clock["overlap"]:
            print(f"\nNote: it's {r.clock['now_uk']}. London ETPs track live US prices only 14:30–16:30 UK.")
        if not assume_yes and input("Place these paper market buys? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 0
        for p in orders:
            e = p["t212"]
            try:
                out = H.place_buy(e["ticker"], e["quantity"], p["etf"], e["price"], e["stop_pct"], e["target_pct"])
                print(f"  {e['ticker']}: bought {out['trade']['quantity']}; sell it next trading day "
                      f"(main.py overnight --sell-due)")
            except T.T212Error as err:
                print(f"  {e['ticker']}: {err}")
    print(f"\n  {DISCLAIMER}")
    return 0


def cmd_paper_check() -> int:
    """Check the Trading 212 Practice key against each endpoint the app uses, without placing orders."""
    from seasonality.broker import trading212 as T

    key, secret = os.environ.get("T212_API_KEY"), os.environ.get("T212_API_SECRET")
    print(f"T212_API_KEY:    {'set (' + str(len(key.strip())) + ' chars)' if key else 'NOT SET'}")
    print(f"T212_API_SECRET: {'set (' + str(len(secret.strip())) + ' chars)' if secret else 'NOT SET (legacy key-only auth)'}")
    print(f"Server:          {T.DEMO_URL} (Practice / paper)")
    if not key:
        print("\nAdd T212_API_KEY=... and T212_API_SECRET=... to stock_seasonality/.env (or export them).")
        return 1
    c = T.Trading212()
    ok = True
    for label, fn in (("Account summary", c.summary), ("Positions", c.positions), ("Pending orders", c.orders),
                      ("Instrument list", c.instruments)):
        try:
            n = fn()
            print(f"  ✓ {label}" + (f" ({len(n)} items)" if isinstance(n, list) else ""))
        except T.T212Error as e:
            ok = False
            print(f"  ✗ {label}: {e}")
    print("\nAll good. Restart `main.py serve` to pick up the key." if ok else "")
    return 0 if ok else 1


def cmd_filings(symbols: list[str]) -> int:
    """The last year of SEC filings for these stocks (or everything you follow), into cache/filings.db."""
    from seasonality.filings import runner
    from seasonality.sec import edgar as SD
    if not SD.contact():
        print(SD.NO_CONTACT)
        return 1
    lib = runner.Library()
    start, done = time.time(), 0
    try:
        for s in symbols:
            if not (got := lib.want(s))["status"] == "ok":
                print(f"  {got['note']}")
        wanted = symbols or lib.following()
        print(f"Asking SEC what {len(wanted)} {'stock has' if len(wanted) == 1 else 'stocks have'} filed in the last year...")
        lib.update(wanted)
        n = lib.store.counts()
        todo = n["waiting"] + n["later"]
        print(f"{n['stored']} filings stored, {todo} to read. Ctrl+C stops; the rest are kept for next time.")
        while f := lib.read_next():
            done += 1
            if done % 25 == 0 or done == todo:
                left = max(0, todo - done)
                print(f"\r  {done} read, {left} left, about {left * (time.time() - start) / done / 60:.0f} min   (last: {f['form']} filed {f['filed']})      ", end="", flush=True)
    except KeyboardInterrupt:
        print("\nStopped. Run it again, or leave the dashboard running, to read the rest.")
        return 130
    except runner.Offline as e:
        print(f"\n{e}\nWhat was read is saved. Try again in a few minutes.")
        return 1
    n = lib.store.counts()
    print(f"\nDone: {n['stored']} filings stored in {lib.store.path}" + (f", {n['unread']} without readable text" if n["unread"] else ""))
    return 0


def cmd_news(per_stock: int, read: bool = True) -> int:
    """The last 7 days of news for the Today page's stocks (Markets and Your stocks), into the news desk's store."""
    from seasonality.newsdesk import llm, runner
    desk, symbols = runner.Desk(), runner.on_panel()
    print(f"Fetching the last {runner.SEARCH_DAYS} days of news for {len(symbols)} markets and stocks...")
    got = desk.fetch_week(symbols, per_stock)
    if not any(s["found"] for s in got["stocks"]):
        print("Yahoo Finance gave no stories. Check the connection and try again in a few minutes.")
        return 1
    print(f"\n  {'':<10}{'found':>6}{'picked':>8}")
    for s in got["stocks"]:
        print(f"  {s['symbol']:<10}{s['found']:>6}{s['picked']:>8}" + (f"   Yahoo only goes back {s['reach']:.1f} days" if s["reach"] else ""))
    waiting = desk.store.counts(symbols, runner.SEARCH_DAYS)["waiting"]
    print(f"\n{got['new']} new stories saved, {waiting} to read.")
    if not waiting or not read:
        if waiting:
            print("The dashboard reads them while it runs.")
        return 0
    if not llm.status()["ok"]:
        print(f"{llm.status()['note']}\nThe stories are saved. The dashboard reads them once the model is there, or run this again.")
        return 1
    print(f"Reading them with {llm.model()}. Ctrl+C stops; the rest are kept for next time.")
    start, done = time.time(), 0
    try:
        while True:
            try:
                if not desk.read_next():
                    break
            except llm.LLMError as e:
                if e.down:
                    print(f"\n{e}. The rest are kept for next time.")
                    return 1
                continue        # that story is tried again, up to 3 times
            done += 1
            left = desk.store.counts(symbols, runner.SEARCH_DAYS)["waiting"]
            pace = (time.time() - start) / done
            print(f"\r  {done} read, {left} left, about {max(1, round(left * pace / 60))} min   ", end="", flush=True)
    except KeyboardInterrupt:
        print("\nStopped. The rest are kept for next time.")
        return 0
    n = desk.store.counts(symbols, runner.SEARCH_DAYS)
    print(f"\nDone. In the last {runner.SEARCH_DAYS} days: {n['kept']} worth knowing, {n['skipped']} set aside.")
    return 0


def cmd_universe() -> int:
    for label, group in (("Mag 7", U.MAG7), ("Private equity", U.PRIVATE_EQUITY), ("Mega caps", U.MEGA_CAP), ("UK (London)", U.UK),
                         ("Commodities", U.COMMODITIES), ("Benchmarks", U.BENCHMARKS)):
        print(f"\n{label}:")
        for t, (name, sector) in group.items():
            print(f"  {t:<7} {name:<30} {sector}")
    return 0


def interactive(years: int) -> int:
    while True:
        print("\n1) Analyze a stock\n2) Scan Mag 7\n3) Scan private-equity firms\n4) Scan mega caps\n"
              "5) Scan everything\n6) Show ticker universe\n7) Start browser dashboard\n8) Stock picks\n"
              "9) Scan commodities\n10) Fetch the week's news\nq) Quit")
        choice = input("> ").strip().lower()
        if choice == "1":
            cmd_analyze(None, years, False, True, True)
        elif choice in ("2", "3", "4", "5", "9"):
            cmd_scan({"2": "mag7", "3": "pe", "4": "mega", "5": "all", "9": "commodities"}[choice], years, True)
        elif choice == "6":
            cmd_universe()
        elif choice == "7":
            from seasonality.web.app import serve
            serve()
        elif choice == "8":
            cmd_picks(years, [], False, 1000, False)
        elif choice == "10":
            cmd_news(14)
        elif choice in ("q", "quit", "exit"):
            return 0


def cmd_agents_backtest(days: int, decisions: int, cash: float, assume_yes: bool) -> int:
    from seasonality.agents import backtest as BT
    calls = 3 * decisions
    print(f"Replays the last {days} trading days with ${cash:,.0f} per agent. Claude is asked up to {calls + BT.SPARE_CALLS} times.")
    if not assume_yes and input("Go ahead? [y/N] ").strip().lower() not in ("y", "yes"):
        return 0
    out = BT.run(days, decisions, cash, say=print)
    print(f"\n{out['first']} to {out['last']}, {out['calls']} Claude requests")
    print(f"{'Agent':28}{'Value':>12}{'Gain':>11}{'Return':>9}{'Trades':>8}")
    for name, value, n in BT.table(out):
        print(f"{name:28}{value:>12,.2f}{value - cash:>+11,.2f}{(value / cash - 1) * 100:>+8.2f}%{n:>8}")
    return 0


def main(argv: list[str] | None = None) -> int:
    from seasonality.config.settings import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description="Stock seasonality, outlook and timing reports.")
    parser.add_argument("--years", type=int, default=5, help="years of history (default 5)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd")
    a = sub.add_parser("analyze", help="analyze one stock and build a PDF")
    a.add_argument("ticker", nargs="?", help="ticker or company name (prompted if omitted)")
    a.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt")
    a.add_argument("--no-backtest", action="store_true", help="skip the walk-forward backtest (faster)")
    a.add_argument("--no-pdf", action="store_true")
    a.add_argument("--strategy", choices=STRATEGIES, help="bullish (buy/hold) or bearish (trim/hedge/short)")
    s = sub.add_parser("scan", help="seasonality scan of a ticker group")
    s.add_argument("--group", choices=[*U.GROUPS, "all"], default="mag7")
    s.add_argument("--no-pdf", action="store_true")
    k = sub.add_parser("picks", help="rank stocks favorable to buy now; optionally paper-buy them on Trading 212")
    k.add_argument("--extra", nargs="*", default=[], help="extra tickers to include")
    k.add_argument("--buy", action="store_true", help="place paper market buys for the top 5 favorable picks")
    k.add_argument("--budget", type=float, default=1000, help="$ (or £ for UK stocks) per paper buy (default 1000)")
    k.add_argument("--market", choices=["us", "uk"], default="us", help="which stocks to rank (default us)")
    k.add_argument("-y", "--yes", action="store_true", help="don't ask before placing paper orders")
    k.add_argument("--dip", action="store_true", help="buy the dip: pullbacks in long-term uptrends, not rising stocks")
    k.add_argument("--backtest", action="store_true", help="compare both styles over the last two years")
    h = sub.add_parser("overnight", aliases=["hedge"], help="one-night leveraged ETF trades on the hottest names")
    h.add_argument("--budget", type=float, default=1000, help="$ to spread across tonight's picks (default 1000)")
    h.add_argument("--picks", type=int, default=2, choices=[1, 2, 3], help="how many ETFs to split it across")
    h.add_argument("--buy", action="store_true", help="paper-buy tonight's picks on Trading 212 (asks first)")
    h.add_argument("--sell-due", action="store_true", help="paper-sell overnight positions bought on an earlier day")
    h.add_argument("--execute", action="store_true", help="sell what's due, then paper-buy tonight's picks")
    h.add_argument("-y", "--yes", action="store_true", help="don't ask before placing paper orders")
    b = sub.add_parser("agents-backtest", help="replay the trading agents over recent days (asks Claude a few times)")
    b.add_argument("--days", type=int, default=30, choices=range(5, 61), metavar="5-60", help="trading days (default 30)")
    b.add_argument("--decisions", type=int, default=6, choices=range(1, 13), metavar="1-12",
                   help="times each of the three Claude agents decides, evenly spread (default 6)")
    b.add_argument("--cash", type=float, default=10_000, help="virtual $ per agent (default 10000)")
    b.add_argument("-y", "--yes", action="store_true", help="don't ask before spending Claude requests")
    sub.add_parser("paper-check", help="test the Trading 212 Practice API key (no orders placed)")
    sub.add_parser("universe", help="list built-in tickers")
    n = sub.add_parser("news", help="fetch the last 7 days of news for the Today page's markets and your stocks")
    n.add_argument("--per-stock", type=int, default=14, choices=range(1, 101), metavar="1-100",
                   help="stories the model reads per stock, spread over the week (default 14)")
    n.add_argument("--no-read", action="store_true", help="only download; the dashboard reads them while it runs")
    fi = sub.add_parser("filings", help="read the last year of SEC filings for your stocks into the database the News page answers from")
    fi.add_argument("tickers", nargs="*", metavar="TICKER", help="only these (default: your stocks and those searched lately)")
    w = sub.add_parser("serve", help="start the browser dashboard")
    w.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = reachable on your local network (default); "
                                                       "127.0.0.1 = this computer only")
    w.add_argument("--port", type=int, default=8050)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # 404s for non-symbols are expected during lookup
    warnings.filterwarnings("ignore", category=FutureWarning)
    if args.cmd == "analyze":
        return cmd_analyze(args.ticker, args.years, args.yes, not args.no_backtest, not args.no_pdf, args.strategy)
    if args.cmd == "scan":
        return cmd_scan(args.group, args.years, not args.no_pdf)
    if args.cmd == "picks":
        if args.backtest:
            return cmd_picks_backtest(args.years, args.market)
        return cmd_picks(args.years, [x.upper() for x in args.extra], args.buy, args.budget, args.yes,
                         "dip" if args.dip else "strength", args.market)
    if args.cmd in ("overnight", "hedge"):
        return cmd_hedge(args.budget, args.picks, args.buy, args.sell_due, args.yes, args.execute)
    if args.cmd == "agents-backtest":
        return cmd_agents_backtest(args.days, args.decisions, args.cash, args.yes)
    if args.cmd == "paper-check":
        return cmd_paper_check()
    if args.cmd == "news":
        return cmd_news(args.per_stock, not args.no_read)
    if args.cmd == "filings":
        return cmd_filings([x.upper() for x in args.tickers])
    if args.cmd == "universe":
        return cmd_universe()
    if args.cmd == "serve":
        from seasonality.web.app import serve
        serve(args.host, args.port)
        return 0
    return interactive(args.years)


if __name__ == "__main__":
    sys.exit(main())
