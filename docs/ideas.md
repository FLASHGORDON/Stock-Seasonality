[← README](../README.md)

# Ideas: the background analyst

While the app runs, a background analyst keeps screening the market. When a stock passes every rule, it writes up a
**case**: the argument for and against, what to watch, and the evidence behind it. Open cases show:

- in the widget's **Ideas** tab
- behind the **💡 Ideas** button next to **Open ↗** (blue when there's a case you haven't opened yet)
- behind **💡 Ideas** in the dashboard's top bar

The last two open the Ideas page at `http://127.0.0.1:8060/ideas` in its own tab.

The Ideas page also has the **📈 [Intraday predictor](predictor.md)**: pick a stock, and a model forecasts its day
before the open, then tracks the live price against it.

> Educational analysis, not investment advice. A case means the rules line up, not that the price will rise.

## How it finds a case

Each scan runs every 30 minutes while US stocks trade (pre-market and after hours included) and every 3 hours otherwise.
The first scan starts about 90 seconds after the app. **Scan now** on the Ideas page or tab runs one straight away. A
scan takes about 10 seconds.

1. **Candidates (about 90 stocks):**
   - the 30 busiest stocks today: Yahoo's most-active, top-gainer and top-loser lists, $2B+ market cap (the
     [Hot stocks](hot-stocks-and-overnight.md) list)
   - the ~60 large caps the [Stock picks](picks-and-trading.md) rank
   - your saved stocks

   Only companies are kept, since the analysis needs filings and a balance sheet.
2. **Quick screen:** every candidate gets both pick styles (Buy strength and Buy the dip) from prices alone. The 10 best
   that a style calls Favorable go on, plus every stock with an open case, so a case only ends after it's been checked again.
3. **Close look:** for those, the analyst reads:
   - **Yahoo Finance:** the analysts' targets and rating, the balance sheet and cash flow, and the next results date
   - **SEC EDGAR:** the latest quarter and the 8-K filings from the last 120 days
   - **Headlines:** the latest, plus the opening of the newest story that names the company
4. **Score:**

   | Evidence | Points |
   |---|---|
   | Pick style: Favorable / Mixed | +2 / +1 |
   | Our 20-day outlook: chance of a gain 60%+ / 55%+ | +1 / +0.5 |
   | Our 20-day outlook: expected move zero or negative | −0.5 |
   | Analysts' mean target (3+ analysts): 15%+ above the price / 7%+ above / 5%+ below | +1 / +0.5 / −1 |
   | Consensus rating: buy or strong buy (5+ analysts) / sell | +0.5 / −1 |
   | Revenue up 5%+ on a year ago | +0.5 |
   | Revenue and EPS both shrinking | −1 |
   | Operating margin down 5+ points | −1 |
   | More cash than debt | +0.5 |
   | Debt over 2× equity | −0.5 |
   | Current ratio under 0.8 | −0.5 |
   | Negative free cash flow | −0.5 |
   | Under $10B market cap | −0.5 |
   | Heavy buying today (Buy strength only) | +0.5 |

   A stock is a case when one style calls it **Favorable** and the score is **5 or more**, so only a few of the ~90
   stocks qualify at a time (`QUALIFY` in `seasonality/analyst/assess.py`). An 8-K red flag (bankruptcy, cybersecurity incident, impairment, delisting notice, restatement) vetoes
   the case whatever the score.

   Results due within 10 days, a forward P/E over 60 and heavy selling today are listed as risks but not scored.
5. **Write-up** (below).

A case stays open while it keeps passing. When a later scan finds it no longer does, it moves to **Ended** with the reason
(for example "score fell to 4.5") and is dropped a week later. Cases are kept in `cache/opportunities.json`, so they
survive a restart.

## The write-up, and what it costs

Screening and scoring are plain rules and data: no AI is involved. Claude is only asked to write the case up, in one
request per case, and only when:

- the case is new or has reopened
- its evidence has changed: a different pick style, a whole point of score, a new quarter, a new filing flag, rating or
  results date (a new headline or a price tick doesn't count)
- or its write-up is more than 3 days old

| Limit | Default | Change it with |
|---|---|---|
| Model | Claude Haiku 5.5 (`claude-haiku-5-5`), the cheapest current model, at low effort | `ANALYST_MODEL`, e.g. `claude-sonnet-5-5` |
| Write-ups per scan | 2 (the highest scores first) | `MAX_CALLS_PER_CYCLE` in `seasonality/analyst/writer.py` |
| Write-ups per day | 8 | `ANALYST_DAILY_CALLS` |

Each request sends about 1,000–1,500 tokens (the evidence as compact JSON, plus the instructions) and gets a few
hundred back as JSON in a fixed shape, so even a full day's 8 calls cost well under a cent at Haiku 5.5's prices
($0.10 / $0.50 per million input / output tokens). The Ideas page shows how many calls were used today.

**Without a Claude key** (or once the day's limit is used up), the case is written by the rules instead: the same
reasons and risks as plain lines. A case written that way for lack of budget is written by Claude at the next chance.
Add a key under ⚙ **Settings → Claude API key**.

## The Ideas page

The list of open and ended cases is on the left. A case shows:

- the headline, thesis and conviction
- the case for and against, and what to watch
- how the rules scored it, line by line, and the pick checks
- forecast: our 20-day outlook and the analysts' targets
- the balance sheet
- the latest quarter from SEC filings, with links to the 8-Ks
- company facts, the headlines and the story excerpt

**Full analysis ↗** opens the stock in the dashboard, and **＋ Add to my list** saves it to your picks. Opening a case
marks it as read. Only this Mac can start a scan, since a scan can spend Claude calls.

## Turning it off

Put `ANALYST=off` in `.env` (or the environment) and restart the app. The analyst runs only inside the server
(`main.py serve` or the Mac app), never in the terminal commands or the tests.

## API

| Endpoint | |
|---|---|
| `GET /api/ideas` | every case (summary), how many are open and new, and the analyst's status |
| `GET /api/ideas/<ticker>` | one case with its write-up, score lines and full evidence |
| `POST /api/ideas/seen` | `{"tickers": [...]}` marks cases read (all of them without `tickers`) |
| `POST /api/ideas/run` | scan now (this Mac only) |
