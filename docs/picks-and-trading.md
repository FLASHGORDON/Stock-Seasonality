[← README](../README.md)

# Stock picks + Trading 212 paper trading

The **Stock picks** tab (and `main.py picks`) ranks ~60 US large caps (the built-in groups, the extra names in
`PICK_EXTRAS` in `seasonality/market/universe.py`, any tickers you add, and your paper holdings). It keeps only stocks you can trade on
Trading 212 and scores each one with the same four checks as the Bullish plan: 20-day outlook, trend, this month's
seasonality and RSI. A score of 2 or more is **Favorable**, the same rule the plan card uses. Each row shows the 20-day
expected move, chance of a gain, target, risk level and the best entry date in the next 45 days.

The **US / UK** switch ranks [large London companies](uk-stocks.md) instead.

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
current picks. **Add to my list** saves it (up to 50 tickers) in `cache/my_picks.json`, so the dashboard and the desktop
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
