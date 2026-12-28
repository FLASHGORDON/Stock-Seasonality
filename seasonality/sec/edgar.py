"""SEC EDGAR data for the app: company fundamentals (for the Buy-the-dip check) and investors' 13F holdings.

The parsing is the trader-skill pack's tested code (seasonality/sec/). This module adds:
  * the SEC contact. SEC asks every program to send a User-Agent with a real name and email; the user enters it
    in Settings (SEC_USER_AGENT). Without it nothing here calls SEC, and callers get status "no_contact".
  * a disk cache under cache/sec/, sized to how often each source changes, so the picks ranking doesn't download
    megabytes of company facts every 15 minutes.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import threading
import time
from datetime import date, timedelta

from seasonality.config.paths import CACHE_DIR
from seasonality.sec import edgar13f as E
from seasonality.sec import facts as FX

log = logging.getLogger(__name__)
SEC_CACHE = CACHE_DIR / "sec"
DAY = 24 * 3600
TTL = {"company_tickers": 7 * DAY, "companyfacts": DAY, "submissions": 6 * 3600, "search": DAY, "archive": 30 * DAY}
NO_CONTACT = ("Add your name and email under ⚙ Settings → SEC contact. SEC requires them on every request, "
              "so SEC filings stay off until then.")

# 8-K items that should stop a "buy the dip" call: the business or its numbers may have changed.
RED_FLAG_ITEMS = {
    "1.03": "bankruptcy or receivership",
    "1.05": "material cybersecurity incident",
    "2.06": "material impairment",
    "3.01": "delisting notice or failure to meet listing rules",
    "4.02": "past financial statements no longer reliable",
}
# Worth showing, not a reason to block.
NOTABLE_ITEMS = {"2.02": "earnings results", "5.02": "a director or officer left or joined",
                 "2.01": "an acquisition or sale completed", "1.01": "a material agreement"}
FLAG_DAYS = 120


def contact() -> str | None:
    """The SEC User-Agent ("Name email") from Settings or the shell, or None if missing or a placeholder."""
    ua = (os.environ.get("SEC_USER_AGENT") or "").strip()
    return ua if ua and "@" in ua and E.PLACEHOLDER not in ua else None


def _kind(url: str) -> str:
    if "company_tickers" in url:
        return "company_tickers"
    if "companyfacts" in url:
        return "companyfacts"
    if "submissions" in url:
        return "submissions"
    if "efts.sec.gov" in url:
        return "search"
    return "archive"  # filed documents never change


class CachedFetcher(E.Fetcher):
    """edgar13f's fetcher with a disk cache (gzip) in front of every SEC GET."""

    _lock = threading.Lock()  # one SEC call at a time across the app's threads: stays far under 10 requests/s

    def get(self, url, sec=True):
        kind = _kind(url)
        path = SEC_CACHE / kind / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".gz")
        if path.exists() and time.time() - path.stat().st_mtime < TTL[kind]:
            return gzip.decompress(path.read_bytes())
        with self._lock:
            try:
                data = super().get(url, sec=sec)
            except E.EdgarError:
                if path.exists():  # SEC down or rate-limited: a stale copy beats nothing
                    log.warning("SEC unavailable for %s; using cached copy", url)
                    return gzip.decompress(path.read_bytes())
                raise
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(data))
        return data

    def fresh(self, url: str) -> bytes:
        """Straight from SEC, not kept: for seasonality/filings, which stores the text itself."""
        with self._lock:
            return E.Fetcher.get(self, url)


def fetcher() -> CachedFetcher | None:
    ua = contact()
    return CachedFetcher(ua) if ua else None


def is_company_symbol(symbol: str) -> bool:
    """Only plain US tickers can have SEC filings: no currencies (=X), futures (=F), indexes (^) or foreign suffixes."""
    return not any(c in symbol for c in "=^.")  # Yahoo writes share classes with a dash (BRK-B); a dot is a foreign listing


def _ciks(f: CachedFetcher) -> dict[str, tuple[str, str]]:
    data = f.get_json(FX.TICKERS_URL)
    out = {}
    for v in data.values():
        out.setdefault(v["ticker"].upper().replace(".", "-"), (str(v["cik_str"]).zfill(10), FX.clean_title(v.get("title"))))
    return out


# ---------------------------------------------------------------- company fundamentals
def _filings(submissions: dict, cik: str, days: int = FLAG_DAYS, asof: date | None = None) -> list[dict]:
    """Recent 8-Ks with their item numbers, newest first. With `asof`, only those filed before that day."""
    rec = submissions.get("filings", {}).get("recent", {})
    since = ((asof or date.today()) - timedelta(days=days)).isoformat()
    before = asof.isoformat() if asof else "9999"
    out = []
    for i, form in enumerate(rec.get("form", [])):
        if form not in ("8-K", "8-K/A") or not since <= rec["filingDate"][i] < before:
            continue
        items = [x.strip() for x in (rec.get("items", [""] * (i + 1))[i] or "").split(",") if x.strip()]
        acc = rec["accessionNumber"][i]
        out.append({"form": form, "filed": rec["filingDate"][i], "items": items,
                    "red_flags": [f"{x} {RED_FLAG_ITEMS[x]}" for x in items if x in RED_FLAG_ITEMS],
                    "notable": [f"{x} {NOTABLE_ITEMS[x]}" for x in items if x in NOTABLE_ITEMS],
                    "url": FX.ARCHIVE_URL % (int(cik), acc.replace("-", "")) + rec["primaryDocument"][i]})
    return out


def _filed_before(companyfacts: dict, day: str) -> dict:
    """Company facts as they stood before `day`: later filings, and the restated figures in them, left out."""
    gaap = companyfacts.get("facts", {}).get("us-gaap", {})
    return {**companyfacts, "facts": {"us-gaap": {
        name: {**node, "units": {u: [x for x in xs if x.get("filed", "9999") < day] for u, xs in node.get("units", {}).items()}}
        for name, node in gaap.items()}}}


RNS_URL = "https://www.investegate.co.uk/company/%s"     # a link for the reader; the app doesn't fetch it


def fundamentals(symbol: str, asof: date | None = None) -> dict:
    """The latest quarter from the company's SEC filings, plus 8-K red flags from the last 120 days.
    With `asof`, what the filings said before that day (for backtests).

    status: ok | no_contact | not_company | not_found | error. Never raises.
    """
    symbol = symbol.strip().upper()
    if symbol.endswith(".L"):
        return {"status": "not_company", "note": "UK companies report through London's RNS announcements rather than the SEC, so "
                "filings aren't checked here.", "rns": RNS_URL % symbol[:-2].replace("-", ".")}
    if not is_company_symbol(symbol):
        return {"status": "not_company", "note": "Not a US-listed company, so there are no SEC filings to check."}
    f = fetcher()
    if f is None:
        return {"status": "no_contact", "note": NO_CONTACT}
    try:
        hit = _ciks(f).get(symbol)
        if hit is None:
            return {"status": "not_found", "note": f"{symbol} doesn't file with the SEC (an ETF, fund or foreign listing)."}
        cik, name = hit
        sub = f.get_json(E.SUBMISSIONS % cik)
        filings = _filings(sub, cik, asof=asof)
        try:
            facts = f.get_json(FX.FACTS_URL % cik)
            res = FX.analyse(_filed_before(facts, asof.isoformat()) if asof else facts, quarters=5, name=name)
        except (FX.FactsError, E.EdgarError) as e:
            res = {"rows": [], "ttm": {}, "error": str(e)}
        cur = res["rows"][0] if res["rows"] else {}
        prev_year = next((r for r in res["rows"][1:] if r.get("end", "") <= _minus_days(cur.get("end"), 330)), {})
        return {
            "status": "ok", "cik": cik, "name": name,
            "period_end": cur.get("end"), "fiscal": (cur.get("fiscal") or "").strip(), "form": cur.get("form"),
            "derived": cur.get("derived"),
            "revenue": cur.get("revenue"), "revenue_yoy": cur.get("revenue_yoy"),
            "net_income": cur.get("net_income"), "net_income_yoy": cur.get("net_income_yoy"),
            "eps": cur.get("eps_diluted"), "eps_yoy": cur.get("eps_yoy"),
            "operating_margin": cur.get("operating_margin"),
            "operating_margin_year_ago": prev_year.get("operating_margin"),
            "gross_margin": cur.get("gross_margin"), "net_margin": cur.get("net_margin"),
            "filings": filings,
            "red_flags": [{"filed": x["filed"], "flag": fl, "url": x["url"]} for x in filings for fl in x["red_flags"]],
            "facts_error": res.get("error"),
            "source": f"SEC EDGAR (CIK {cik})",
        }
    except E.EdgarError as e:
        log.warning("SEC fundamentals for %s failed: %s", symbol, e)
        return {"status": "error", "note": f"Couldn't read SEC filings: {e}"}


def _minus_days(iso: str | None, days: int) -> str:
    return (date.fromisoformat(iso) - timedelta(days=days)).isoformat() if iso else ""


# ---------------------------------------------------------------- investors (13F)
def search_investors(query: str, limit: int = 12) -> dict:
    """Well-known filers bundled with trader-copycat first, then every EDGAR filer whose name matches."""
    query = query.strip()
    bundled = [{"cik": x["cik"], "name": x["name"], "person": x.get("person", ""), "known": True,
                "last_13f": x.get("last_13f")} for x in E.find_bundled(query)]
    out, note = list(bundled), None
    f = fetcher()
    if f is None:
        note = NO_CONTACT
    elif len(query) >= 3:
        try:
            seen = {x["cik"] for x in out}
            for x in E.search_sec(f, query):
                if x["cik"] not in seen:
                    seen.add(x["cik"])
                    out.append({"cik": x["cik"], "name": x["name"], "person": "", "known": False})
        except E.EdgarError as e:
            note = f"SEC search unavailable: {e}"
    return {"results": out[:limit], "note": note}


def investor_holdings(cik: str, top: int = 30) -> dict:
    """The newest 13F-HR: positions (share classes combined), what changed since the quarter before, and caveats."""
    f = fetcher()
    if f is None:
        raise E.EdgarError(NO_CONTACT)
    meta, rows, _ = E.load_quarter(f, cik)
    try:
        index = E.ticker_index(f)
    except E.EdgarError as exc:
        index = None
        meta["notes"].append(f"Tickers by name skipped: {exc}")
    overrides = E.load_overrides([E.CLASSES])
    positions, total = E.build(meta, rows, index, overrides, combine=True)
    changes = []
    try:
        pmeta, prows, _ = E.load_quarter(f, cik, before=meta["period"])
        prior, _ = E.build(pmeta, prows, index, overrides)
        current, _ = E.build(meta, rows, index, overrides)
        changes = [d for d in E.diff(current, prior) if d["status"] != "UNCHANGED"]
        meta["prior_period"] = pmeta["period"]
    except E.EdgarError as exc:
        meta["notes"].append(f"No earlier quarter to compare: {exc}")
    try:  # a 13F-NT after the newest 13F-HR means another manager now reports these holdings
        rec = f.get_json(E.SUBMISSIONS % str(cik).zfill(10)).get("filings", {}).get("recent", {})
        nts = [(rec["filingDate"][i], rec["reportDate"][i]) for i, form in enumerate(rec.get("form", []))
               if form.startswith("13F-NT") and rec["reportDate"][i] > meta["period"]]
        if nts:
            meta["notes"].append(f"Out of date: for the quarter to {max(nts)[1]} this filer sent only a 13F-NT notice "
                                 "(its holdings are reported in another manager's 13F), so this is the last full portfolio it filed.")
    except (E.EdgarError, KeyError, IndexError, TypeError):
        pass
    stocks = [p for p in positions if E.is_stock(p)]
    return {
        "meta": meta, "total": total, "positions_count": len(positions),
        "positions": [{"ticker": p.get("ticker"), "name": p.get("name") or p["issuer"], "pct": p["pct_of_13f"],
                       "value": p["value"], "shares": p["shares"], "tickers": p.get("tickers") or [],
                       "ticker_check": bool(p.get("ticker_check"))} for p in stocks[:top]],
        "options": [{"name": p.get("name") or p["issuer"], "ticker": p.get("ticker"), "kind": p["put_call"] or p["share_type"],
                     "pct": p["pct_of_13f"]} for p in positions if not E.is_stock(p)][:10],
        "changes": {s: [{"ticker": d.get("ticker"), "name": d["issuer"], "change_pct": d["change_pct"],
                         "value": d["value_after"] or d["value_before"]}
                        for d in changes if d["status"] == s and not d["put_call"]][:12]
                    for s in ("NEW", "SOLD OUT", "ADDED", "TRIMMED")},
        "caveats": E.CAVEATS,
    }
