"""Ask Claude questions about an analyzed symbol, grounded in the analysis the dashboard already computed."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import anthropic
import pandas as pd

from seasonality.analysis.pipeline import StockResult
from seasonality.analysis.strategy import STRATEGIES, plan
from seasonality.market import currency as CCY
from seasonality.market.universe import benchmark

MODEL = "claude-opus-5-5"
MAX_QUESTION = 2000
MAX_TURNS = 20  # earlier turns are dropped so a long chat can't grow without bound

INSTRUCTIONS = """You are a markets analyst built into a stock seasonality dashboard. The user is looking at the \
analysis below for one symbol (a stock, ETF or commodity future) and will ask questions about it.

Ground your answers in the numbers in the analysis. Quote the figures you rely on and say which part of the analysis \
they come from (seasonality table, outlook, plan, peers, backtest...). If the analysis doesn't cover something, say so \
plainly before adding general knowledge, and mark general knowledge as such. Your own knowledge may be out of date, \
so don't present it as current prices or news.

Be candid about uncertainty: a few years of history means only a few samples per month, and the backtest shows how \
reliable the outlook has been. This is educational analysis, not investment advice; don't tell the user to buy or \
sell, but do explain what the data favors and what would change the picture.

Keep answers short and direct: a few short paragraphs or bullet points. Use **bold** sparingly; no tables or headings."""


def _table(df: pd.DataFrame) -> str:
    return df.round(2).to_string() if not df.empty else "(none)"


def context_text(r: StockResult) -> str:
    """Plain-text dump of everything the dashboard shows for this symbol."""
    from seasonality.reports.pdf import _backtest_verdict, summary_lines  # report imports matplotlib; keep it lazy

    c, s = r.company, r.state
    ccy = CCY.of(c.ticker)
    parts = [
        f"Symbol: {c.ticker} — {c.name}" + (f" ({c.sector}{', ' + c.industry if c.industry else ''})" if c.sector else ""),
        f"Analysis date: {date.today():%Y-%m-%d}. Last close {CCY.fmt(s['price'], ccy)} on {s['date']:%Y-%m-%d}. "
        f"History used: {r.prices.index[0]:%Y-%m-%d} to {r.prices.index[-1]:%Y-%m-%d}.",
        "Current state: " + ", ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
                                      for k, v in s.items() if k != "date"),
        f"Beta vs {benchmark(c.ticker)[1]} (monthly): {r.beta:.2f}",
        "Summary:\n" + "\n".join(f"- {line}" for line in summary_lines(r)),
        "Monthly seasonality stats (returns in %):\n" + _table(r.stats),
        f"Best months: {', '.join(r.best_months) or 'none'}. Worst months: {', '.join(r.worst_months) or 'none'}.",
        "Week-of-month stats:\n" + _table(r.weeks),
        "Yearly view:\n" + _table(r.yearly),
        "Forward outlooks (expected %, prob up, 10th/90th percentile %, price targets):\n" + "\n".join(
            f"- {o.horizon} trading days: expected {o.expected_pct:+.2f}%, P(up) {o.prob_up:.0f}%, "
            f"range {o.low_pct:+.1f}% to {o.high_pct:+.1f}%, target {CCY.fmt(o.target_price, ccy)} "
            f"({CCY.fmt(o.low_price, ccy)}–{CCY.fmt(o.high_price, ccy)}), signal {o.signal}" for o in r.outlooks),
    ]
    for strategy in STRATEGIES:
        p = plan(r, strategy)
        parts.append(f"{strategy.title()} plan: {p['tone']} — {p['verdict']}\n" + "\n".join(
            f"- {ch['label']} ({ch['score']:+g}): {ch['detail']}" for ch in p["checks"])
            + f"\n- Favorable months: {', '.join(p['favorable_months']) or 'none'}; "
              f"avoid: {', '.join(p['avoid_months']) or 'none'}")
    parts += [
        "Macro now:\n" + "\n".join(f"- {k}: {v}" for k, v in r.macro_now.items()),
        "Next-month return by macro regime:\n" + _table(r.macro_table),
        "Event study (returns around earnings / CPI):\n" + _table(r.event_table),
        "Upcoming events:\n" + ("\n".join(f"- {d:%Y-%m-%d}: {n}" for d, n in r.upcoming) or "(none)"),
        "Peers:\n" + _table(r.peers),
        "Walk-forward backtest of the outlook:\n" + _table(r.backtest)
        + (f"\n{_backtest_verdict(r.backtest)}" if not r.backtest.empty else ""),
    ]
    return "\n\n".join(parts)


def clean_history(history) -> list[dict]:
    """Keep only well-formed, alternating text turns from the browser, starting with the user."""
    out: list[dict] = []
    for m in history if isinstance(history, list) else []:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            continue
        text = str(m.get("content", "")).strip()[:20000]
        if not text or (out and out[-1]["role"] == m["role"]) or (not out and m["role"] != "user"):
            continue
        out.append({"role": m["role"], "content": text})
    if out and out[-1]["role"] == "user":
        out.pop()  # the new question is appended by the caller
    return out[-MAX_TURNS * 2:] if len(out) > MAX_TURNS * 2 else out


def stream_answer(r: StockResult, question: str, history: list[dict]) -> Iterator[str]:
    """Yield the answer text as it streams. Errors are yielded as a final message rather than raised,
    because by then the HTTP response has already started."""
    try:
        client = anthropic.Anthropic()
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=64000,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if Opus declines on policy grounds, the API retries on a fallback model
            cache_control={"type": "ephemeral"},  # the analysis context is identical across a chat's turns
            system=f"{INSTRUCTIONS}\n\n<analysis>\n{context_text(r)}\n</analysis>",
            messages=[*history, {"role": "user", "content": question}],
        ) as stream:
            yield from stream.text_stream
            if stream.get_final_message().stop_reason == "refusal":
                yield "\n\n⚠️ Claude declined to answer this question."
    except anthropic.AuthenticationError:
        yield "⚠️ Claude rejected the API key. Update it in Settings (⚙ in the dashboard)."
    except anthropic.RateLimitError:
        yield "⚠️ Rate limited by the Claude API. Wait a moment and try again."
    except anthropic.APIStatusError as e:
        yield f"⚠️ Claude API error {e.status_code}: {e.message}"
    except anthropic.APIConnectionError:
        yield "⚠️ Couldn't reach the Claude API. Check your internet connection."
    except TypeError as e:  # raised by the SDK when no API key or profile can be found
        if "auth" not in str(e).lower() and "api_key" not in str(e).lower():
            raise
        yield "⚠️ No Claude API key found. Add one in Settings (⚙ in the dashboard)."
