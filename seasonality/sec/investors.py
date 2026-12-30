"""What big investors own and what they bought lately, worked out once a day from their SEC filings (Investors tab).

Who counts: the filers in filers.json. An investor's score, 0 to 100, is the average of two places in that list: by the US stocks it
manages and by its years in business. Index-fund firms (BlackRock, Vanguard, State Street) aren't in it: they buy whatever the index holds.

Two lists of stocks, each ranked by who is behind them:
  most invested     sum over the holders of  score x the stock's share of their portfolio
  recently bought   sum over the buyers of   score x the share of their portfolio they put into it since the quarter before
A share counts up to a limit, so one concentrated fund can't make the list by itself.

The holdings come from 13F filings: once a quarter, up to 45 days late. Purchases by holders of over 10% of a company (Form 4) are filed
within two business days, and are added as they come. Between quarters little else changes from day to day.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime

from seasonality.config.paths import CACHE_DIR
from seasonality.sec import edgar as SD
from seasonality.sec import edgar13f as E

log = logging.getLogger(__name__)

PATH = CACHE_DIR / "investors.json"
VERSION = 2            # another one makes the app work it out again
FIRST_RUN_DELAY = 120  # after the app starts, when there is an analysis to show meanwhile
NOTHING_YET = 5        # when there is none
LOOK_EVERY = 1800      # is it a new day?
RETRY = 3600           # after SEC couldn't be reached
GIVE_UP = 3            # investors in a row that can't be read: SEC is down or refusing
MOST = 30              # stocks in a list
CAP, CAP_BUY = 10.0, 5.0       # percent of a portfolio beyond which a position, or a purchase, counts no more
ADDED = 0.05           # a holding must grow by this much to be a purchase: funds buy a little of everything when money comes in
QUARTER = 100          # days
FORM4S = 15

# Not companies. (Their CUSIPs also share an issuer code, so they would be taken for one stock.)
_FUND = re.compile(r"\bETFS?\b|\bISHARES\b|\bSPDR\b|\bVANGUARD\b|\bPROSHARES\b|\bDIREXION\b|\bWISDOMTREE\b|\bVANECK\b|\bGLOBAL X\b|\bINVESCO (?:QQQ|EXCH|DB|ACTIVE)|\bINDEX F|\bGRAYSCALE\b|\bBITCOIN TR|"
                   r"\bETHEREUM TR|\bGOLD TR(?:UST)?\b|\bSILVER TR|\bARK ETF|\bSCHWAB STRATEGIC|\bFIRST TR EXCH|\bUNIT SER 1\b", re.I)


# ---------------------------------------------------------------- reading one investor
def _stocks(rows: list[dict], own: list[str] = ()) -> dict[str, dict]:
    """Shares and dollars by issuer (the first six characters of the CUSIP): share classes together, options and funds left out."""
    out: dict[str, dict] = {}
    for r in rows:
        if not E.is_stock(r) or r["cusip"][:6] in own or _FUND.search(f"{r['issuer']} {r['title']}"):
            continue
        p = out.setdefault(r["cusip"][:6], {"issuer": r["issuer"], "value": 0.0, "shares": 0.0, "classes": {}})
        p["value"] += r["value"]
        p["shares"] += r["shares"]
        c = p["classes"].setdefault(r["cusip"], [r["title"], 0.0])
        c[1] += r["value"]
    return out


def _total(rows: list[dict], own: list[str] = ()) -> float:
    return sum(r["value"] for r in rows if E.is_stock(r) and r["cusip"][:6] not in own)        # an option's value is that of its shares, not money invested


def _bought_since(f: SD.CachedFetcher, submissions: dict, cik: str, since: str) -> list[dict]:
    """Open-market purchases it reported on Form 4 after `since`: [{"issuer": CIK, "shares", "value", "date"}]."""
    from seasonality.filings import parse as P
    rec, out, seen = submissions.get("filings", {}).get("recent", {}), {}, 0
    for i, form in enumerate(rec.get("form", [])):
        if form != "4" or rec["filingDate"][i] <= since:
            continue
        seen += 1
        if seen > FORM4S:
            break
        try:
            got = P.ownership(f.get(E.archive_url(cik, rec["accessionNumber"][i]) + rec["primaryDocument"][i].rsplit("/", 1)[-1]))
        except (E.EdgarError, ValueError, SyntaxError) as e:
            log.info("Investors: Form 4 %s of %s skipped: %s", rec["accessionNumber"][i], cik, e)
            continue
        if got["issuer"] == cik:        # an insider of the investor's own company
            continue
        for t in got["trades"]:
            if t["code"] == "P" and t["date"] > since and t["price"]:
                b = out.setdefault(got["issuer"], {"issuer": got["issuer"], "shares": 0.0, "value": 0.0, "date": ""})
                b["shares"] += t["shares"]
                b["value"] += t["shares"] * t["price"]
                b["date"] = max(b["date"], t["date"][:10])
    return list(out.values())


def read(f: SD.CachedFetcher, filer: dict) -> dict:
    """One investor's last two quarters."""
    cik = filer["cik"]
    submissions = f.get_json(E.SUBMISSIONS % cik)
    word = lambda name: re.findall(r"[a-z0-9]+", name.lower())
    if not set(word(filer["name"])[:2]) & set(word(submissions.get("name") or "")):
        raise ValueError(f"CIK {cik} is {submissions.get('name')!r} at SEC, not {filer['name']!r}")
    meta, rows, _ = E.load_quarter(f, cik)
    before = {}
    try:
        pmeta, prows, _ = E.load_quarter(f, cik, before=meta["period"])
        if (date.fromisoformat(meta["period"]) - date.fromisoformat(pmeta["period"])).days <= QUARTER:
            before = _stocks(prows, filer.get("own", ()))
    except E.EdgarError as e:
        log.info("Investors: no quarter before for %s: %s", filer["name"], e)
    return {"cik": cik, "name": filer.get("label") or filer["name"], "person": re.sub(r" \([^)]*since[^)]*\)", "", filer.get("person", "")), "since": filer["since"], "since_note": filer.get("since_note"),
            "period": meta["period"], "filed": meta["filed"], "url": meta["info_table_url"], "total": _total(rows, filer.get("own", ())), "now": _stocks(rows, filer.get("own", ())), "before": before,
            "recent": _bought_since(f, submissions, cik, meta["period"])}


# ---------------------------------------------------------------- the analysis
def _places(values: list[float]) -> list[float]:
    """100 for the highest, 0 for the lowest; equal ones share the average of their places."""
    n = len(values)
    return [100.0 * (sum(v < x for v in values) + (sum(v == x for v in values) - 1) / 2) / (n - 1) if n > 1 else 100.0 for x in values]


def _splits(funds: list[dict]) -> dict[str, float]:
    """Stock splits between the quarters: a price that fell to a third while most holders' shares tripled is no purchase."""
    seen = defaultdict(list)
    for f in funds:
        for k, p in f["now"].items():
            q = f["before"].get(k)
            if q and p["shares"] and q["shares"] and p["value"] and q["value"]:
                seen[k].append((p["shares"] / q["shares"], (q["value"] / q["shares"]) / (p["value"] / p["shares"])))
    out = {}
    for k, xs in seen.items():
        shares, price = (sorted(x[i] for x in xs)[len(xs) // 2] for i in (0, 1))
        times = round(price) if price > 1 else 1 / round(1 / price)
        if times != 1 and abs(price / times - 1) < 0.35 and abs(shares / times - 1) < 0.15:
            out[k] = times
    return out


def _renamed(fund: dict) -> dict[str, str]:
    """A company that got a new CUSIP between the quarters is neither new nor sold: {new code: old code}. It has the same name, or one that
    starts the same and about as many shares ("Exxon Mobil Corp" became "ExxonMobil Holdings")."""
    gone, out = defaultdict(list), {}
    for k, q in fund["before"].items():
        if k not in fund["now"] and (n := E.name_keys(q["issuer"])[0]):
            gone[n[:5]].append((n, k, q["shares"]))
    for k, p in fund["now"].items():
        if k in fund["before"] or not (n := E.name_keys(p["issuer"])[0]):
            continue
        for old, code, shares in gone.get(n[:5], ()):
            if code not in out.values() and (old == n or 0.8 * shares <= p["shares"] <= 1.25 * shares):
                out[k] = code
                break
    return out


def changes(fund: dict, splits: dict[str, float]) -> dict[str, dict]:
    """What it bought and sold since the quarter before: {code: {"kind": "new" | "added" | "trimmed" | "sold", "pct": of its portfolio, "value"}}."""
    if not fund["before"] or not fund["total"]:
        return {}
    out, renamed = {}, _renamed(fund)
    for k, p in fund["now"].items():
        q = fund["before"].get(renamed.get(k, k))
        had = q["shares"] * splits.get(k, 1) if q else 0.0
        if not p["shares"]:
            continue
        value = (p["shares"] - had) * p["value"] / p["shares"]
        kind = "new" if not had else "added" if p["shares"] > had * (1 + ADDED) else "trimmed" if p["shares"] < had * (1 - ADDED) else None
        if kind:
            out[k] = {"kind": kind, "value": value, "pct": 100 * value / fund["total"]}
    for k in fund["before"].keys() - fund["now"].keys() - set(renamed.values()):
        out[k] = {"kind": "sold", "value": -fund["before"][k]["value"], "pct": 0.0}
    return out


def _named(code: str, funds: list[dict], index, overrides: dict) -> dict:
    """The company behind an issuer code, by its most held share class."""
    names, classes = defaultdict(float), defaultdict(float)
    for f in funds:
        if p := f["now"].get(code):
            names[p["issuer"]] += p["value"]
            for cusip, (title, value) in p["classes"].items():
                classes[(cusip, title)] += value
    cusip, title = max(classes, key=classes.get)
    spelled = sorted(names, key=names.get, reverse=True)        # each investor writes the name its own way: take one SEC's list knows
    spelled += [re.sub(r"\s+(?:DEL|NEW|COM|PLC?|HLDN?GS?(?: PLC?)?)$", "", n, flags=re.I) for n in spelled]
    known = {n: index.match_cik(n) for n in spelled} if index is not None else {}
    issuer = next((n for n in spelled if known.get(n, (0, 0))[1] == "name"), None) or next((n for n in spelled if known.get(n, (0, 0))[0]), spelled[0])
    p = E.resolve_tickers([{"cusip": cusip, "title": title, "issuer": issuer}], index, overrides)[0]
    return {"ticker": (p["ticker"] or "").replace(".", "-") or None, "name": p["name"], "check": bool(p["ticker_check"]), "issuer_cik": p.get("issuer_cik")}


def analyse(read_: list[dict], index=None, overrides: dict | None = None) -> dict:
    """The ranking and the two lists, from what read() gave for each investor."""
    if not read_:
        raise ValueError("no investor's filings could be read")
    latest = max(f["period"] for f in read_)
    old = lambda f: (date.fromisoformat(latest) - date.fromisoformat(f["period"])).days > QUARTER
    funds, stale = [f for f in read_ if not old(f)], [f for f in read_ if old(f)]
    year = date.today().year
    by_money, by_years = _places([f["total"] for f in funds]), _places([year - f["since"] for f in funds])
    score = {f["cik"]: (a + b) / 2 for f, a, b in zip(funds, by_money, by_years)}
    splits = _splits(funds)
    owned, bought, sold = defaultdict(list), defaultdict(list), defaultdict(int)
    for f in funds:
        who = {"cik": f["cik"], "name": f["name"], "score": round(score[f["cik"]])}
        for k, p in f["now"].items():
            pct = 100 * p["value"] / f["total"] if f["total"] else 0.0
            owned[k].append({**who, "pct": pct, "value": p["value"], "points": score[f["cik"]] / 100 * min(pct, CAP)})
        for k, c in changes(f, splits).items():
            if c["value"] < 0:
                sold[k] += 1
            else:
                bought[k].append({**who, "kind": c["kind"], "pct": c["pct"], "value": c["value"], "points": score[f["cik"]] / 100 * min(c["pct"], CAP_BUY)})

    names: dict[str, dict] = {}

    def name(k: str) -> dict:
        if k not in names:
            names[k] = _named(k, funds, index, overrides or {})
        return names[k]
    # Form 4s name the company by its CIK: find it among what the investors hold, else use the CIK itself
    fresh = [(f, b) for f in funds for b in f["recent"]]
    if fresh and index is not None:
        code_of = {}
        for k in {k for f, _ in fresh for k in f["now"]}:
            cik, how = index.match_cik(next(f["now"][k]["issuer"] for f in funds if k in f["now"]))
            if cik and how == "name":
                code_of.setdefault(cik, k)
        for f, b in fresh:
            k = code_of.get(b["issuer"], f"CIK{b['issuer']}")
            if k not in names and k.startswith("CIK"):
                ticker, _ = index.ticker_for(b["issuer"], "")
                names[k] = {"ticker": (ticker or "").replace(".", "-") or None, "name": E.pretty_name(index.titles.get(b["issuer"], "")) or f"CIK {b['issuer']}", "check": False, "issuer_cik": b["issuer"]}
            mine = next((x for x in bought[k] if x["cik"] == f["cik"]), None)
            if mine is None:
                bought[k].append(mine := {"cik": f["cik"], "name": f["name"], "score": round(score[f["cik"]]), "kind": "added", "pct": 0.0, "value": 0.0})
            mine["pct"] += 100 * b["value"] / f["total"]
            mine["value"] += b["value"]
            mine["latest"] = b["date"]
            mine["points"] = score[f["cik"]] / 100 * min(mine["pct"], CAP_BUY)

    def listed(by: dict[str, list[dict]]) -> list[dict]:
        points = {k: sum(x["points"] for x in xs) for k, xs in by.items() if xs}
        top = sorted(points, key=points.get, reverse=True)[:MOST]
        return [{**name(k), "strength": round(100 * points[k] / points[top[0]]) if points[top[0]] else 0, "count": len(by[k]), "value": sum(x["value"] for x in by[k]),
                 "investors": [{**{a: b for a, b in x.items() if a != "points"}, "pct": round(x["pct"], 2)} for x in sorted(by[k], key=lambda x: -x["points"])[:8]],
                 **({"sellers": sold.get(k, 0), "latest": max((x.get("latest") or "" for x in by[k]), default="") or None} if by is bought else {})} for k in top]

    def row(f: dict) -> dict:
        top = max(f["now"], key=lambda k: f["now"][k]["value"], default=None)
        return {**{k: f[k] for k in ("cik", "name", "person", "since", "since_note", "period", "filed", "url", "total")}, "years": year - f["since"], "stocks": len(f["now"]),
                "top": {**name(top), "pct": round(100 * f["now"][top]["value"] / f["total"], 1)} if top and f in funds else None, "score": round(score[f["cik"]]) if f["cik"] in score else None}
    ranked = sorted(funds, key=lambda f: (-score[f["cik"]], -f["total"]))
    return {"period": latest, "behind": sum(f["period"] < latest for f in funds), "counted": len(funds), "investors": [row(f) for f in ranked], "stale": [row(f) for f in stale],
            "owned": listed(owned), "bought": listed(bought)}


# ---------------------------------------------------------------- once a day
class Runner:
    def __init__(self, path=None):
        self.path = path or PATH
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.done: tuple[int, int] | None = None        # investors read, of how many, while it runs
        self.error: str | None = None
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = None

    def due(self) -> bool:
        d = self.data
        return not d or d.get("version") != VERSION or d["day"] != date.today().isoformat()

    def start(self) -> None:
        if not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._loop, name="investors", daemon=True)
            self.thread.start()

    def _loop(self) -> None:
        wait = FIRST_RUN_DELAY if self.view()["analysis"] else NOTHING_YET
        while True:
            self.wake.wait(wait)
            self.wake.clear()
            wait = LOOK_EVERY
            if self.due():
                try:
                    self.update()
                except Exception as e:      # the last analysis stays
                    self.error, wait = str(e), RETRY
                    log.warning("Investors: no new analysis: %s", e)

    def update(self) -> dict:
        """Read every investor's filings and write the analysis. About two minutes the first time, seconds when nothing new was filed."""
        with self.lock:
            f = SD.fetcher()
            if f is None:
                raise E.EdgarError(SD.NO_CONTACT)
            filers = [x for x in E.load_filers() if x.get("since")]
            got, failed, row = [], [], 0
            try:
                for n, x in enumerate(filers):
                    self.done = (n, len(filers))
                    try:
                        got.append(read(f, x))
                        row = 0
                    except (E.EdgarError, ValueError, KeyError, IndexError, OSError) as e:
                        log.warning("Investors: %s skipped: %s", x["name"], e)
                        failed.append(x["name"])
                        row += 1
                        if row == GIVE_UP:
                            raise E.EdgarError("SEC's filings can't be read right now.") from e
                out = analyse(got, E.ticker_index(f), E.load_overrides([E.CLASSES]))
            finally:
                self.done = None
            now = datetime.now()
            self.data = {"version": VERSION, "day": now.date().isoformat(), "at": now.isoformat(timespec="minutes"), "failed": failed, **out}
            self.error = None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            tmp.replace(self.path)
            return self.data

    def view(self) -> dict:
        have = self.data if self.data and self.data.get("version") == VERSION else None
        return {"analysis": have, "contact": SD.contact() is not None, "reading": self.done, "error": self.error}


_runner: Runner | None = None
_guard = threading.Lock()


def get() -> Runner:
    global _runner
    with _guard:
        if _runner is None:
            _runner = Runner()
        return _runner


def start() -> None:
    get().start()
