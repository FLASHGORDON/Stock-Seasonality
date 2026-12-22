# Stock Seasonality

Analyzes how each month has looked for a stock over the past 5 years, compares bull and bear years,
gives a 10/20/30 trading-day outlook, and writes a PDF showing when to invest. Around that it ranks stock picks, paper
trades on Trading 212, follows famous investors' 13F filings, watches where the day's volume is going, and keeps a
background analyst screening the market for opportunities. Prices come from Yahoo Finance (`yfinance`). CPI, rates,
unemployment and the yield curve come from FRED. Company filings come from SEC EDGAR.

> Educational tool, not investment advice. Five years gives only five samples per calendar month, and the
> backtest in each report shows how often the outlook was actually right.

## Quick start

**Mac app (no coding):** open the `.dmg`, drag **Stock Seasonality** into Applications and open it. The widget appears
on your desktop and a chart icon in the menu bar. See [Install the Mac app](docs/mac-app.md).

**Windows app (no coding):** unzip **Stock-Seasonality-<version>-windows-x64.zip** and open **Stock Seasonality.exe**.
The widget appears on your desktop and a chart icon by the clock. See [The Windows app](docs/windows.md).

**From source:**

```bash
uv sync                    # Python 3.10+ and every dependency, from uv.lock
uv run main.py serve       # dashboard at http://localhost:8050
uv run main.py analyze NVDA   # or a report from the terminal
macos/install.sh           # macOS: run the app at login, with the desktop widget
windows\install.ps1        # Windows: the same (run with powershell -ExecutionPolicy Bypass -File)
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
| [Investors and news](docs/investors-and-news.md) | copy a fund from its 13F, headlines with 8-K filings and broker actions, what brokers are saying about a stock, and the article reader |
| [Hot stocks and Overnight](docs/hot-stocks-and-overnight.md) | where today's volume is going, and the one-night leveraged ETF strategy |
| [Ideas: the background analyst](docs/ideas.md) | keeps screening the market and presents a case when it finds an opportunity |
| [Ideas: the intraday predictor](docs/predictor.md) | forecasts a stock's day before the open, tracks the live price against it, and learns from its errors |
| [Desktop widget](docs/desktop-widget.md) | the always-on macOS widget and login setup |
| [Mac app](docs/mac-app.md) | install, the menu-bar menu, building and signing the `.dmg` |
| [Windows app](docs/windows.md) | install, the tray menu, the widget on Windows, building the zip |
| [Terminal](docs/terminal.md) | every `main.py` command, the price cache and the built-in ticker groups |
| [How it works](docs/how-it-works.md) | what the PDF report contains and how the outlook is calculated |
| [Layout](docs/layout.md) | where everything is in the code |

## Tests

```bash
uv run pytest      # offline: synthetic data and recorded SEC fixtures, no network or API calls
```
