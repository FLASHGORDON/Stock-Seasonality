[← README](../README.md)

# UK stocks

Any London-listed stock works with its Yahoo symbol, which ends in `.L`: `TSCO.L`, `BARC.L`, `BT-A.L`. You can also type
the name of a large one: `tesco`, `barclays`, `rolls-royce`. **BP** and **GSK** on their own are the New York listings;
use `BP.L` and `GSK.L` for London.

| Where | What you get |
|---|---|
| Analyze a stock | the full report and PDF, compared with the FTSE 100 instead of the S&P 500 |
| Stock picks, and the widget's Picks tab | a **US / UK** switch: 59 large London companies ranked with the same rules |
| Scan groups | a **UK** group (`main.py scan --group uk`) |
| News | Yahoo's stories plus the BBC, City AM and This is Money; the widget has a **UK** filter |
| Terminal | `main.py picks --market uk`, with `--dip` or `--backtest` |

**Prices are in pence**, as London quotes them: Shell at 3,836p is £38.36. Market values are in pounds. A few London
listings trade in dollars or euros and are shown that way. The paper-trading budget is in pounds for a UK ranking, and
share counts allow for the pence.

**News.** A UK press story is filed under a stock when its headline or summary names the company. The local model then
reads it like any other story; without the model it appears as a plain headline. The widget's **UK** filter follows ten large
companies plus the London stocks on your other tabs. The first time, their stories take a few minutes to read.

## What to know

- **The macro part is US data** (inflation, Fed policy, the yield curve, VIX). It moves London shares too, but UK inflation
  and Bank of England rates aren't used.
- **No filings check.** UK companies publish through RNS, not the SEC, so *Buy the dip* judges them on price alone. The app
  links to each company's announcements on Investegate.
- **No upgrade and downgrade history.** Yahoo doesn't have it for London shares. Average targets, ratings and estimates do show.
- **Still US only:** Hot stocks, the Overnight picks, the background analyst, the intraday predictor and the Agents.
- **Compass (`CPG.L`) and IHG (`IHG.L`) are left out of the ranking.** London now quotes them in dollars, and Yahoo's history for
  Compass mixes pounds and dollars, which shows up as a false 33% jump in January 2026. For Compass, don't rely on its analysis page.
- **Costs aren't included.** Buying most UK shares costs 0.5% stamp duty.

**Backtest**, November 2024 to November 2026, average return over the next 20 trading days: Buy strength +1.4%, Buy the dip
+1.3%, every stock +1.1%. The gap is smaller than the stamp duty, and the list is today's large companies, which flatters all three.
