"""Ticker universe and interactive ticker lookup/confirmation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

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


def lookup(ticker: str) -> Company | None:
    """Return company info if Yahoo knows the symbol and it has price history."""
    ticker = ticker.strip().upper()
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}
    name = info.get("longName") or info.get("shortName")
    if not name:
        return None
    return Company(ticker, name, info.get("sector"), info.get("industry"), info.get("quoteType"))


def search(query: str, limit: int = 8) -> list[Company]:
    try:
        quotes = yf.Search(query, max_results=limit).quotes
    except Exception:
        return []
    return [
        Company(q["symbol"], q.get("longname") or q.get("shortname") or q["symbol"],
                q.get("sector"), q.get("industry"), q.get("quoteType"))
        for q in quotes
        if q.get("symbol") and q.get("quoteType") in ("EQUITY", "ETF", "FUTURE")
    ]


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
