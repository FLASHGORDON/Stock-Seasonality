[← README](../README.md) · [Ideas](ideas.md)

# Ideas: the intraday predictor

Pick a stock and a model forecasts its day **before the market opens**: where the price will be at the open, at the end
of each hour and at the close, and how far it will drop (the day's low) and rise (the day's high). Through the day the
page draws the live price as a solid line over the forecast's dashed line, with how far it has strayed. Each forecast,
the real prices and the errors go in a database, and the next morning's model for the same stock learns from them.

It also forecasts **how violently** the stock will move, hour by hour: the odds of a **spike at the open**, what the price
usually does if it spikes up or drops, and the effect of **earnings** and **Fed decisions**. See
[Opening spikes and events](#opening-spikes-and-events).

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
had about zero skill (direction right 50-55%), which is why the dashed line is nearly flat. It's the average of every way
the day could go. The volatility model below sets the 80% range, the low and the high.

## Opening spikes and events

Which way a stock goes after the open is close to a coin flip. How far it goes isn't, so a second model
(`seasonality/predictor/spikes.py`) forecasts the high-low range of each hour.

**What it knows before the open:** the stock's normal range for that hour (60 days), its last day and week against that
normal, the size of the pre-market gap, the VIX and its last change, whether the stock's results came out since the last
close, whether the Fed decides today, and whether it's Monday. It trains on every stock in the database together, because
one stock has only four earnings days a year. Tracking more stocks gives it more to learn from.

**What comes out of it:**

- **Odds of a spike.** A spike is a move from the pre-market price, before 10:30, of a size the stock reaches on one morning
  in five. So 20% is normal, and 60% means three times as likely as usual.
- **Two cases**, dotted on the chart: what the price did on past mornings that spiked up, and on those that dropped, scaled
  to today's volatility. Neither is the forecast: they show what a spike would look like. Inside the first hour their shape comes
  from 5-minute bars of 28 large stocks (October to December 2026).
- **Expected movement by hour** against normal. On a Fed day the 13:30 and 14:30 bars stand out (the decision is at 14:00).
- **The 80% range, the low and the high.** They widen on wild days and tighten on calm ones, instead of being the same width
  every day.

**How well it does** (December 2026, days it hadn't seen, 8 stocks and SPY):

| | |
|---|---|
| the size of each hour's range | explains 26-32% of the variation that the 60-day normal misses |
| spike odds | the fifth of mornings with the highest odds: 50% forecast, 47% spiked. The lowest fifth: 6% and 5% |
| the day's low and high | better than the first model on all seven tracked stocks (NVDA's low: skill 17%, was 9%) |
| the close inside the 80% range after results | 85% of days, was 65% (48 days) |
| which way a spike goes | follows the overnight gap 50% of the time: a coin flip |

**Events.** Earnings dates and times come from Yahoo; results after the close count for the next session. Yahoo's future
dates can be estimates. Fed, jobs and CPI dates are lists in `seasonality/market/macro.py` and
`seasonality/predictor/events.py`, through 2027: update them yearly. The page lists what's next and what each kind did to the
stock before. The jobs report and CPI aren't model inputs: they come out at 08:30, so the pre-market gap already
carries them, and adding them didn't improve the test. The model doesn't see news, expectations or option prices.

## How it learns from tracked days

Everything goes in `cache/predictor.db` (SQLite):

| Table | |
|---|---|
| `bars` | every hourly bar downloaded, and each tracked day's 5-minute bars, kept split-adjusted |
| `tracked` | your stocks |
| `models` | one row per trained model, pointing at its saved file |
| `forecasts` | each locked forecast: the model's raw output, the baseline, the corrections applied, the final prices and ranges, the spike odds and cases |
| `earnings` | when each stock reported, and is due to |
| `evaluations` | each day's actual prices at every checkpoint, the errors, the low, high and direction results, and whether the open spiked |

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
| `GET /api/predict/<ticker>` | the day: forecast (with `spike`), live price, errors, events, scored days, the model. `?date=YYYY-MM-DD` replays a day |
