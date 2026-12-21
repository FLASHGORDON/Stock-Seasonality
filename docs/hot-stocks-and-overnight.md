[← README](../README.md)

# Hot stocks and Overnight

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
