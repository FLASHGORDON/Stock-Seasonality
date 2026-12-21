"""Plain-language market view for beginners: the widget's Simple mode.

Turns the same data the advanced tabs show (index moves, the VIX, the Overnight market filter, hot stocks by activity,
seasonality picks, headlines) into short sentences for someone who knows almost nothing about investing.

The "today in a nutshell" briefing is written by Claude when an API key or `ant auth login` profile is available,
and falls back to a sentence template otherwise. It is cached for BRIEFING_TTL so the widget doesn't call the API
on every refresh.
"""
from __future__ import annotations

import logging
import threading
import time

import anthropic

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
BRIEFING_TTL = 30 * 60

INDEXES = [
    ("SPY", "S&P 500", "500 of the biggest US companies"),
    ("QQQ", "Nasdaq 100", "100 large companies, mostly tech"),
    ("DIA", "Dow Jones", "30 well-known US companies"),
]
VIX = "^VIX"
QUOTE_SYMBOLS = [s for s, _, _ in INDEXES] + [VIX]


# ---------------------------------------------------------------- market mood
def mood(spy_change: float | None, when: str = "today") -> dict:
    """How the overall market is doing, from the S&P 500's move `when` ("today" or "on its last trading day")."""
    c = spy_change
    if c is None:
        return {"level": "unknown", "emoji": "❔", "title": "No market data yet",
                "text": "We couldn't get today's prices. Try again in a minute."}
    if c >= 1.0:
        level, emoji, title = "great", "🚀", "A strong day for stocks"
    elif c >= 0.3:
        level, emoji, title = "good", "🙂", "A good day for stocks"
    elif c > -0.3:
        level, emoji, title = "calm", "😌", "A quiet day for stocks"
    elif c > -1.0:
        level, emoji, title = "down", "😕", "Stocks are a little down"
    else:
        level, emoji, title = "rough", "🌧️", "A rough day for stocks"
    word = "up" if c >= 0 else "down"
    text = (f"The S&P 500, a basket of 500 of the biggest US companies that most people use to judge "
            f"\"the market\", is {word} {abs(c):.1f}% {when}.")
    if abs(c) < 1.0:
        text += " Moves under 1% are normal on most days."
    return {"level": level, "emoji": emoji, "title": title, "text": text}


def fear(vix: float | None) -> dict:
    """The VIX in plain words: how nervous investors are about the next month."""
    if vix is None:
        return {"vix": None, "label": "Unknown", "text": ""}
    if vix < 15:
        label, text = "Calm", "Investors are relaxed and expect few big swings."
    elif vix < 20:
        label, text = "Normal", "Investors expect the usual ups and downs."
    elif vix < 25:
        label, text = "A bit nervous", "Investors expect more ups and downs than usual."
    elif vix < 35:
        label, text = "Nervous", "Investors are worried; prices may swing a lot."
    else:
        label, text = "Fearful", "Investors are very worried; expect big swings."
    return {"vix": vix, "label": label,
            "text": f"{text} (The VIX \"fear gauge\" is at {vix:.0f}; under 20 is normal.)"}


def trend(tech_ok: bool | None, calm_ok: bool | None) -> dict:
    """The Overnight strategy's market filter in words: tech stocks (QQQ) above their 50-day average, VIX under 25."""
    if tech_ok is None or calm_ok is None:
        return {"up": None, "text": ""}
    if tech_ok and calm_ok:
        return {"up": True, "text": "Zooming out to the last couple of months, prices have mostly been rising and "
                                    "investors aren't panicking: a healthy backdrop."}
    if not tech_ok and not calm_ok:
        why = "tech stocks are below their average of the last 50 days, and investors are nervous"
    elif not tech_ok:
        why = "tech stocks are still below their average of the last 50 days, even after today"
    else:
        why = "investors are nervous about the weeks ahead"
    return {"up": False, "text": f"Zooming out, the bigger picture is shakier: {why}. One day doesn't make a trend."}


def session_text(clock: dict) -> str:
    phase = clock.get("phase")
    if phase in ("open", "closing"):
        return "The US stock market is open now (9:30 am–4 pm New York time)."
    if phase == "pre":
        return "The US stock market hasn't opened yet today; it opens at 9:30 am New York time."
    return "The US stock market is closed now; these are the latest prices from its last session."


# ---------------------------------------------------------------- stocks in plain words
def _name(row: dict) -> str:
    return row.get("name") or row.get("symbol") or row.get("ticker") or "This company"


def hot_text(row: dict, when: str = "today") -> str:
    """One hot-by-activity stock in a sentence or two."""
    name, c, rvol = _name(row), row.get("change_pct") or 0.0, row.get("rvol") or 0.0
    word = "up" if c >= 0 else "down"
    s = f"{name} is {word} {abs(c):.1f}% {when}"
    s += " — a big move for one day." if abs(c) >= 8 else "."
    if rvol >= 2:
        s += f" About {rvol:.0f}× more of its shares changed hands than on a normal day, so lots of people are trading it."
    elif rvol >= 1.5:
        s += " More of its shares are trading than usual."
    if row.get("earnings_today"):
        s += " It shared its latest quarterly results, which often causes big moves."
    return s


def pick_text(row: dict) -> str:
    """One seasonality pick in a sentence or two."""
    name, exp, prob = _name(row), row.get("expected_20d"), row.get("prob_up_20d")
    s = f"In past years, {name} has often done well around this time of year."
    if isinstance(exp, (int, float)) and isinstance(prob, (int, float)):
        s += f" Our estimate for the next month: {exp:+.1f}%, with about a {round(prob)}% chance of going up."
    return s


# ---------------------------------------------------------------- briefing
INSTRUCTIONS = """You write a 2-3 sentence "today in a nutshell" market update for a desktop widget read by people \
who know almost nothing about investing (think: a curious teenager). Use the facts and headlines given; don't add \
prices, events or numbers that aren't there. Explain any finance word you use in a few plain words, or avoid it. \
Mention at most two companies. Be calm and neutral: never tell the reader to buy or sell, and don't predict the \
future. Plain text only: no headings, lists, markdown or emoji. Stay under 70 words."""

_briefing: dict = {"at": 0.0, "value": None}
_briefing_lock = threading.Lock()


def facts_text(market: dict, hot: list[dict], picks: list[dict] | None, headlines: list[dict]) -> str:
    lines = [session_text(market["clock"])]
    for ix in market["indexes"]:
        if ix.get("change_pct") is not None:
            lines.append(f"{ix['name']} ({ix['about']}): {ix['change_pct']:+.2f}% {market['when']}")
    if market["fear"]["vix"] is not None:
        lines.append(f"VIX fear gauge: {market['fear']['vix']:.1f} ({market['fear']['label']})")
    if market["trend"]["up"] is not None:
        lines.append("Longer trend: " + market["trend"]["text"])
    if hot:
        lines.append(f"Unusually busy stocks {market['when']}: " + "; ".join(
            f"{h['name']} ({h['symbol']}) {h['change_pct']:+.1f}% on {h['rvol']:.1f}x normal volume" for h in hot[:6]))
    if picks:
        lines.append("Stocks that have tended to rise this time of year: " + ", ".join(p["name"] for p in picks[:5]))
    if headlines:
        lines.append("Latest headlines:\n" + "\n".join(f"- {h['title']} ({', '.join(h['symbols'])})" for h in headlines[:12]))
    return "\n".join(lines)


def template_briefing(market: dict, hot: list[dict]) -> str:
    """Fallback when Claude isn't available: mood + biggest mover, in two sentences."""
    s = market["mood"]["text"]
    if hot:
        top = max(hot[:6], key=lambda h: abs(h.get("change_pct") or 0))
        s += f" The biggest mover among the busiest stocks is {top['name']}, " \
             f"{'up' if top['change_pct'] >= 0 else 'down'} {abs(top['change_pct']):.0f}%."
    return s


def _ask_claude(facts: str) -> str | None:
    try:
        client = anthropic.Anthropic()
        msg = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "low"},  # a short summary of given facts; no deep reasoning needed
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if Opus declines on policy grounds, the API retries on a fallback model
            system=INSTRUCTIONS,
            messages=[{"role": "user", "content": f"<facts>\n{facts}\n</facts>\n\nWrite the update."}],
        )
    except anthropic.AuthenticationError:
        log.warning("Simple-mode briefing: Claude rejected the API key")
        return None
    except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        log.warning("Simple-mode briefing failed: %s", e)
        return None
    except TypeError as e:  # raised by the SDK when no API key or profile can be found
        if "auth" not in str(e).lower() and "api_key" not in str(e).lower():
            raise
        return None
    if msg.stop_reason == "refusal":
        return None
    text = " ".join(b.text for b in msg.content if b.type == "text").strip()
    return text or None


def briefing(market: dict, hot: list[dict], picks: list[dict] | None, headlines: list[dict]) -> dict:
    """{"text", "source": "claude" | "auto"}; Claude's version is reused for BRIEFING_TTL."""
    with _briefing_lock:
        cached = _briefing["value"] if time.time() - _briefing["at"] < BRIEFING_TTL else None
    if cached:
        return cached
    text = _ask_claude(facts_text(market, hot, picks, headlines))
    value = {"text": text, "source": "claude"} if text else {"text": template_briefing(market, hot), "source": "auto"}
    with _briefing_lock:
        # Cache the template too, but only briefly, so a key added later is picked up within a few minutes.
        _briefing.update(at=time.time() if text else time.time() - BRIEFING_TTL + 5 * 60, value=value)
    return value


# ---------------------------------------------------------------- assembled view
def when_text(quotes: dict[str, dict], clock: dict) -> str:
    """ "today" if the latest prices are from today's session, else "on its last trading day" (weekends, holidays)."""
    as_of = (quotes.get("SPY") or {}).get("as_of")
    day = as_of.date().isoformat() if hasattr(as_of, "date") else None
    return "today" if day is None or day == clock.get("today") else "on its last trading day"


def market_view(quotes: dict[str, dict], clock: dict, market: dict) -> dict:
    """`market` is the Overnight plan's market filter (risk_on, qqq_ok, vix_ok)."""
    spy = (quotes.get("SPY") or {}).get("change_pct")
    vix = (quotes.get(VIX) or {}).get("price")
    when = when_text(quotes, clock)
    return {
        "clock": clock,
        "when": when,
        "session": session_text(clock),
        "mood": mood(spy, when),
        "fear": fear(vix),
        "trend": trend(market.get("qqq_ok"), market.get("vix_ok")),
        "indexes": [{"symbol": s, "name": n, "about": a, "price": (quotes.get(s) or {}).get("price"),
                     "change_pct": (quotes.get(s) or {}).get("change_pct")} for s, n, a in INDEXES],
    }
