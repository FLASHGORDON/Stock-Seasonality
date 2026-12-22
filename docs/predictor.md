[← README](../README.md) · [Ideas](ideas.md)

# Ideas: the intraday predictor

Pick a stock and a model forecasts its day **before the market opens**: where the price will be at the open, at the end
of each hour and at the close, and how far it will drop (the day's low) and rise (the day's high). Through the day the
page draws the live price as a solid line over the forecast's dashed line, with how far it has strayed. Each forecast,
the real prices and the errors go in a database, and the next morning's model for the same stock learns from them.

It's in two places:

- the widget's **Ideas** tab, at the top: each tracked stock's live price, how far it is from the forecast, the forecast
  close and low, and a mini chart (solid price over the dashed forecast and its 80% range). Track a stock from the box
  under it. **Click a stock to expand it** in place: a large chart (08:00 to the close, the forecast low and high marked;
  hover for the price, forecast, range and how far off it is at any time), forecast against actual for the close, low
  and high, the checkpoints, and why the forecast looks the way it does. It stays open across refreshes; **Full page ↗**
  (or **Open ↗**) opens the page below. It refreshes every minute while the tab is open.
- the full page, from **📈 Intraday predictor** on the [Ideas](ideas.md) page, at `http://127.0.0.1:8060/ideas/predict`

> Educational, not investment advice. Most of a day's move can't be predicted from before the open. The page puts the
> model next to a baseline (no move from the pre-market price) so you can see how much it actually adds.

## A day

| ET | What happens |
|---|---|
| before 09:25 | the page shows a **preview** from the latest pre-market price. It isn't stored |
| **09:25** | the model is trained (once for the day) and the forecast is **locked** from the last pre-market trade. It never changes after that |
| 09:30–16:00 | the live price (1-minute bars) against the forecast, refreshed every 30 seconds: the error at each checkpoint passed, the error now, and whether the price is inside the 80% range |
| 16:10 | the day is **scored** and stored with its 5-minute bars, so you can replay it later |

If the app wasn't running at 09:25, the forecast is locked at the first chance later that day and marked **late**. It
still uses only what was known before the open: the model trains on the days before, and the pre-market price is the
last trade before 09:30. So a late forecast is scored just as fairly. Weekends and NYSE holidays have no forecast, and
neither do early-close days (1:00 p.m.), because the model is trained on full days.

Only tracked stocks get stored forecasts (up to 12). Opening the page on any other ticker shows a preview with a
**Track** button. Removing a stock stops new forecasts; its history is kept, so tracking it again picks up where it
left off.

## The model

One model per stock, retrained every morning before the forecast is locked, from Yahoo's hourly bars (two years,
pre-market included) and SPY's.

**What it forecasts:** the price at 09:30 (open), 10:30, 11:30, 12:30, 13:30, 14:30, 15:30 and 16:00 (close), plus the
day's low and high. Each one is a log return from the last pre-market trade.

**What it knows**, all from before 09:30:

| Feature | |
|---|---|
| pre-market move | the last pre-market trade against the previous close, and its size |
| returns | the previous day, 5 days, 20 days |
| volatility | the previous day's high-low range, and 20-day volatility |
| trend | the previous close against its 20-day average, and the 14-day RSI |
| into the close | the previous day's last half hour |
| market | SPY's pre-market move and previous day |
| day | Monday or not |

**How:** one ridge regression per target on standardized features, with recent days weighted more (a day 250 sessions
old counts half). Each target's penalty is picked by a **walk-forward test**: train on the past only, forecast the next 20
days, move on, about 500 days in all. That test also sets:

- **trust**: how much of the model's move is used. The rest stays at the baseline, so a target the model can't forecast
  better than the baseline (in practice, most of the hourly path) is pulled back to it rather than adding noise
- **the 80% range**: from the test's out-of-sample errors

The page shows each target's test result: the model's error, the baseline's error, the skill (how much of the baseline's
squared error it removes) and how often it got the direction right. For NVDA in December 2026, the hourly path and close
had about zero skill (direction right 50-55%). The day's **low and high** had real skill: about 9% and 12% less error
than the baseline. The model can't tell you which way the day goes, but it can tell you how far it is likely to drop.

## How it learns from tracked days

Everything goes in `cache/predictor.db` (SQLite):

| Table | |
|---|---|
| `bars` | every hourly bar downloaded, and each tracked day's 5-minute bars, kept split-adjusted |
| `tracked` | your stocks |
| `models` | one row per trained model, pointing at its saved file |
| `forecasts` | each locked forecast: the model's raw output, the baseline, the corrections applied, the final prices and ranges |
| `evaluations` | each day's actual prices at every checkpoint, the errors, and the low, high and direction results |

The next morning's model uses that history four ways:

1. **More training data.** It trains on all the stored hourly bars, not just Yahoo's last two years, so the history
   keeps growing.
2. **Trust.** The tracked days (the last 30, each counting three times a test day) are added to the walk-forward test
   that decides how far to trust the model over the baseline.
3. **Bias.** Any average error left on those days is added back, shrunk while there are few (as if 10 unbiased days came
   first).
4. **The range.** The 80% range is widened or narrowed so prices fall inside it 80% of the time, as they should.

All of this is in the page's model table (Trust, Bias fix, Range ×), and each forecast stores the corrections it used.

## Saved models

Each morning's model is saved as JSON in `cache/predictor/models/<TICKER>/<date>.json` (and `latest.json`): its
coefficients, scaling, penalties, trust, ranges and test results. A forecast records which model made it. If the morning's
training fails (Yahoo down, say), the latest saved model is used. In the Mac app, `cache/` is in
`~/Library/Application Support/Stock Seasonality/`.

## Turning it off

Put `PREDICTOR=off` in `.env` and restart: forecasts are no longer locked or scored in the background. The page still
works when you open it.

## API

| Endpoint | |
|---|---|
| `GET /api/predict` | tracked stocks with the current session's forecast at a glance, and the loop's status |
| `POST /api/predict/track` | `{"ticker": "NVDA"}` starts tracking |
| `DELETE /api/predict/track/<ticker>` | stops tracking (history kept) |
| `GET /api/predict/<ticker>` | the day: forecast, live price, errors, scored days, the model. `?date=YYYY-MM-DD` replays a day |
