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

# Large companies on the London Stock Exchange, all quoted in pence (see currency.py). Compass (CPG.L) and IHG are left
# out: London now quotes them in dollars, and Yahoo's Compass history mixes the two currencies.
UK = {
    "SHEL.L": ("Shell", "Energy"),
    "BP.L": ("BP", "Energy"),
    "AZN.L": ("AstraZeneca", "Healthcare"),
    "GSK.L": ("GSK", "Healthcare"),
    "HLN.L": ("Haleon", "Healthcare"),
    "SN.L": ("Smith & Nephew", "Healthcare"),
    "HSBA.L": ("HSBC", "Financial Services"),
    "BARC.L": ("Barclays", "Financial Services"),
    "LLOY.L": ("Lloyds Banking Group", "Financial Services"),
    "NWG.L": ("NatWest", "Financial Services"),
    "STAN.L": ("Standard Chartered", "Financial Services"),
    "LSEG.L": ("London Stock Exchange Group", "Financial Services"),
    "AV.L": ("Aviva", "Financial Services"),
    "LGEN.L": ("Legal & General", "Financial Services"),
    "PRU.L": ("Prudential", "Financial Services"),
    "ADM.L": ("Admiral", "Financial Services"),
    "III.L": ("3i Group", "Financial Services"),
    "ULVR.L": ("Unilever", "Consumer Defensive"),
    "DGE.L": ("Diageo", "Consumer Defensive"),
    "BATS.L": ("British American Tobacco", "Consumer Defensive"),
    "IMB.L": ("Imperial Brands", "Consumer Defensive"),
    "RKT.L": ("Reckitt", "Consumer Defensive"),
    "TSCO.L": ("Tesco", "Consumer Defensive"),
    "SBRY.L": ("Sainsbury's", "Consumer Defensive"),
    "ABF.L": ("Associated British Foods", "Consumer Defensive"),
    "MKS.L": ("Marks & Spencer", "Consumer Cyclical"),
    "NXT.L": ("Next", "Consumer Cyclical"),
    "JD.L": ("JD Sports", "Consumer Cyclical"),
    "KGF.L": ("Kingfisher", "Consumer Cyclical"),
    "BRBY.L": ("Burberry", "Consumer Cyclical"),
    "WTB.L": ("Whitbread", "Consumer Cyclical"),
    "PSN.L": ("Persimmon", "Consumer Cyclical"),
    "TW.L": ("Taylor Wimpey", "Consumer Cyclical"),
    "BTRW.L": ("Barratt Redrow", "Consumer Cyclical"),
    "RR.L": ("Rolls-Royce", "Industrials"),
    "BA.L": ("BAE Systems", "Industrials"),
    "REL.L": ("RELX", "Industrials"),
    "EXPN.L": ("Experian", "Industrials"),
    "IAG.L": ("International Airlines Group", "Industrials"),
    "EZJ.L": ("easyJet", "Industrials"),
    "HLMA.L": ("Halma", "Industrials"),
    "BNZL.L": ("Bunzl", "Industrials"),
    "RIO.L": ("Rio Tinto", "Basic Materials"),
    "GLEN.L": ("Glencore", "Basic Materials"),
    "AAL.L": ("Anglo American", "Basic Materials"),
    "ANTO.L": ("Antofagasta", "Basic Materials"),
    "NG.L": ("National Grid", "Utilities"),
    "SSE.L": ("SSE", "Utilities"),
    "CNA.L": ("Centrica", "Utilities"),
    "UU.L": ("United Utilities", "Utilities"),
    "SVT.L": ("Severn Trent", "Utilities"),
    "VOD.L": ("Vodafone", "Communication Services"),
    "BT-A.L": ("BT Group", "Communication Services"),
    "WPP.L": ("WPP", "Communication Services"),
    "ITV.L": ("ITV", "Communication Services"),
    "INF.L": ("Informa", "Communication Services"),
    "SGE.L": ("Sage Group", "Technology"),
    "LAND.L": ("Land Securities", "Real Estate"),
    "SGRO.L": ("Segro", "Real Estate"),
}
UK_BENCHMARK = "ISF.L"      # an ETF rather than ^FTSE, so its returns include dividends like every other price here (and SPY's)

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

GROUPS = {"mag7": MAG7, "pe": PRIVATE_EQUITY, "mega": MEGA_CAP, "uk": UK, "commodities": COMMODITIES}


def group_tickers(group: str) -> dict[str, tuple[str, str]]:
    if group == "all":
        return {**MAG7, **PRIVATE_EQUITY, **MEGA_CAP, **COMMODITIES}
    return GROUPS[group]


def all_known() -> dict[str, tuple[str, str]]:
    return {**MAG7, **PRIVATE_EQUITY, **MEGA_CAP, **PICK_EXTRAS, **UK, **COMMODITIES, **BENCHMARKS,
            UK_BENCHMARK: ("FTSE 100 ETF", "Index")}


def is_uk(ticker: str) -> bool:
    return ticker.upper().endswith(".L")


def benchmark(ticker: str) -> tuple[str, str]:
    """(ticker, name) of the market a stock is compared with."""
    return (UK_BENCHMARK, "FTSE 100") if is_uk(ticker) else ("SPY", "S&P 500")


# How headlines name companies whose usual name is also an everyday word, or that go by something else. Case matters here.
_UK_NAMED = {
    "NXT.L": r"(?:NEXT|Next) plc|Next's|(?:retailer|chain|giant) Next\b|Next (?:boss|shares|sales|chief)",
    "SGE.L": r"Sage Group|Sage (?:shares|boss|chief)|software (?:firm|group|giant) Sage\b",
    "ADM.L": r"Admiral (?:Group|shares|boss|chief)|insurer Admiral\b",
    "BP.L": r"\bBP\b", "SSE.L": r"\bSSE\b", "ITV.L": r"\bITV\b", "WPP.L": r"\bWPP\b", "GSK.L": r"\bGSK\b|\bGlaxo",
    "SHEL.L": r"\bShell\b(?! (?:company|companies|firm|game|script))",
    "KGF.L": r"\bKingfisher\b|\bB&Q\b|\bScrewfix\b", "WTB.L": r"\bWhitbread\b|\bPremier Inn\b",
    "IAG.L": r"\bIAG\b|\bBritish Airways\b|International (?:Consolidated )?Airlines Group", "ABF.L": r"Associated British Foods|\bPrimark\b",
    "LLOY.L": r"Lloyds Bank|\bLloyds\b(?! (?:of|Register|Pharmacy))", "LSEG.L": r"\bLSEG\b|London Stock Exchange Group",
    "BT-A.L": r"\bBT Group\b|\bBT\b|\bOpenreach\b", "RKT.L": r"\bReckitt\b", "III.L": r"\b3i Group\b|\b3i\b",
    "PRU.L": r"\bPrudential\b(?! (?:Financial|Regulation|Regulatory))", "MKS.L": r"Marks (?:&|and) Spencer|\bM&S\b",
    "BATS.L": r"British American Tobacco|\bBAT\b", "SBRY.L": r"\bSainsbury", "LAND.L": r"\bLandsec\b|Land Securities",
}
_SUFFIX = re.compile(r"(?:,? (?:plc|p\.l\.c\.?|public limited company|limited|ltd\.?|holdings?|group|ord|s\.a\.|se|n\.v\.))+$", re.I)


def uk_pattern(ticker: str, name: str | None = None) -> re.Pattern | None:
    """What a headline naming this London company looks like. None when it can't be told (no name, or a very short one)."""
    t = ticker.upper()
    if not is_uk(t):
        return None
    if t in _UK_NAMED:
        return re.compile(_UK_NAMED[t])
    name = UK[t][0] if t in UK else _SUFFIX.sub("", re.sub(r"^The ", "", (name or "").strip()))
    return re.compile(rf"\b{re.escape(name)}\b") if len(name) >= 4 else None


_EVERYDAY = {"NXT.L", "SGE.L", "ADM.L"}     # next, sage, admiral


def uk_named(text: str) -> list[str]:
    """The app's UK companies that a question names, in any case unless the name is an everyday word."""
    return [t for t, (name, _) in UK.items() if (t in _UK_NAMED and uk_pattern(t).search(text))
            or (t not in _EVERYDAY and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I))]


def related_tickers(ticker: str, sector: str | None) -> list[str]:
    """Mag 7 plus any universe names sharing the ticker's group or sector. Commodities compare to each other."""
    if is_uk(ticker):       # the UK's biggest, then its own sector
        same = [t for t, (_, s) in UK.items() if s == sector]
        return [t for t in dict.fromkeys(["SHEL.L", "AZN.L", "HSBA.L", "ULVR.L", "RIO.L", *same]) if t != ticker]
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
# "tesco" -> TSCO.L. Names of up to four letters stay out: BP and GSK are also their New York tickers.
_UK_ALIASES = {n.lower(): t for t, (n, _) in UK.items() if len(n) > 4} | {"ftse": "^FTSE", "ftse 100": "^FTSE"}
CURRENCIES = {"USD", "EUR", "GBP", "INR", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY", "HKD", "SGD", "SEK", "NOK", "DKK",
              "ZAR", "MXN", "BRL", "KRW", "TRY", "AED", "SAR", "PLN", "THB", "IDR", "MYR", "PHP", "ILS", "CZK", "HUF"}
_PAIR = re.compile(r"^([A-Z]{3})\s*(?:/|-|TO|IN|\s)?\s*([A-Z]{3})(?:=X)?$")


def alias(query: str) -> str | None:
    """A Yahoo symbol for plain words: "gold" -> GC=F, "GBP to INR" / "gbpinr" / "GBP/INR" -> GBPINR=X."""
    q = " ".join(query.strip().lower().split())
    if q in COMMODITY_ALIASES:
        return COMMODITY_ALIASES[q]
    if q in _UK_ALIASES:
        return _UK_ALIASES[q]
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
        qt = "CURRENCY" if hit.endswith("=X") else "EQUITY" if is_uk(hit) else "INDEX" if hit[0] == "^" else "CRYPTOCURRENCY" if hit.endswith("-USD") else "FUTURE"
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
