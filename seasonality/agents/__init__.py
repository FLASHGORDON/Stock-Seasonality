"""Trading agents: each strategy holds its own virtual cash and trades it once a day at real market prices.

    book.py      the wallet: orders checked against the limits, simulated fills, splits and dividends (pure rules)
    market.py    what the agents see (scored stocks, SEC numbers, headlines) and the quotes orders fill at
    brain.py     who decides: Claude (your Claude plan through Claude Code, or an API key), or plain rules
    store.py     agents, trades and daily values in cache/agents.json
    backtest.py  replays the agents over recent days, into cache/agents_backtest.json (never the live record)
    runner.py    the loop: one decision per agent per trading day, then the values through the day

No broker is involved anywhere in this package: the money exists only in cache/agents.json. Claude only proposes orders;
book.py decides what happens to the cash.
"""
