[← README](../README.md)

# Terminal

## Terminal usage

```bash
uv run main.py                       # interactive menu
uv run main.py analyze               # asks for a ticker or company name, then confirms it
uv run main.py analyze nvda          # "Did you mean NVIDIA Corporation (NVDA)? [Y/n]"
uv run main.py analyze "blackstone"  # name search → pick from matches
uv run main.py analyze AAPL -y       # skip confirmation
uv run main.py analyze TSLA --strategy bearish
uv run main.py scan --group mag7     # mag7 | pe | mega | uk | commodities | all
uv run main.py news                  # last 7 days of news for the Today page's markets and your stocks
uv run main.py filings               # the last year of SEC filings of your stocks (or name tickers), for the News page to answer from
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
