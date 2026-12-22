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
| Buy strength | Claude | up to 15 stocks the [Buy strength](picks-and-trading.md) checks call Favorable |
| Buy strength, rules only | rules | the same stocks |
| Buy the dip | Claude | up to 15 stocks the Buy the dip checks call Favorable |
| Buy the dip, rules only | rules | the same stocks |
| Claude's choice | Claude | any stock the app scores: ~60 large caps, your saved stocks and what the agents hold |
| S&P 500 benchmark | nobody | buys SPY once and holds it, reinvesting its dividends |

The benchmark always starts with the first agent, since the others are measured against it.

**The rules** hold the five best Favorable stocks at 19% each. They sell a stock when its checks turn Unfavorable, or
after 20 trading days if it's no longer Favorable.

## A trading day

1. From **9:45 a.m. New York time** (free quotes can lag the open by 15 minutes), the app scores the stocks and collects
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
| Buys per day | 5, of at least $50 each |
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

There's no backtest of Claude's decisions on purpose: Claude may already know how past prices turned out, so it would look
better than it should.

If two copies of the app run from the same folder, only the first one trades. The other shows the agents without changing them.

## API

| Endpoint | |
|---|---|
| `GET /api/agents` | every agent with its holdings, trades, decisions and daily values, plus the status |
| `POST /api/agents/start` | `{"ids": ["claude"], "cash": 10000}` (this computer only, like the rest) |
| `POST /api/agents/<id>/pause`, `/resume`, `/reset` | `{}` |
| `POST /api/agents/backend` | `{"backend": "plan"}` or `"api"` |
