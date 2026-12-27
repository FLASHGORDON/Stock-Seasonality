"""What currency a price is in, and how to write it.

London quotes most shares in pence ("GBp" on Yahoo, "GBX" on Trading 212). Prices stay in pence everywhere in the app,
because that's how they're quoted and how orders are priced; only the wording changes: 3836 is "3,836p", not "$3,836".
Not everything in London is in pence, though: some shares and many ETFs trade there in dollars, euros or pounds.
"""
from __future__ import annotations

PENCE = ("GBp", "GBX")
SIGNS = {"USD": "$", "GBP": "£", "EUR": "€"}


def of(ticker: str, info: dict | None = None) -> str:
    """The currency a Yahoo symbol is quoted in; "" for an index, which is points rather than money."""
    from seasonality.market import universe as U
    t = ticker.strip().upper()
    if t.startswith("^"):
        return ""
    if t.endswith("=X"):
        return t[3:6] if len(t) == 8 else "USD"
    if "." not in t:
        return "USD"
    if t in U.UK or t == U.UK_BENCHMARK:
        return "GBp"
    if info is None:
        from seasonality.market import news as N
        info = N.company_info(t)
    return info.get("currency") or ("GBp" if U.is_uk(t) else "USD")


def major(price: float, ccy: str | None) -> float:
    """The price in pounds when it's quoted in pence, for comparing with a budget. Others are unchanged."""
    return price / 100 if ccy in PENCE else price


def fmt(x: float | None, ccy: str | None = "USD", decimals: int = 2) -> str:
    """3836.0, "GBp" -> "3,836p"; 12.5, "USD" -> "$12.50"; 12.5, "INR" -> "12.50 INR"."""
    if x is None or x != x:
        return "–"
    if ccy in PENCE:
        s = f"{x:,.{0 if abs(x) >= 1000 else min(decimals, 1) if abs(x) >= 100 else decimals}f}"
        return (s.rstrip("0").rstrip(".") if "." in s else s) + "p"
    if ccy in SIGNS or ccy is None:
        return f"{'-' if x < 0 else ''}{SIGNS.get(ccy, '$')}{abs(x):,.{decimals}f}"
    return f"{x:,.{decimals}f} {ccy}".strip()
