"""The background loop: list each company's filings for the last year, read them into the store, and keep them up to date.
And what the API calls.

Started by the dashboard server (web.app.start_background). It needs no model, only the SEC contact in Settings. Set FILINGS=off in the
environment (or .env) to turn it off.
"""
from __future__ import annotations

import http.client
import logging
import os
import re
import threading
import time
from datetime import date, timedelta

from lxml import etree

from seasonality.filings import parse as P
from seasonality.filings import retrieve as RT
from seasonality.filings.store import Store
from seasonality.sec import edgar as SD
from seasonality.sec import edgar13f as E
from seasonality.sec import facts as FX

log = logging.getLogger(__name__)

FIRST_RUN_DELAY = 30       # seconds after start-up, so the pages load first
DAYS = 365
CHECK_EVERY = 30 * 60      # look for new filings
FOLLOW_FOR = 30 * 86400    # a searched company that isn't on your list is kept up to date this long after
RETRY = 60
BLOCKED = 10 * 60          # SEC turns a program away for 10 minutes when it asks too fast
ATTACHMENTS = 4            # press releases and presentations read with one 8-K or 6-K
NOTES = {"424B2", "424B3", "424B8", "FWP"}
MAX_NOTES = 200            # a bank files thousands of these a year, one for each structured note it sells; those aren't read

FORMS = {
    "10-K": "Annual report", "10-Q": "Quarterly report", "20-F": "Annual report", "40-F": "Annual report", "6-K": "Company report", "8-K": "Event report",
    "3": "Insider's first holdings report", "4": "Insider trade", "5": "Insider's yearly report", "144": "Insider's notice of a planned sale",
    "DEF 14A": "Proxy statement", "DEFA14A": "Added proxy material", "PRE 14A": "Draft proxy statement", "PX14A6G": "Shareholder's letter on a vote",
    "DFAN14A": "Proxy material from another party", "SCHEDULE 13G": "Holding of over 5%", "SC 13G": "Holding of over 5%", "SCHEDULE 13D": "Holding of over 5%, active",
    "SC 13D": "Holding of over 5%, active", "13F-HR": "Shares it holds in others", "S-1": "Share offering registration", "S-3": "Securities registration",
    "S-3ASR": "Securities registration", "S-4": "Merger or exchange registration", "S-8": "Employee share plan", "FWP": "Offering terms", "425": "Merger communication",
    "11-K": "Employee savings plan report", "ARS": "Annual report to shareholders", "SD": "Conflict minerals report", "CORRESP": "Letter to the SEC", "UPLOAD": "Letter from the SEC",
    "NT 10-Q": "Late report notice", "NT 10-K": "Late report notice",
}
EVENTS = {
    "1.01": "material agreement", "1.02": "agreement ended", "1.03": "bankruptcy", "1.05": "cybersecurity incident", "2.01": "acquisition or sale completed",
    "2.02": "results", "2.03": "new debt", "2.04": "debt called early", "2.05": "restructuring costs", "2.06": "impairment", "3.01": "listing notice", "3.02": "unregistered share sale",
    "3.03": "change to shareholders' rights", "4.01": "change of auditor", "4.02": "past results unreliable", "5.01": "change of control",
    "5.02": "executive or director change", "5.03": "bylaws changed", "5.07": "shareholder vote", "7.01": "disclosure to investors", "8.01": "other event",
}
MAIN = {"10-K", "10-Q", "20-F", "40-F", "8-K", "6-K", "DEF 14A", "S-1", "S-4", "425", "SCHEDULE 13D", "SC 13D", "NT 10-Q", "NT 10-K"}


class Offline(Exception):
    """SEC can't be reached or is turning us away; `wait` seconds before trying again."""

    def __init__(self, message: str, wait: float = RETRY):
        super().__init__(message)
        self.wait = wait


def enabled() -> bool:
    return os.environ.get("FILINGS", "on").strip().lower() not in ("off", "0", "false", "no")


def title(form: str, items: str = "", description: str = "") -> str:
    base = form.removesuffix("/A")
    name = FORMS.get(base) or ("Prospectus" if base.startswith("424B") else (description or "").strip().capitalize() or f"Form {base}")
    said = [EVENTS[x] for x in re.findall(r"\d\.\d\d", items or "") if x in EVENTS]
    if base == "8-K" and said:
        name = ", ".join(said[:3])
        name = name[0].upper() + name[1:]
    return name + (" (amended)" if form.endswith("/A") else "")


def listed(submissions: dict, cik: str) -> list[dict]:
    """The last year's filings from SEC's list, as rows for the store."""
    rec, since, out = submissions.get("filings", {}).get("recent", {}), (date.today() - timedelta(days=DAYS)).isoformat(), []
    for i, form in enumerate(rec.get("form", [])):
        if rec["filingDate"][i] < since:
            continue
        acc, doc = rec["accessionNumber"][i], rec["primaryDocument"][i]
        base = FX.ARCHIVE_URL % (int(cik), acc.replace("-", ""))
        out.append({"accession": acc, "form": form, "filed": rec["filingDate"][i], "period": rec["reportDate"][i] or None,
                    "title": title(form, rec["items"][i], rec["primaryDocDescription"][i]), "url": base + (doc or f"{acc}-index.htm"),
                    "main": int(form.removesuffix("/A") in MAIN), "state": "queued", "note": None})
    notes = [r for r in out if r["form"] in NOTES]
    if len(notes) > MAX_NOTES:
        for r in notes:
            r.update(state="unread", note="one of thousands of structured-note documents; not read")
    return out


class Library:
    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.last_error: str | None = None
        self._sec: SD.CachedFetcher | None = None

    # ---------------------------------------------------------------- SEC
    def _fetcher(self) -> SD.CachedFetcher:
        if self._sec is None or self._sec.ua != SD.contact():       # the contact can be changed in Settings meanwhile
            self._sec = SD.fetcher()
        if self._sec is None:
            raise Offline(SD.NO_CONTACT)
        return self._sec

    def _get(self, url: str) -> bytes:
        try:
            return self._fetcher().fresh(url)
        except E.EdgarError as e:
            if re.match(r"HTTP 4(?!29)\d\d ", str(e)):
                raise           # this document is missing; the rest may be fine
            raise Offline(str(e).split(". ")[0], BLOCKED if "403" in str(e) or "429" in str(e) else RETRY) from None
        except (OSError, EOFError, http.client.HTTPException) as e:
            raise Offline(f"SEC didn't answer: {type(e).__name__}") from None

    def lookup(self, symbol: str) -> tuple[str, str] | None:
        """(CIK, name) of a company that files with the SEC."""
        try:
            return SD._ciks(self._fetcher()).get(symbol) if SD.is_company_symbol(symbol) else None
        except (E.EdgarError, OSError, http.client.HTTPException) as e:
            raise Offline(f"SEC's list of companies is unavailable: {e}") from None

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, name="filings", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        self.wake.wait(FIRST_RUN_DELAY)
        while True:
            self.wake.clear()       # before looking for work, so a request made meanwhile isn't missed
            try:
                if not SD.contact():
                    pause = RETRY
                else:
                    self.update()
                    pause = 0 if self.read_next() else RETRY
                    self.last_error = None
            except Offline as e:
                self.last_error, pause = str(e), e.wait
            except Exception as e:  # keep the loop alive; the page shows the error
                log.exception("Reading filings failed")
                self.last_error, pause = f"{type(e).__name__}: {e}", RETRY
            if pause:
                self.wake.wait(pause)

    def following(self) -> list[str]:
        """Companies searched lately, then your own list."""
        from seasonality.strategies import picks
        return [s for s in dict.fromkeys([*self.store.asked(FOLLOW_FOR), *picks.my_tickers()]) if SD.is_company_symbol(s)]

    def update(self, symbols: list[str] | None = None) -> int:
        """Ask SEC for the list of filings of each company not checked in the last half hour. -> how many are new"""
        new = 0
        for s in self.following() if symbols is None else symbols:
            known = self.store.company(s)
            if known and time.time() - known["synced"] < CHECK_EVERY:
                continue
            hit = self.lookup(s)
            if hit is None:         # a crypto coin, an ETF, a foreign listing
                continue
            cik, name = hit
            self.store.follow(s, cik, name)
            try:
                found = SD.json.loads(self._get(E.SUBMISSIONS % cik))
            except ValueError:
                raise Offline("SEC's list of filings wasn't readable") from None
            new += self.store.add(s, cik, listed(found, cik))
        return new

    def read_next(self) -> dict | None:
        """Read one filing into the store -> that filing, or None when there's nothing left to read."""
        f = self.store.claim()
        if f is None:
            return None
        try:
            got = self.read(f)
            self.store.save(f["accession"], got["passages"], got.get("trades") or [], got.get("issuer") or "", got.get("note"))
        except (Offline, KeyboardInterrupt):
            self.store.release(f["accession"])
            raise
        except Exception as e:      # one bad document doesn't stop the rest
            log.warning("Couldn't read %s: %s", f["url"], e)
            self.store.release(f["accession"], f"couldn't be read ({type(e).__name__})")
        return f

    def read(self, f: dict) -> dict:
        """{"passages", "trades", "issuer", "note"} for one filing."""
        base, form = f["url"].rsplit("/", 1)[0] + "/", f["form"].removesuffix("/A")
        page = f["url"].rsplit("/", 1)[1]
        parent = base.rstrip("/").rsplit("/", 1)
        styled = parent[1].startswith("xsl")        # SEC's readable view of an XML form; the form itself is one folder up
        if form in RT.INSIDER and styled:
            try:
                got = (P.planned_sale if form == "144" else P.ownership)(self._get(f"{parent[0]}/{page}"))
                return {"passages": [(f["title"], got["text"])], "trades": got.get("trades"), "issuer": got["issuer"]}
            except (etree.XMLSyntaxError, AttributeError):
                pass            # not the form we know: read the page like any other
        if page.lower().endswith((".pdf", ".jpg", ".gif", ".zip")):
            return {"passages": [], "note": "not a text document"}
        out = P.passages(self._get(f["url"]), cover=form in ("8-K", "10-K", "10-Q", "20-F"), event=form == "8-K")
        if form in ("8-K", "6-K"):      # the news is in what's attached
            acc = f["accession"]
            root = base if not styled else parent[0] + "/"
            for a in [a for a in P.attachments(self._get(f"{root}{acc}-index.htm"))
                      if a["type"].startswith("EX-99") and a["name"].lower().endswith((".htm", ".html", ".txt"))][:ATTACHMENTS]:
                about = a["description"] if a["description"].upper() != a["type"].upper() else "attachment"
                out += P.passages(self._get(root + a["name"]), section=f"{a['type']} {about}"[:160])
        return {"passages": out, "note": None if out else "no text in it"}

    # ---------------------------------------------------------------- for the news desk
    def _cite(self, r: dict, symbol: str) -> dict:
        what = f"{r['title']} ({r['form']})"
        where = f", {r['section']}" if r["section"] and r["section"] != r["title"] else ""
        period = f" for the period to {r['period']}" if r.get("period") and r["form"].startswith(("10-", "20-F")) else ""
        return {"kind": "filing", "title": f"{symbol} {what}{where}"[:300], "publisher": f"{symbol} {r['form']}", "url": r["url"], "published": r["filed"],
                "text": f"[{symbol}] {what}{period}{where}:\n{r['text']}"}

    def sources(self, symbols: list[str], question: str = "", most: int = RT.MOST, budget: int = RT.BUDGET) -> list[dict]:
        """What the model is given: the passages that bear on the question, or for a brief the latest results and announcements. No symbols: every stored company you follow."""
        by_cik = {c["cik"]: s for s in reversed(symbols or self.following()) if (c := self.store.company(s))}
        out, insider = [], RT.about_insiders(question)
        for cik, s in list(by_cik.items())[:2 if symbols and (not question or RT.about_results(question)) else 0]:
            try:
                got = RT.figures(s)
            except Exception as e:      # SEC offline: the stored text still answers
                log.warning("Figures for %s unavailable: %s", s, e)
                got = None
            if got:
                f = next((f for f in self.store.recent([cik], 60, main=True) if f["form"] == got["form"] and f["period"] == got["period"]), None)
                out.append({"kind": "filing", "title": f"{s} {got['form']}: figures for the quarter to {got['period']}", "publisher": f"{s} {got['form']} figures",
                            "url": f["url"] if f else None, "published": f["filed"] if f else got["period"], "text": f"[{s}] {got['text']}"})
        if insider or not question:
            for cik, s in list(by_cik.items())[:20]:
                if t := RT.insiders(self.store, cik):
                    out.append({"kind": "filing", "title": f"{s} insider trades, counted from Form 4 filings", "publisher": f"{s} Form 4s", "url": t["url"],
                                "published": t["filed"], "text": f"[{s}] {t['text']}"})
        names = [*by_cik.values(), *((self.store.company(s) or {}).get("name") or "" for s in by_cik.values())]
        if question:
            found = RT.find(self.store, question, list(by_cik), names, most if not insider else 3, budget)
        else:
            found = [r for cik in list(by_cik)[:1] for r in ({**x, "cik": cik} for x in RT.main_points(self.store, cik))]
        return out + [self._cite(r, by_cik[r["cik"]]) for r in found]

    # ---------------------------------------------------------------- for the API
    def status(self) -> dict:
        note = "Reading SEC filings is turned off (FILINGS=off)." if not enabled() else None if SD.contact() else SD.NO_CONTACT
        return {"ok": note is None, "note": note, "last_error": self.last_error}

    def want(self, symbol: str) -> dict:
        """Someone is looking at this stock: read its filings next. -> {"status": "ok" | "no_contact" | "none" | "offline", "note"}"""
        if not (s := self.status())["ok"]:
            return {"status": "off" if SD.contact() else "no_contact", "note": s["note"]}
        try:
            hit = self.lookup(symbol)
        except Offline as e:
            if self.store.company(symbol):
                return {"status": "ok", "note": None}
            return {"status": "offline", "note": str(e)}
        if hit is None:
            return {"status": "none", "note": "UK companies report through London's RNS announcements, not the SEC." if symbol.endswith(".L")
                    else f"{symbol} doesn't file with the SEC."}
        self.store.follow(symbol, *hit, asked=True)
        self.wake.set()
        return {"status": "ok", "note": None}

    def stock(self, symbol: str, question: str = "", limit: int = 40) -> dict:
        """One stock's filings. Asking moves its unread ones to the front; the page asks again until none of counts.waiting are left:
        the reports and events, and the insider forms too when the question is about those."""
        out, c = self.want(symbol), self.store.company(symbol)
        if out["status"] != "ok" or c is None:
            return {"symbol": symbol, **out, "listed": False, "counts": None, "filings": [], "insiders": None, "insider_filings": []}
        counts = self.store.counts(c["cik"])
        if RT.about_insiders(question):
            counts.update(waiting=counts["waiting"] + counts["later"], later=0)
        return {"symbol": symbol, **out, "name": c["name"], "listed": bool(c["synced"]), "last_error": self.last_error, "counts": counts,
                "filings": [f for f in self.store.recent([c["cik"]], limit * 20) if f["form"] not in RT.INSIDER][:limit],
                "insiders": RT.insiders(self.store, c["cik"]),
                "insider_filings": [f for f in self.store.recent([c["cik"]], limit * 20, main=False) if f["form"] in RT.INSIDER][:12]}

    def latest(self, limit: int = 40) -> dict:
        """The newest reports and events of every company you follow."""
        mine = {c["cik"]: (s, c["name"]) for s in reversed(self.following()) if (c := self.store.company(s))}
        return {"status": self.status(), "counts": self.store.counts(), "companies": len(mine),
                "filings": [{**f, "ticker": mine[f["cik"]][0], "name": mine[f["cik"]][1]} for f in self.store.recent(list(mine), limit, main=True)]}


_library: Library | None = None
_guard = threading.Lock()


def get() -> Library:
    global _library
    with _guard:
        if _library is None:
            _library = Library()
        return _library


def start() -> bool:
    if not enabled():
        log.info("Reading SEC filings is off (FILINGS=off)")
        return False
    get().start()
    return True
