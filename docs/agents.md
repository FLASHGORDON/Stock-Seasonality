[← README](../README.md)

# Agents: strategies trading virtual money

Each agent holds its own virtual cash and trades US stocks with it once a day, at real market prices. Some are run by
Claude, and some by plain rules, so you can see whether Claude adds anything. No broker is involved and no real money can
be: the money is only a number in `cache/agents.json`.

Open it from the widget's **Agents** tab, **🤖 Agents** in the dashboard's top bar, or `http://127.0.0.1:8060/agents`. Enter the starting cash
(default $10,000 each) and click **Start all**, or **Start** on a single agent.

> A simulation for learning, not investment advice. A few good months don't show that a strategy works.

## The agents

| Agent | Who decides | What it can buy |
|---|---|---|
| Momentum | Claude | the 20 stocks with the best past-year return, leaving out the last month |
| Momentum, rules only | rules | the same ranking: the top 10 |
| Low volatility | Claude | the 20 best past-year returns within the calmer half of the list |
| Low volatility, rules only | rules | the same ranking: the top 10 |
| Claude's choice | Claude | any stock on the list |
| S&P 500 benchmark | nobody | buys SPY once and holds it, reinvesting its dividends |

The list is ~60 large caps, your saved stocks and what the agents hold; US stocks only. The benchmark always starts with the
first agent, since the others are measured against it.

**The rules** hold their top 10 at 9.5% each and re-rank on the first trading day of each month (and when they start).

### Where the strategies come from

- **Momentum** (Jegadeesh and Titman, 1993): the past year's winners, skipping the last month, tend to keep winning for months.
  It held up on [later data](https://www.nber.org/system/files/working_papers/w7159/w7159.pdf) than the original study used. It
  can also crash.
- **Low volatility with momentum:** a simpler form of the
  [Conservative Formula](https://alphaarchitect.com/the-conservative-formula-quantitative-investing-made-easy/) (Blitz and van
  Vliet, 2018). The original picks 100 of 1,000 stocks and also ranks on dividends and buybacks; this leaves that out.

They replaced Buy strength and Buy the dip, whose picks did worse than the whole list over the two years to November 2026
(average next-20-day return +0.2% and +0.6%, against +1.2% for the list and +2.8% for the momentum top 10; on the same dates the
low-volatility top 10 made +1.3%). Published effects tend to
[shrink after publication](https://econpapers.repec.org/RePEc:bla:jfinan:v:71:y:2016:i:1:p:5-32), and this list of today's large
caps favors momentum, so don't expect those numbers to repeat.

## A trading day

1. From **9:45 a.m. New York time** (free quotes can lag the open by 15 minutes), the app ranks the stocks and collects
   SEC numbers and headlines. If the app starts later in the day, the agents decide then, up to 10 minutes before the close.
2. Each agent decides once: buys, sells or nothing, with a reason for each order.
3. The app checks every order (below) and fills it at the latest price, made 0.05% worse to stand in for the spread.
4. Values update every 10 minutes while the market is open, and once more after the close.

The app has to be running on that day for the agents to trade. NYSE holidays and early closes are known for 2026–27.

**Limits**, enforced by the app whatever Claude answers:

| Limit | |
|---|---|
| Largest position after a buy | 20% of the agent's value |
| Cash kept after a buy | 5% of the agent's value |
| Buys per day | 10, of at least $50 each |
| Short selling, borrowing | never |
| Prices | only a quote from today; one over 20% away from the price it was decided on is refused as bad data |

A buy over a limit is cut to fit, and the decision log says so. Splits adjust the shares, and dividends are paid in cash.
Taxes aren't simulated.

## How Claude is asked

Choose on the Agents page:

- **My Claude plan (Claude Code), the default.** The app runs Claude Code on this computer (`claude -p`), signed in as you.
  There's no charge per request, but it counts toward your plan's usage limits. If you've turned on paid extra usage in your
  Claude account, going over the limits can cost money. Needs [Claude Code](https://claude.com/claude-code) installed and
  signed in (on Windows, the native installer, not npm). It runs with every tool turned off, so it can answer but not touch
  your files, and your API keys are hidden from it, so it can't bill them. Your plan is for your own use: anyone else running
  this app needs their own.
- **An API key**, from ⚙ **Settings → Claude API key**, billed per use.

If Claude doesn't answer (for example, your plan's limit is reached), the agent tries again after 30 minutes, up to three
times that day. Then it skips the day and logs why.

| Setting (in `.env`) | Default |
|---|---|
| `AGENTS_MODEL` | `sonnet` on your plan, `claude-haiku-5-5` with an API key |
| `AGENTS_DAILY_CALLS` | 9 requests a day, retries included; three agents normally use 3 |
| `AGENTS=off` | turns the agents off |

## Reading the results

The chart shows each agent's return: solid lines are Claude, dashed lines are rules only, gray is the benchmark. Click an
agent for its holdings, decisions and trades. **vs S&P 500** compares it with the benchmark from the day it first decided.

**Pause** stops an agent trading; it keeps its holdings and their value still updates. **Reset** clears it so it can start
again (its old record moves to `archive` in `cache/agents.json`). Only this computer can start, pause or reset agents.

## Backtest

```bash
uv run main.py agents-backtest                 # the last 30 trading days, 6 decisions per Claude agent: 18 requests
uv run main.py agents-backtest --days 20 --decisions 4 --cash 25000
```

It replays all six agents and shows the result under **Backtest** on the Agents page and in the widget, next to **Live**. It's
kept in `cache/agents_backtest.json`, never in the live agents' record, and each run replaces the last. It asks before
using any Claude requests, never makes more than it says (two spare for retries), and doesn't count toward the live daily limit.

Each morning is rebuilt from what was known then: earlier closes, that day's open, and SEC filings made before that day.
Orders fill at the open and values are taken at the close, with the same limits and costs as live. The rules re-rank
monthly; Claude decides on evenly spread days and holds in between.

Read it with care:

- **A month is luck as much as skill.** Run it again and Claude's answers differ too.
- **The stock list is today's:** large caps and your saved stocks as they stand now, which flatters every agent but the benchmark.
- **Claude gets no headlines** (old ones aren't available).
- **Claude's memory:** a test is only fair on days after the model's knowledge cutoff. The model used is shown on each decision;
  check its cutoff before testing older periods.

If two copies of the app run from the same folder, only the first one trades. The other shows the agents without changing them.

## API

| Endpoint | |
|---|---|
| `GET /api/agents` | every agent with its holdings, trades, decisions and daily values, the status and the last backtest |
| `POST /api/agents/start` | `{"ids": ["claude"], "cash": 10000}` (this computer only, like the rest) |
| `POST /api/agents/<id>/pause`, `/resume`, `/reset` | `{}` |
| `POST /api/agents/backend` | `{"backend": "plan"}` or `"api"` |
