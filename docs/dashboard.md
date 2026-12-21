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
the PDF report. Links like `http://<ip>:8050/#NVDA` open straight to a stock. **💡 Ideas** in the top bar opens the
[background analyst's](ideas.md) cases in a new tab.

There is no login, so anyone on your network can open it. Only run it on networks you trust.
