# Stock Seasonality

Analyzes how each month has looked for a stock over the past 5 years, compares bull and bear years,
gives a 10/20/30 trading-day outlook, and writes a PDF showing when to invest. Around that it ranks stock picks, paper
trades on Trading 212, follows famous investors' 13F filings, watches where the day's volume is going, and keeps a
background analyst screening the market for opportunities. Prices come from Yahoo Finance (`yfinance`). CPI, rates,
unemployment and the yield curve come from FRED. Company filings come from SEC EDGAR.

> Educational tool, not investment advice. Five years gives only five samples per calendar month, and the
> backtest in each report shows how often the outlook was actually right.

## The widget

<img src="docs/images/widget-news-brief.png" alt="News tab: a short brief on NVIDIA, each point with its source" width="270"> <img src="docs/images/widget-activity.png" alt="Activity tab: hot stocks, with a chart and key numbers" width="270"> <img src="docs/images/widget-picks.png" alt="Picks tab: saved stocks and the ranked picks" width="270">

Left to right: **News** (a model on your computer reads the stories and gives you what happened, with sources),
**Activity** (where the day's volume is going) and **Picks** (your stocks and the ranked ones, with a verdict).

To run it on a Mac from source:

```bash
git clone https://github.com/FLASHGORDON/Stock-Seasonality.git && cd Stock-Seasonality
uv sync --group app
macos/install.sh            # the widget, now and at every login
ollama pull qwen3.5:9b      # optional: the news reader (needs Ollama, https://ollama.com)
```

[Every tab with a screenshot, and how to run, stop and move it](docs/desktop-widget.md). On Windows:
[Run on Windows](docs/windows.md).

## Quick start

**Mac app (no coding):** open the `.dmg`, drag **Stock Seasonality** into Applications and open it. The widget appears
on your desktop and a chart icon in the menu bar. See [Install the Mac app](docs/mac-app.md).

**Windows app (no coding):** Windows 10 or 11, 64-bit.
1. Signed in to GitHub, open the newest green run of the
   [Windows app builds](https://github.com/FLASHGORDON/Stock-Seasonality/actions/workflows/windows.yml?query=branch%3Amain+is%3Asuccess)
   and download **stock-seasonality-windows-x64** under **Artifacts**.
2. Unzip it, then unzip the zip inside it, and open **Stock Seasonality.exe**. If SmartScreen warns you, click
   **More info → Run anyway**.
3. The widget appears on your desktop and a chart icon by the clock (under the **^** arrow if hidden).

Step-by-step, with updating, troubleshooting and running from source: [Run on Windows](docs/windows.md).

**From source** (macOS, Linux or Windows; needs [uv](https://docs.astral.sh/uv/getting-started/installation/)):

```bash
git clone https://github.com/FLASHGORDON/Stock-Seasonality.git && cd Stock-Seasonality
uv sync                    # Python 3.10+ and every dependency, from uv.lock
uv run main.py serve       # dashboard at http://localhost:8050
uv run main.py analyze NVDA   # or a report from the terminal
macos/install.sh           # macOS: run the app at login, with the desktop widget
```

On Windows, in PowerShell (details in [Run on Windows → From source](docs/windows.md#b-from-source)):

```powershell
uv sync --group app
uv run --group app python -m seasonality.desktop_windows               # the widget and tray icon, now
powershell -ExecutionPolicy Bypass -File windows\install.ps1           # or: run it now and at every sign-in
```

Keys are optional and go in the dashboard's **⚙ Settings**:
- Claude: Ask Claude, and written Ideas
- FRED: CPI release dates
- Trading 212 Practice: paper trading
- your SEC contact: filings and 13F holdings

## What it does

| | |
|---|---|
| [Dashboard](docs/dashboard.md) | analyze a stock (bullish or bearish plan), scan groups, the browser dashboard on your network |
| [Stock picks and paper trading](docs/picks-and-trading.md) | Buy strength and Buy the dip rankings, SEC fundamentals, search, Trading 212 Practice orders and order limits |
| [Investors and news](docs/investors-and-news.md) | copy a fund from its 13F; news read by a local model and a year of SEC filings, with answers and sources; what brokers are saying |
| [UK stocks](docs/uk-stocks.md) | London-listed companies: prices in pence, a UK ranking and UK news |
| [Hot stocks and Overnight](docs/hot-stocks-and-overnight.md) | where today's volume is going, and the one-night leveraged ETF strategy |
| [Ideas: the background analyst](docs/ideas.md) | keeps screening the market and presents a case when it finds an opportunity |
| [Ideas: the intraday predictor](docs/predictor.md) | forecasts a stock's day before the open, tracks the live price against it, and learns from its errors |
| [Agents](docs/agents.md) | strategies trading virtual money, run by Claude or by rules, measured against the S&P 500 |
| [Desktop widget](docs/desktop-widget.md) | every tab with a screenshot, how to run it, move it and set it up |
| [Mac app](docs/mac-app.md) | install, the menu-bar menu, building and signing the `.dmg` |
| [Windows app](docs/windows.md) | download and install, run from source, the tray menu and widget, troubleshooting, building the zip |
| [Terminal](docs/terminal.md) | every `main.py` command, the price cache and the built-in ticker groups |
| [How it works](docs/how-it-works.md) | what the PDF report contains and how the outlook is calculated |
| [Layout](docs/layout.md) | where everything is in the code |

## Tests

```bash
uv run pytest      # offline: synthetic data and recorded SEC fixtures, no network or API calls
```

## License

[MIT](LICENSE). Three bundled parts keep their own MIT notices: the [SEC readers](seasonality/sec/LICENSE),
[Chart.js](seasonality/web/static/vendor/chart.umd.js) and
[three.js](seasonality/web/static/vendor/three.bundle.js).
