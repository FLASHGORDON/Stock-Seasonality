[← README](../README.md)

# How it works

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

FOMC dates are hard-coded in `seasonality/market/macro.py` through Dec 2026. Add each new year's dates from federalreserve.gov.
