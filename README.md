# Stock Seasonality

Analyzes how each month has looked for a stock over the past 5 years, compares bull and bear years,
gives a 10/20/30 trading-day outlook, and writes a PDF showing when to invest. Prices come from
Yahoo Finance (`yfinance`). CPI, rates, unemployment and the yield curve come from FRED.

> Educational tool, not investment advice. Five years gives only five samples per calendar month, and the
> backtest in each report shows how often the outlook was actually right.

## Install the Mac app (no coding needed)

1. Open **Stock-Seasonality-<version>-arm64.dmg** and drag **Stock Seasonality** into **Applications**.
2. Open it from Applications. The first time, macOS says it can't check the app for malware, because it isn't from
   the App Store. Click **Done**, then go to **System Settings → Privacy & Security**, scroll down, and click
   **Open Anyway** next to "Stock Seasonality". (On macOS 14 and earlier you can instead right-click the app → **Open**.)
3. A chart icon appears in the menu bar and the dashboard opens in your browser. That's it.

The menu-bar icon has everything else:

| Menu item | What it does |
|---|---|
| Open Dashboard | the full dashboard in your browser (http://127.0.0.1:8060) |
| Open Compact Panel | the widget's panel in a browser tab |
| Settings (API keys)… | paste optional keys: Claude ("Ask Claude"), FRED (CPI dates), Trading 212 Practice (paper trading) |
| Open Reports Folder | PDFs you downloaded, in Documents → Stock Seasonality Reports |
| Show Desktop Widget | the widget on your desktop, behind your windows (on by default; ⌘W in the menu toggles it) |
| Keep Widget Above Windows | float it over your windows instead |
| Reload Desktop Widget | reload its page |
| Use the Übersicht Widget Instead… | the older widget, run by the free Übersicht app |
| Start at Login | start the app when you log in |
| Show Log | the app's log, for troubleshooting |

The app only listens on this Mac, not your network. Its data (price cache, your saved picks, paper-trade journal, API
keys) is in `~/Library/Application Support/Stock Seasonality/`. To uninstall, quit it from the menu bar, turn off
**Start at Login** first if you turned it on, drag the app to the Trash, and delete that folder.

The app needs an Apple Silicon Mac (M1 or later) with macOS 14 Sonoma or newer. For an Intel Mac, build it on an Intel Mac (see below).

### Building the app

```bash
macos/build_app.sh     # → dist/Stock Seasonality.app and dist/Stock-Seasonality-<version>-<arch>.dmg
```

It installs the `app` dependency group (PyInstaller, rumps), draws the icons, bundles Python and every dependency into
the app, signs it and makes the disk image. Share the `.dmg`. The menu-bar code is `seasonality/desktop.py`; to run it
from source: `uv run --group app python -m seasonality.desktop`.

By default the app is ad-hoc signed, so everyone who installs it has to click **Open Anyway** once (step 2). To skip that,
sign and notarize it with an Apple Developer ID ($99/year Apple Developer Program):

```bash
xcrun notarytool store-credentials notary --apple-id you@example.com --team-id TEAMID   # once
SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" NOTARY_PROFILE=notary macos/build_app.sh
```

If you use `macos/install.sh` (below), its login server already uses port 8060, and the app uses that server instead
of starting its own. Run `macos/uninstall.sh` first if you want the app to run its own copy.

## Setup (from source)

```bash
cd stock_seasonality
uv sync                          # creates .venv (Python 3.10+) and installs dependencies from uv.lock
```

API keys can go in the dashboard's **⚙ Settings** page (saved to `.env`; only editable from this computer), or in the
shell. Optional: `export FRED_API_KEY=...` ([free key](https://fred.stlouisfed.org/docs/api/api_key.html)) adds CPI
*release dates* to the event study and the upcoming-dates list. Without it, the CPI numbers are still used.

## Browser dashboard

```bash
uv run main.py serve                 # http://localhost:8050 and http://<your-LAN-IP>:8050
uv run main.py serve --port 9000
uv run main.py serve --host 127.0.0.1   # this computer only
```

The server prints the address to open on your phone or another computer (same Wi-Fi). The first time,
macOS may ask whether Python should accept incoming connections; click **Allow**. If you missed the
prompt, go to System Settings → Network → Firewall → Options and allow `python3.13`.

The dashboard follows the same flow as the terminal: type a ticker or company name, confirm the match
(or pick from the alternatives), choose a **Bullish** (buy/hold) or **Bearish** (trim/hedge/short) strategy,
and analyze. The strategy decides the plan card:

- **Bullish:** best entry dates, favorable months, upside (90th percentile) and a risk level (10th percentile).
- **Bearish:** weakest stretches ahead, the months that usually fall, downside targets, and the price where the
  bearish case fails.

Tabs cover the outlook, seasonality heatmap, year-over-year view, macro and events, peers and the backtest.
**Scan groups** shows heatmaps for Mag 7, private equity, mega caps, commodities (oil, gas, gold, silver,
platinum, palladium, copper, grains, coffee via Yahoo front-month futures) or all of them. Results are kept for 15
minutes, so switching strategy or tabs is instant. **↻ Refresh** downloads fresh data, and **PDF** still produces
the PDF report. Links like `http://<ip>:8050/#NVDA` open straight to a stock.

There is no login, so anyone on your network can open it. Only run it on networks you trust.

## Stock picks + Trading 212 paper trading

The **Stock picks** tab (and `main.py picks`) ranks ~60 US large caps (the built-in groups, the extra names in
`PICK_EXTRAS` in `seasonality/market/universe.py`, any tickers you add, and your paper holdings). It keeps only stocks you can trade on
Trading 212 and scores each one with the same four checks as the Bullish plan: 20-day outlook, trend, this month's
seasonality and RSI. A score of 2 or more is **Favorable**, the same rule the plan card uses. Each row shows the 20-day
expected move, chance of a gain, target, risk level and the best entry date in the next 45 days.

**Two styles** (the switch at the top of the tab; the terminal uses `picks --dip`):

- **▲ Buy strength** (default): the checks above. It favors stocks that are already rising.
- **↘ Buy the dip:** a pullback inside a long-term uptrend. Each stock is scored on
  - long-term trend: above its 200-day average +1, below −1 (a falling stock, not a dip)
  - pullback from its 3-month high: 5–20% +1, 3–5% +0.5, over 20% −0.5
  - RSI: 30 or below +1, 40 or below +0.5, 70 or above −0.5
  - this month's seasonality: ±1

  It's **Favorable** when the stock is above its 200-day average, down at least 5% (and no more than 20%), and scores
  2.5 or more, so RSI or seasonality has to agree. Anything below its 200-day average is Unfavorable.

  **Fundamentals check (SEC):** a dip is only worth buying if the business isn't breaking. For each dip that passes the
  price checks, and for every stock you search, the app reads the company's latest 10-Q/10-K numbers and 8-K filings from
  SEC EDGAR (code adapted from the trader-skill pack's *analyst* and *news* skills, in `seasonality/sec/`):
  - an 8-K red flag in the last 120 days (item 1.03 bankruptcy, 1.05 cybersecurity incident, 2.06 impairment, 3.01
    delisting notice, 4.02 restatement) makes it Unfavorable
  - operating margin down more than 5 points on a year ago, or revenue and EPS both shrinking: −1, and Favorable drops to Mixed
  - revenue growing: +0.5

  SEC asks every program to send a name and email with its requests: enter yours once under ⚙ **Settings → SEC contact**.
  Without it the check says "not checked" and the dip verdict uses prices alone. ETFs, currencies and futures are skipped.

The table, the verdicts, the search result and *Paper buy top N* all follow the chosen style. **Compare styles
(backtest)** (or `picks --backtest`) re-scores every stock every 10 trading days over the last two years, using only
data known on each date. It then shows how the Favorable picks of each style did over the next 20 trading days, against
simply holding every stock. The signals overlap and the list is today's large caps, so treat small differences as noise.
The desktop widget's Picks tab has the same style switch and *Compare styles*.

**Search a stock** (the box under *Find picks*) takes a ticker or company name and scores just that stock with the same
checks, in a few seconds. It also takes currencies and commodities in plain words: `GBP to INR`, `gbpinr` or `GBP/INR`
(→ `GBPINR=X`), `gold` (→ `GC=F`), `silver`, `oil`, `brent`, `natural gas`, `copper`, `bitcoin`, or any Yahoo symbol. It tells you whether it's Favorable to buy now, why (each check), and where it would rank in the
current picks. **Add to my list** saves it (up to 20 tickers) in `cache/my_picks.json`, so the dashboard and the desktop
widget share one list: it's included, marked ★, every time the picks are ranked. Remove it with the × on its chip.
The widget's **Picks** tab has the same search box. The result shows under *Search result · not saved yet* with its
verdict (click it for the checks); **＋** saves it under *Your stocks*, and **×** on a saved stock removes it. The widget
remembers your last search, and your saved stocks show as soon as it opens.

**Only paper trading is supported.** The client in `seasonality/broker/trading212.py` only knows the demo server
(`https://demo.trading212.com/api/v0`), and the live URL isn't in the code.

1. In the Trading 212 app, switch to **Practice** mode, open Settings → API (Beta) and generate a key with the
   account, portfolio, orders and metadata permissions.
2. Before starting the dashboard, run:

   ```bash
   export T212_API_KEY=...
   export T212_API_SECRET=...
   uv run main.py paper-check   # tests the key on each endpoint, places no orders
   uv run main.py serve
   ```

With a key set, the tab shows your paper cash, positions (each with what the analysis says about it now), and pending
orders. **Paper buy** places a market order for *budget ÷ price* shares, rounded down to 0.01. **Paper buy top N** buys
the five best favorable picks you don't already hold. **Sell all** and **Cancel** work on positions and orders, and every
order asks you to confirm first (in the widget: click once to arm the button, again within 6 seconds to send).

**Order limits** (rules adapted from the trader-skill pack's *risk* skill) check every buy from the dashboard, the widget,
`picks --buy` and the Overnight strategy before it reaches Trading 212, and block it with the reason if it breaks one.
Set them in ⚙ **Settings → Trading limits** (saved in `limits.json`):

| Limit | Default |
|---|---|
| Largest single buy (account currency) | 2,500 |
| Largest position after the buy | 25% of the account |
| Cash to keep after every buy | 10% of the account |
| Buys per day (New York trading day) | 20 |
| One buy of the same stock per day | on |
| Never buy these tickers | none |

Prices are converted to the account currency (pence for London ETPs). Pending orders count as filled, so queuing several
orders can't get round the limits. Sells are never blocked, so you can always get out, and selling more than you hold
(going short) is refused. The account card shows the limits and how many buys are left today. Orders placed while the US market is closed are queued for the open. Without a key,
picks still work, but they aren't filtered by Trading 212 availability and orders are disabled.

```bash
uv run main.py picks                          # ranked table
uv run main.py picks --extra SHOP ASML        # include more tickers
uv run main.py picks --buy --budget 500       # paper-buy the top 5 favorable picks (asks first)
```

The order endpoints only accept JSON, so other websites can't submit orders through your browser. Anyone on your
network who can open the dashboard can still place *paper* orders, so use `--host 127.0.0.1` on networks you don't trust.
The instrument list is cached in `cache/t212_instruments.json` for a day, because Trading 212 only allows that call
once every 50 seconds.

## Investors: copy a fund (13F)

The **Investors** tab (and the widget's Investors tab) uses the trader-skill pack's *copycat* reader. Search a fund or a
person (Berkshire, Buffett, Pershing Square, Ackman, Bridgewater, ARK, Scion…). Famous names come from a bundled list,
and anything else is searched on SEC EDGAR. Pick the filer to see its latest **13F-HR**:
- the US-listed stocks it held at the end of the last quarter, as a share of the filing, with share classes combined
- what's New, Sold out, Added and Trimmed since the quarter before

**Score with my picks rules** runs the top 30 through both pick styles. Click a holding to check it, or add it to your list.

A 13F is up to 45 days late and only covers US long positions (no shorts, cash or foreign shares). When a fund switches
to 13F-NT notices (another manager reports for it, as Pershing Square did in 2026), the page says the portfolio is out
of date. Needs your SEC contact in Settings.

## News

The **News** tab takes any stock, currency or commodity (same search as the picks). It shows Yahoo Finance headlines and,
for companies, their 8-K filings from the last 120 days, with red flags marked and the revenue/EPS trend. The widget's
News tab shows headlines for every stock on its other tabs, filterable by tab or ticker, and has the same search box.

**Read ▾** under a headline (dashboard and widget, including the widget's detail panel) expands it in place with the
story's opening 300–400 words, cut at a sentence end, and a link to continue at the source. The app fetches the page
once, like an ordinary browser visit, and keeps the text for 6 hours (`seasonality/market/articles.py`). It reads the
article from the page's schema.org data, else its `<article>` paragraphs, else the largest block of paragraphs, and drops
menus, footers and newsletter or affiliate boilerplate. Paywalled pages and sites that refuse automated requests are not
worked around: those show "Only a teaser is public" or the site's refusal, plus the link. Only public web addresses are
fetched, so the server can't be used to reach this Mac or your network.

## Hot stocks: where today's volume is going

The **Hot stocks** tab watches the whole US market, not just the Overnight tab's 21 ETFs. It merges Yahoo's most-active,
top-gainer and top-loser lists (about 200 stocks), keeps names with at least a $2B market cap and a $5 share price, and
ranks them by:

- **volume vs normal:** today's volume against its 3-month average, scaled up for the time of day while the market is open
- **dollar volume:** shares traded × price
- **move:** the size of today's change, up or down

**Hot** means at least 1.5× normal volume and a 2%+ move. Each row also shows:

- the leveraged ETF the Overnight tab trades on that stock, if there is one, and whether it's hot there tonight
- a nearby earnings date, when that's the likely reason for the move
- whether it's tradable on Trading 212

You can filter to gainers, losers, hot only or Trading 212 only, and click a row to analyze the stock. The list refreshes
every minute during US hours. The code is in `seasonality/market/activity.py`.

## Overnight: one-night leveraged ETF trades

The **Overnight** tab (and `main.py overnight`) puts a fixed budget (default $1000) into the day's hottest leveraged ETFs and
sells the next trading day. A position is never held longer than one night.

**What it scans:** 21 US leveraged ETFs. Single stocks at 2x: NVDL, TSLL, MSTU, CONL, AMDL, PLTU, AAPU, MSFU, AMZU,
GGLL, METU, AVGX, MUU, NFXL. Indexes and sectors at 3x: TQQQ, UPRO, SOXL, TECL, TNA, FAS, LABU. The list is in
`UNIVERSE` in `seasonality/strategies/hedge.py`.

**How it picks:**

- **Heat** is the average rank of today's move, the 5-day move and volume against its 20-day average.
- **Hot** means it passes every check:
  - above its 20-day average and up today
  - volume at or above normal
  - not already up more than 2.5× its usual daily swing (big spikes often give back overnight)
  - at least $10M traded a day
  - no earnings for the underlying before the exit
- **Market filter:** it only trades when QQQ is above its 50-day average and VIX is under 25. Otherwise it says to stay
  in cash and shows what it would have bought.

The budget is split across the top 1–3 picks (default 2). During market hours it uses live prices and scales today's
volume up for the time of day.

**The exit:** set at buy time and applied the next trading day.

- Stop at 1× the 20-day daily swing below entry.
- Target at 1.5× above entry.
- If neither is hit, sell at the next close.

**Backtest:** the same rule is replayed over the last 250 trading days with $1000 a night, using only data known on each
day. Each round trip is charged 0.1% per side. When a daily bar touches both the stop and the target, it counts the stop.
The result is compared with simply holding TQQQ every night, and each ETF in the watchlist shows its own past-year record.

**Trading 212:** UK/EU Trading 212 accounts can't buy US leveraged ETFs. Each pick is therefore mapped to the London-listed
leveraged ETP on the same underlying, for example NVDL → Leverage Shares 2x NVIDIA (`NVD2`) or PLTU → GraniteShares 3x Long
Palantir (`3LPA`). It prefers USD lines and the same leverage. When the ETP has more leverage (3x vs 2x), the stop and
target are scaled up to match. Order size comes from the ETP's latest London price on Yahoo.

London ETPs trade 08:00–16:30 UK. Only during 14:30–16:30 UK, while New York is also open, do they track live US prices.
Buy in that window and sell in the same window the next day. The backtest is measured on the US ETFs, so London fills
(wider spreads, a different leverage on some names) will differ.

**Paper orders only:**

- **Paper buy** places a market order in your Practice account and records it in `cache/hedge_trades.json`.
- **Open overnight trades** lists those positions with live P/L, flags a stop or target hit, and marks anything bought on
  an earlier day as **Sell today**.
- **Sell** and **Sell N due** close them at market.
- **▶ Execute strategy** runs the whole routine in one click. It sells everything bought on an earlier day, then buys
  tonight's picks, and it lists the exact orders and asks you to confirm first. Picks already bought today are skipped,
  so clicking twice can't buy twice. On risk-off days it only sells.
- If you sell a position in the Trading 212 app instead, the tab notices and drops it.

```bash
uv run main.py hedge                      # tonight's plan + backtest
uv run main.py hedge --budget 1000 --picks 2 --buy   # paper-buy tonight's picks (asks first)
uv run main.py hedge --sell-due           # next day: paper-sell everything bought on an earlier day
uv run main.py hedge --execute            # both: sell what's due, then buy tonight's picks (asks first)
```

**Live ticker:** a strip under the tab bar scrolls the 10 hottest names on every tab. Each shows the underlying stock's
price and change plus its leveraged ETF's change. ★ marks tonight's pick, and 🔥 means it passes every check. Prices refresh
every 30 seconds while the US market is open and every 5 minutes otherwise. Hot rankings refresh every 5 minutes. Hover to
pause the strip, and click a name to analyze it.

Leveraged ETFs lose value fast in choppy markets. One year of backtest is a small sample, and an overnight gap can go
straight through the stop.

## macOS desktop widget

```bash
macos/install.sh      # once; safe to re-run
macos/uninstall.sh    # undo
```

This starts Stock Seasonality at login and keeps it running: a LaunchAgent
(`~/Library/LaunchAgents/com.stockseasonality.app.plist`) runs the menu-bar app, which serves the dashboard on
**http://127.0.0.1:8060** (this Mac only, reading `.env` like the terminal does) and draws the desktop widget. If it
crashes, it's started again within 30 seconds. **Quit** from its menu stops it until the next login. Only one copy
runs at a time. No browser opens at start: the dashboard is under **Open Dashboard** in the menu. The log is
`~/Library/Logs/Stock Seasonality.log`. After changing the code:

```bash
launchctl kickstart -k gui/$(id -u)/com.stockseasonality.app
```

The install script also removes the older setup if it finds it: the server-only login job
(`com.stockseasonality.dashboard`), the Übersicht widget and Übersicht's login item. **Start at Login** in the menu
writes or removes the same LaunchAgent, from the installed app or from the source tree.

**The widget** is drawn by the app itself (`seasonality/desktop_widget.py`): the `/widget` page in a borderless panel
just above the desktop icons, on every Space. Buttons, links and scrolling work on the first click while another app is
active, and that app stays active. Hover highlights show too. Clicking into a search box gives the widget the keyboard
without switching apps. Drag the header to move it (double-click: back to the top right), and drag the bottom-right
corner to resize it (double-click: default size). **Show Desktop Widget**, **Keep Widget Above Windows** and **Reload
Desktop Widget** are in the menu. Position, size and those choices are kept in `desktop_widget.json`.

**Übersicht (older, optional).** *Use the Übersicht Widget Instead…* in the menu puts the same page in Übersicht.
Übersicht is a background app, so macOS doesn't pass it clicks until it has been activated; that version activates
Übersicht when you hover over the widget for a moment.

It has five tabs, and it remembers the last one you opened:

- **Activity:** the hottest stocks by volume vs normal, the same list as the Hot stocks tab. A green ▲ marks a stock moving
  up and a red ▼ one moving down. The list is picked from the regular session; in pre-market (04:00–09:30 ET) and after
  hours (16:00–20:00 ET) each row also shows Yahoo's latest extended-hours price, change vs the close, and the time of that
  trade, so you can tell whether quotes are still coming in. Refreshes every minute during all of those hours. Filters
  switch between Hot, All, Gainers, Losers and stocks tradable on Trading 212.
- **Overnight:** the hot leveraged ETFs (amber dot = tonight's pick, green ring = passes every check), risk on/off, tonight's plan, open overnight trades with *Sell today* flags, and the
  backtest result. **▶ Execute (paper)** and **Sell due** run the strategy in your Trading 212 Practice account, using the
  budget and pick count last set on the dashboard (default $1,000, 2 picks).
- **Picks:** search (stocks, currencies, commodities), your saved stocks, and the favorable picks in either style.
  The detail panel shows each check, the SEC numbers and red flags, and a **Paper buy** button.
- **Investors:** search a fund, see its 13F holdings and changes, and score them with your rules.
- **News:** headlines for the stocks on the other tabs, plus a search for anything else, with SEC filings.

⚙ **Settings** in the footer opens the keys, SEC contact and trading limits page. Charts, scan groups, PDF reports and
Ask Claude stay in the dashboard (**Full analysis ↗**).

**Moving it:** drag the widget by its header (the title row) to put it anywhere on screen. It keeps that position across
restarts, and double-clicking the header puts it back at the top right. **Open ↗** opens the full dashboard. The same panel
is at `http://127.0.0.1:8060/widget` if you'd rather keep it in a small browser window.

After changing the code, restart the login server:

```bash
launchctl kickstart -k gui/$(id -u)/com.stockseasonality.app
```

## Terminal usage

```bash
uv run main.py                       # interactive menu
uv run main.py analyze               # asks for a ticker or company name, then confirms it
uv run main.py analyze nvda          # "Did you mean NVIDIA Corporation (NVDA)? [Y/n]"
uv run main.py analyze "blackstone"  # name search → pick from matches
uv run main.py analyze AAPL -y       # skip confirmation
uv run main.py analyze TSLA --strategy bearish
uv run main.py scan --group mag7     # mag7 | pe | mega | commodities | all
uv run main.py universe              # list built-in tickers
```

Options: `--years N` (default 5), `--no-backtest` (faster), `--no-pdf`, `-v` (progress logs).
PDFs are written to `reports/`.

Every run gets fresh prices, but only the last two weeks are downloaded: the rest of each ticker's five years is kept in
`cache/prices_*.csv` (and in memory while the server runs) and rescaled when Yahoo re-adjusts for a dividend or split.
FRED macro data is kept for 6 hours. `analyze` refreshes the target plus the Mag 7, related stocks
(same group or sector), SPY, QQQ and VIX. If a download fails, the kept prices are used as they are.

## Ticker universe

| Group | Tickers |
|---|---|
| Mag 7 | AAPL MSFT GOOGL AMZN NVDA META TSLA |
| Private equity (listed alt-asset managers) | BX KKR APO CG ARES TPG OWL BAM |
| Mega caps | AVGO BRK-B JPM LLY V MA WMT COST XOM UNH ORCL NFLX |
| Benchmarks | SPY QQQ (+ ^VIX) |

Edit `seasonality/market/universe.py` to change them. `analyze` works for any Yahoo symbol, not just these.

## What the stock report contains

1. **Bottom line**: trend, how this month and next have done historically, the best and worst months, the outlook,
   the best entry date, how the stock did under the current macro backdrop, and upcoming dates.
2. **Outlook**: expected return, target price, 10–90% range and chance of a gain at 10/20/30 trading days,
   plus how much each view (seasonal, trend, macro) contributed.
3. **When to invest**: for each of the next ~90 days, the average 20-day return in past years from
   that calendar date. Also months ranked best to worst and returns by week of the month.
4. **Monthly seasonality**: a year × month heatmap of returns and average/median return by month.
5. **Year-over-year bull vs bear**: return, max drawdown, up months and time above the 200-day average for each
   year. Each year's year-to-date path is drawn against the average, alongside the 5-year price chart.
6. **Macro**: CPI, core CPI, fed funds, unemployment, 10-year yield, 10y-2y spread and VIX. The stock's average
   next-month return under each regime (inflation rising or falling; Fed hiking, holding or cutting; yield
   curve inverted; VIX above or below 20), and its moves around FOMC decisions, earnings and CPI releases.
7. **Peers**: Mag 7 and related stocks, each with seasonality and a 20-day outlook.
8. **Backtest**: the outlook re-run every 10 trading days using only the data available at that time,
   with its hit rate compared against simply assuming the stock goes up.

`scan` produces a group report: ticker × month heatmaps for average return and % of years up, the
strongest names for this month and next, a 20-day outlook table and the macro backdrop.

## How the outlook works

For each horizon `h`, it takes the stock's historical `h`-day forward returns and conditions them three ways:

- **Seasonal (40%)**: the same calendar date ±3 trading days in each prior year
- **Trend (30%)**: periods when price was on the same side of its 200-day average as today
- **Macro (30%)**: periods with the same inflation, Fed, yield-curve and VIX regimes as today

Each view is shrunk toward the stock's overall average in proportion to how little data backs it. The
range uses a 50/50 blend of 20-day and long-run volatility. The signal is Bullish or Bearish only when the
expected move is more than 0.2σ and the chance of a gain is ≥55% (≤45% for Bearish).

Monthly FRED data is moved forward one month (CPI for September is treated as known from the end of
October), so the backtest never uses figures before they were published.

## Layout

```
main.py                         entry point (terminal and dashboard server)
seasonality/
  cli.py                        terminal commands (main.py analyze / scan / picks / serve ...)
  desktop.py                    macOS menu-bar app (entry point of Stock Seasonality.app)
  desktop_widget.py             the native desktop widget window the menu-bar app draws
  config/     paths.py          where cache/, reports/ and .env live (source tree, or ~/Library/Application Support in the app)
              settings.py       API keys and SEC contact in .env, behind the Settings page
  market/     prices.py         yfinance prices (only recent bars downloaded; history kept) + earnings dates
              articles.py       a news story's opening 300-400 words, for the expandable headlines
              macro.py          FRED series, regimes, FOMC/CPI/opex calendar
              universe.py       ticker groups, lookup/search, currency and commodity aliases
              news.py           Yahoo Finance headlines
              activity.py       hot stocks: most-active/gainers/losers ranked by relative volume
  sec/        edgar.py          SEC EDGAR for the app: fundamentals + 8-K red flags, 13F holdings (disk-cached)
              edgar13f.py, facts.py, *.json   readers vendored from the trader-skill pack (MIT, see LICENSE)
  analysis/   seasonal.py       seasonality, yearly view, trend state, RSI, macro & event studies
              forecast.py       outlook, backtest, entry curve
              strategy.py       bullish / bearish plan, buy-strength and buy-the-dip scoring
              pipeline.py       fetch + run everything for a stock or a group
  reports/    charts.py         matplotlib charts
              pdf.py            PDF reports + summary text
  strategies/ picks.py          stock picks ranking, style backtest, paper buys
              hedge.py          Overnight: leveraged-ETF one-night picks, backtest, T212 ETP mapping
  broker/     trading212.py     Trading 212 Practice (demo) API client
              risk.py           order limits checked before every buy
  web/        app.py            Flask API + server (main.py serve)
              simple.py         Simple view (plain words), ask.py = Ask Claude
              static/           dashboard (index.html, app.js, research.js = Investors + News), widget.html,
                                settings.html; Chart.js vendored, works offline on the LAN
macos/                          Übersicht widget + login server installer; build_app.sh + app/ = the Mac app
tests/                          offline tests (synthetic data and recorded SEC fixtures): uv run pytest
```

FOMC dates are hard-coded in `seasonality/market/macro.py` through Dec 2026. Add each new year's dates from federalreserve.gov.
