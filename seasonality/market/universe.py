"""Ticker universe and interactive ticker lookup/confirmation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import re

import yfinance as yf

# ticker -> (name, sector). Sector is used to pick "related" peers without extra API calls.
MAG7 = {
    "AAPL": ("Apple", "Technology"),
    "MSFT": ("Microsoft", "Technology"),
    "GOOGL": ("Alphabet", "Communication Services"),
    "AMZN": ("Amazon", "Consumer Cyclical"),
    "NVDA": ("NVIDIA", "Technology"),
    "META": ("Meta Platforms", "Communication Services"),
    "TSLA": ("Tesla", "Consumer Cyclical"),
}

# Publicly listed US private-equity / alternative-asset managers.
PRIVATE_EQUITY = {
    "BX": ("Blackstone", "Financial Services"),
    "KKR": ("KKR & Co.", "Financial Services"),
    "APO": ("Apollo Global Management", "Financial Services"),
    "CG": ("Carlyle Group", "Financial Services"),
    "ARES": ("Ares Management", "Financial Services"),
    "TPG": ("TPG Inc.", "Financial Services"),
    "OWL": ("Blue Owl Capital", "Financial Services"),
    "BAM": ("Brookfield Asset Management", "Financial Services"),
}

# Other large-cap US companies outside the Mag 7.
MEGA_CAP = {
    "AVGO": ("Broadcom", "Technology"),
    "BRK-B": ("Berkshire Hathaway", "Financial Services"),
    "JPM": ("JPMorgan Chase", "Financial Services"),
    "LLY": ("Eli Lilly", "Healthcare"),
    "V": ("Visa", "Financial Services"),
    "MA": ("Mastercard", "Financial Services"),
    "WMT": ("Walmart", "Consumer Defensive"),
    "COST": ("Costco", "Consumer Defensive"),
    "XOM": ("Exxon Mobil", "Energy"),
    "UNH": ("UnitedHealth", "Healthcare"),
    "ORCL": ("Oracle", "Technology"),
    "NFLX": ("Netflix", "Communication Services"),
}

# Extra liquid US large caps, used only to widen the Stock picks search.
PICK_EXTRAS = {
    "AMD": ("Advanced Micro Devices", "Technology"),
    "ADBE": ("Adobe", "Technology"),
    "CRM": ("Salesforce", "Technology"),
    "CSCO": ("Cisco", "Technology"),
    "INTC": ("Intel", "Technology"),
    "QCOM": ("Qualcomm", "Technology"),
    "TXN": ("Texas Instruments", "Technology"),
    "IBM": ("IBM", "Technology"),
    "NOW": ("ServiceNow", "Technology"),
    "PLTR": ("Palantir", "Technology"),
    "MU": ("Micron", "Technology"),
    "AMAT": ("Applied Materials", "Technology"),
    "BAC": ("Bank of America", "Financial Services"),
    "GS": ("Goldman Sachs", "Financial Services"),
    "MS": ("Morgan Stanley", "Financial Services"),
    "AXP": ("American Express", "Financial Services"),
    "JNJ": ("Johnson & Johnson", "Healthcare"),
    "ABBV": ("AbbVie", "Healthcare"),
    "MRK": ("Merck", "Healthcare"),
    "PFE": ("Pfizer", "Healthcare"),
    "TMO": ("Thermo Fisher", "Healthcare"),
    "ISRG": ("Intuitive Surgical", "Healthcare"),
    "PG": ("Procter & Gamble", "Consumer Defensive"),
    "KO": ("Coca-Cola", "Consumer Defensive"),
    "PEP": ("PepsiCo", "Consumer Defensive"),
    "HD": ("Home Depot", "Consumer Cyclical"),
    "MCD": ("McDonald's", "Consumer Cyclical"),
    "NKE": ("Nike", "Consumer Cyclical"),
    "DIS": ("Disney", "Communication Services"),
    "CVX": ("Chevron", "Energy"),
    "CAT": ("Caterpillar", "Industrials"),
    "GE": ("GE Aerospace", "Industrials"),
    "BA": ("Boeing", "Industrials"),
    "UBER": ("Uber", "Technology"),
}

# Front-month futures on Yahoo (continuous contracts, so roll days can show small jumps).
COMMODITIES = {
    "CL=F": ("Crude oil (WTI)", "Energy commodity"),
    "BZ=F": ("Brent crude oil", "Energy commodity"),
    "NG=F": ("Natural gas", "Energy commodity"),
    "RB=F": ("RBOB gasoline", "Energy commodity"),
    "GC=F": ("Gold", "Precious metal"),
    "SI=F": ("Silver", "Precious metal"),
    "PL=F": ("Platinum", "Precious metal"),
    "PA=F": ("Palladium", "Precious metal"),
    "HG=F": ("Copper", "Industrial metal"),
    "ZC=F": ("Corn", "Agricultural commodity"),
    "ZW=F": ("Wheat", "Agricultural commodity"),
    "ZS=F": ("Soybeans", "Agricultural commodity"),
    "KC=F": ("Coffee", "Agricultural commodity"),
}

BENCHMARKS = {"SPY": ("S&P 500 ETF", "Index"), "QQQ": ("Nasdaq-100 ETF", "Index")}

GROUPS = {"mag7": MAG7, "pe": PRIVATE_EQUITY, "mega": MEGA_CAP, "commodities": COMMODITIES}


def group_tickers(group: str) -> dict[str, tuple[str, str]]:
    if group == "all":
        return {**MAG7, **PRIVATE_EQUITY, **MEGA_CAP, **COMMODITIES}
    return GROUPS[group]


def all_known() -> dict[str, tuple[str, str]]:
    return {**MAG7, **PRIVATE_EQUITY, **MEGA_CAP, **PICK_EXTRAS, **COMMODITIES, **BENCHMARKS}


def related_tickers(ticker: str, sector: str | None) -> list[str]:
    """Mag 7 plus any universe names sharing the ticker's group or sector. Commodities compare to each other."""
    peers = list(COMMODITIES) if ticker in COMMODITIES else list(MAG7)
    for group in (PRIVATE_EQUITY, MEGA_CAP):
        if ticker in group:
            peers += list(group)
    if sector:
        peers += [t for t, (_, s) in {**PRIVATE_EQUITY, **MEGA_CAP}.items() if s == sector]
    seen, out = set(), []
    for t in peers:
        if t != ticker and t not in seen:
            seen.add(t)
            out.append(t)
    return out


@dataclass
class Company:
    ticker: str
    name: str
    sector: str | None = None
    industry: str | None = None
    quote_type: str | None = None


# Words people type for commodities, mapped to Yahoo's front-month futures.
COMMODITY_ALIASES = {
    "gold": "GC=F", "silver": "SI=F", "platinum": "PL=F", "palladium": "PA=F", "copper": "HG=F",
    "oil": "CL=F", "crude": "CL=F", "crude oil": "CL=F", "wti": "CL=F", "brent": "BZ=F", "brent crude": "BZ=F",
    "natural gas": "NG=F", "gas": "NG=F", "gasoline": "RB=F", "corn": "ZC=F", "wheat": "ZW=F",
    "soybeans": "ZS=F", "soybean": "ZS=F", "coffee": "KC=F", "bitcoin": "BTC-USD", "ethereum": "ETH-USD",
}
CURRENCIES = {"USD", "EUR", "GBP", "INR", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY", "HKD", "SGD", "SEK", "NOK", "DKK",
              "ZAR", "MXN", "BRL", "KRW", "TRY", "AED", "SAR", "PLN", "THB", "IDR", "MYR", "PHP", "ILS", "CZK", "HUF"}
_PAIR = re.compile(r"^([A-Z]{3})\s*(?:/|-|TO|IN|\s)?\s*([A-Z]{3})(?:=X)?$")


def alias(query: str) -> str | None:
    """A Yahoo symbol for plain words: "gold" -> GC=F, "GBP to INR" / "gbpinr" / "GBP/INR" -> GBPINR=X."""
    q = " ".join(query.strip().lower().split())
    if q in COMMODITY_ALIASES:
        return COMMODITY_ALIASES[q]
    m = _PAIR.match(q.upper())
    if m and m[1] in CURRENCIES and m[2] in CURRENCIES and m[1] != m[2]:
        return f"{m[1]}{m[2]}=X"
    return None


KIND = {"CURRENCY": "currency", "FUTURE": "commodity", "INDEX": "index", "CRYPTOCURRENCY": "crypto",
        "ETF": "ETF", "EQUITY": "stock", "MUTUALFUND": "fund"}


def lookup(ticker: str) -> Company | None:
    """Return company info if Yahoo knows the symbol and it has price history.
    Plain words for commodities and currency pairs ("gold", "GBP to INR") resolve to their Yahoo symbols."""
    ticker = alias(ticker) or ticker.strip().upper()
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}
    name = info.get("longName") or info.get("shortName")
    if not name:
        return None
    return Company(ticker, name, info.get("sector"), info.get("industry"), info.get("quoteType"))


def search(query: str, limit: int = 8) -> list[Company]:
    """Stocks, ETFs, commodities (futures), currency pairs, indexes and crypto matching the words."""
    try:
        quotes = yf.Search(query, max_results=limit).quotes
    except Exception:
        quotes = []
    out = [
        Company(q["symbol"], q.get("longname") or q.get("shortname") or q["symbol"],
                q.get("sector"), q.get("industry"), q.get("quoteType"))
        for q in quotes
        if q.get("symbol") and q.get("quoteType") in KIND
    ]
    hit = alias(query)
    if hit and all(c.ticker != hit for c in out):
        name, sector = all_known().get(hit, (hit, None))
        qt = "CURRENCY" if hit.endswith("=X") else "CRYPTOCURRENCY" if hit.endswith("-USD") else "FUTURE"
        out.insert(0, Company(hit, name if name != hit else f"{hit[:3]}/{hit[3:6]}" if qt == "CURRENCY" else hit,
                              sector, None, qt))
    return out


def confirm_ticker(query: str, ask: Callable[[str], str] = input) -> Company | None:
    """Resolve a ticker or company name and have the user confirm it.

    Tries the input as a symbol first; if that fails or the user says no, shows search
    matches to pick from. Returns None if the user gives up.
    """
    query = query.strip()
    company = lookup(query) if query and " " not in query else None
    if company:
        extra = f" — {company.sector}" if company.sector else ""
        if ask(f"Did you mean {company.name} ({company.ticker}){extra}? [Y/n] ").strip().lower() in ("", "y", "yes"):
            return company

    matches = [c for c in search(query) if not company or c.ticker != company.ticker]
    if not matches:
        print(f"No other matches found for '{query}'.")
        return None
    print("Possible matches:")
    for i, c in enumerate(matches, 1):
        print(f"  {i}. {c.ticker:<8} {c.name} ({c.quote_type})")
    choice = ask("Pick a number (or press Enter to cancel): ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(matches):
        return None
    picked = matches[int(choice) - 1]
    # Search results lack sector for some symbols; fill from .info when we can.
    return lookup(picked.ticker) or picked
