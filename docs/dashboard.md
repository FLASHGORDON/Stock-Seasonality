[← README](../README.md)

# Dashboard

## Setup (from source)

```bash
cd stock_seasonality
uv sync                          # creates .venv (Python 3.10+) and installs dependencies from uv.lock
```

Optional: a Claude API key turns on **Ask Claude** about a stock and written [Ideas](ideas.md). API keys can go in the
dashboard's **⚙ Settings** page (saved to `.env`; only editable from this computer), or in the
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

It opens on **Today**, which looks and works like the desktop widget at full size:

- **The list (left):** 12 markets, or your own stocks (up to 20: **+ Add a stock** adds one, the pencil removes and reorders them), each with its price, latest move, and how often the month ahead
  rose from today's date in up to 20 past years.
- **The chart (middle):** the real price up to today, then in blue the range past years covered from this date, scaled to
  today's price. The line is the middle year, the dark band holds the middle half of years, and the pale band leaves out
  only the best and worst tenth. Choose how far back it goes, from 1 month to 4 years; the blue part
  looks as far ahead, up to 6 months. Or click a year's bar to draw that year. **1D** is the latest session from its open to its close, in the
  exchange's own time, with the price now and the previous close as a dashed line; it refreshes every 30 seconds, and the dot at the end of the line, in the line's green or red, glows while the market trades.
  In between, the price by the name, the list and the end of the 1D and 1W lines follow Yahoo's free stream, about once a second for a busy
  stock, and the dot moves with each new price. Most indexes and futures aren't in the stream and keep the slower refresh. **1W** is the last
  five sessions. Neither has a blue part, and the facts beside them look a month ahead.
- **The facts (right):** how often it was higher, next to how often *any* stretch of that length was. If the two are
  close, the date isn't telling you much. Also the best and worst year, and the usual dip on the way. For a company that files with
  the SEC, its latest quarter is below: revenue and earnings per share against a year earlier, operating margin and diluted EPS.

On a window at least 1,181 px wide and about 860 px tall (960 to 990 for a company, which has more to show), the chart, the month table and What happened fit on one screen, with
the list beside them. Under 1,420 px wide the list is one line per market; point at a row for its month-ahead odds.

Below it: average returns by month for the chosen market and each US sector (indexes are price only, without dividends),
the biggest movers, favorable picks and headlines. Click any stock, or search for any ticker or company (press `/`), to load it in the
chart; **Full analysis** opens it in Analyze. Links such as `/#/hot` open a page directly.

Every page is dark unless you pick light with the sun/moon button, and the choice is remembered on this computer.

Today, Analyze, Scan groups, Stock picks and Hot stocks draw the last saved answer at once and swap in a fresh one when it
arrives. Stock picks shows no buy buttons until the fresh one is in. Scan groups and Stock picks load when you open them. The
saved answers are in `cache/pages/`, which is safe to delete.

**Analyze a stock** follows the same flow as the terminal: type a ticker or company name, confirm the match
(or pick from the alternatives), choose a **Bullish** (buy/hold) or **Bearish** (trim/hedge/short) strategy,
and analyze. The strategy decides the plan card:

- **Bullish:** best entry dates, favorable months, upside (90th percentile) and a risk level (10th percentile).
- **Bearish:** weakest stretches ahead, the months that usually fall, downside targets, and the price where the
  bearish case fails.

Tabs cover the outlook, seasonality heatmap, year-over-year view, macro and events, peers and the backtest.
**Scan groups** shows heatmaps for Mag 7, private equity, mega caps, commodities (oil, gas, gold, silver,
platinum, palladium, copper, grains, coffee via Yahoo front-month futures) or all of them. Results are kept for 15
minutes, so switching strategy or tabs is instant. **↻ Refresh** downloads fresh data, and **PDF** still produces
the PDF report. Links like `http://<ip>:8050/#NVDA` open straight to a stock. **Ideas** in the header opens the
[background analyst's](ideas.md) cases.

There is no login, so anyone on your network can open it. Only run it on networks you trust.
