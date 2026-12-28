"""cache/filings.db: a year of SEC filings for the companies you follow.

    companies   ticker -> SEC number (CIK), when its list of filings was last checked, when you last looked at it
    filings     every filing on that list, and what became of it
    filers      which companies a filing is listed under (NVIDIA's stake in Nebius is on both lists)
    passages    the text, about 1,500 characters each, with a full-text index (passages_fts)
    trades      each line of an insider's Form 4, so sales can be counted instead of read
"""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from seasonality.config.paths import CACHE_DIR

PATH = CACHE_DIR / "filings.db"
MAX_TRIES = 3
CLAIM = 5 * 60         # a filing being read this long was dropped by a program that stopped
KEEP_DAYS = 400        # a year, and a month more so the last annual report isn't gone before the next one is filed
SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (ticker TEXT PRIMARY KEY, cik TEXT NOT NULL, name TEXT, synced REAL NOT NULL DEFAULT 0, asked REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS filings (
    accession TEXT PRIMARY KEY, form TEXT NOT NULL, filed TEXT NOT NULL, period TEXT, title TEXT NOT NULL, url TEXT NOT NULL, main INTEGER NOT NULL,
    state TEXT NOT NULL, note TEXT, claimed REAL NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS filers (cik TEXT NOT NULL, accession TEXT NOT NULL REFERENCES filings(accession), PRIMARY KEY (cik, accession)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS passages (id INTEGER PRIMARY KEY, accession TEXT NOT NULL REFERENCES filings(accession), n INTEGER NOT NULL, section TEXT NOT NULL, text TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(section, text, content='passages', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS passages_in AFTER INSERT ON passages BEGIN
    INSERT INTO passages_fts(rowid, section, text) VALUES (new.id, new.section, new.text); END;
CREATE TRIGGER IF NOT EXISTS passages_out AFTER DELETE ON passages BEGIN
    INSERT INTO passages_fts(passages_fts, rowid, section, text) VALUES ('delete', old.id, old.section, old.text); END;
CREATE TABLE IF NOT EXISTS trades (accession TEXT NOT NULL REFERENCES filings(accession), cik TEXT NOT NULL, owner TEXT, role TEXT, code TEXT, date TEXT,
    shares REAL, price REAL, plan INTEGER);
CREATE INDEX IF NOT EXISTS filings_by_state ON filings (state, filed);
CREATE INDEX IF NOT EXISTS filers_by_filing ON filers (accession);
CREATE INDEX IF NOT EXISTS passages_by_filing ON passages (accession, n);
CREATE INDEX IF NOT EXISTS trades_by_company ON trades (cik, date);
CREATE INDEX IF NOT EXISTS trades_by_filing ON trades (accession);
"""
_WAITING = "(f.state = 'queued' OR f.state = 'reading')"


def _marks(xs) -> str:
    return ",".join("?" * len(xs))


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or PATH)
        self.lock = threading.RLock()       # one writer at a time in this process
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # ---------------------------------------------------------------- companies
    def follow(self, ticker: str, cik: str, name: str, asked: bool = False) -> None:
        with self.lock, self.connect() as con:
            con.execute("INSERT INTO companies (ticker, cik, name, asked) VALUES (?, ?, ?, ?) ON CONFLICT (ticker) DO UPDATE SET "
                        "cik = excluded.cik, name = excluded.name, asked = max(asked, excluded.asked)", (ticker, cik, name, time.time() if asked else 0))

    def company(self, ticker: str) -> dict | None:
        with self.connect() as con:
            r = con.execute("SELECT * FROM companies WHERE ticker = ?", (ticker,)).fetchone()
        return dict(r) if r else None

    def asked(self, within: float) -> list[str]:
        with self.connect() as con:
            return [r["ticker"] for r in con.execute("SELECT ticker FROM companies WHERE asked > ? ORDER BY asked DESC", (time.time() - within,))]

    # ---------------------------------------------------------------- what to read
    def add(self, ticker: str, cik: str, rows: list[dict]) -> int:
        """Note a company's filings, queueing the new ones, and drop what's too old."""
        with self.lock, self.connect() as con:
            before = con.total_changes
            con.executemany("INSERT OR IGNORE INTO filings (accession, form, filed, period, title, url, main, state, note) "
                            "VALUES (:accession, :form, :filed, :period, :title, :url, :main, :state, :note)", rows)
            new = con.total_changes - before
            con.executemany("INSERT OR IGNORE INTO filers VALUES (?, ?)", [(cik, r["accession"]) for r in rows])
            con.execute("UPDATE companies SET synced = ? WHERE ticker = ?", (time.time(), ticker))
            old = ((date.today() - timedelta(days=KEEP_DAYS)).isoformat(),)
            for table in ("passages", "trades", "filers"):
                con.execute(f"DELETE FROM {table} WHERE accession IN (SELECT accession FROM filings WHERE filed < ?)", old)
            con.execute("DELETE FROM filings WHERE filed < ?", old)
        return new

    def claim(self, urgent_within: float = 600) -> dict | None:
        """The next filing to read: of the company someone is looking at first, then reports before insider forms, then the newest."""
        now = time.time()
        with self.lock, self.connect() as con:
            con.execute("BEGIN IMMEDIATE")      # the app and `main.py filings` don't read the same one
            r = con.execute("""SELECT f.*, l.cik, max(CASE WHEN c.asked > :urgent THEN c.asked END) AS urgent FROM filings f
                               JOIN filers l USING (accession) LEFT JOIN companies c ON c.cik = l.cik
                               WHERE f.state = 'queued' OR (f.state = 'reading' AND f.claimed < :stale)
                               GROUP BY f.accession ORDER BY urgent DESC NULLS LAST, f.main DESC, f.filed DESC LIMIT 1""",
                            {"urgent": now - urgent_within, "stale": now - CLAIM}).fetchone()
            if r is None:
                return None
            con.execute("UPDATE filings SET state = 'reading', claimed = ? WHERE accession = ?", (now, r["accession"]))
        return dict(r)

    def release(self, accession: str, failed: str | None = None) -> None:
        """Put a filing back. With `failed`, count the attempt, and give up after a few."""
        with self.lock, self.connect() as con:
            con.execute("UPDATE filings SET state = 'queued', tries = tries + ? WHERE accession = ?", (bool(failed), accession))
            con.execute("UPDATE filings SET state = 'unread', note = ? WHERE accession = ? AND tries >= ?", (failed, accession, MAX_TRIES))

    def save(self, accession: str, passages: list[tuple[str, str]], trades: list[dict] = (), issuer: str = "", note: str | None = None) -> None:
        with self.lock, self.connect() as con:
            con.execute("DELETE FROM passages WHERE accession = ?", (accession,))
            con.execute("DELETE FROM trades WHERE accession = ?", (accession,))
            con.executemany("INSERT INTO passages (accession, n, section, text) VALUES (?, ?, ?, ?)",
                            [(accession, n, s, t) for n, (s, t) in enumerate(passages)])
            con.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            [(accession, issuer, t["owner"], t["role"], t["code"], t["date"], t["shares"], t["price"], t["plan"]) for t in trades])
            con.execute("UPDATE filings SET state = ?, note = ? WHERE accession = ?", ("stored" if passages else "unread", note, accession))

    def counts(self, cik: str | None = None) -> dict:
        """{"stored", "waiting" (reports and events), "later" (insider forms and the rest), "unread"}"""
        with self.connect() as con:
            r = con.execute(f"SELECT sum(f.state = 'stored') AS stored, sum({_WAITING} AND f.main) AS waiting, sum({_WAITING} AND NOT f.main) AS later, "
                            "sum(f.state = 'unread') AS unread FROM filings f"
                            + (" WHERE accession IN (SELECT accession FROM filers WHERE cik = ?)" if cik else ""), (cik,) if cik else ()).fetchone()
        return {k: r[k] or 0 for k in r.keys()}

    # ---------------------------------------------------------------- what's stored
    def recent(self, ciks: list[str], limit: int, main: bool | None = None) -> list[dict]:
        """The latest filings of these companies, newest first. `main`: only reports and events, or only the rest."""
        if not ciks:
            return []
        with self.connect() as con:
            rows = con.execute(f"SELECT f.*, min(l.cik) AS cik FROM filings f JOIN filers l USING (accession) WHERE l.cik IN ({_marks(ciks)})"
                               + ("" if main is None else f" AND f.main = {int(main)}") + " GROUP BY f.accession ORDER BY f.filed DESC, f.accession DESC LIMIT ?",
                               [*ciks, limit]).fetchall()
        return [{k: r[k] for k in ("accession", "cik", "form", "filed", "period", "title", "url", "state", "note")} for r in rows]

    def text(self, accession: str, limit: int) -> dict | None:
        """One filing with its first `limit` passages."""
        with self.connect() as con:
            f = con.execute("SELECT accession, form, filed, title, url, state, note FROM filings WHERE accession = ?", (accession,)).fetchone()
            if f is None:
                return None
            rows = con.execute("SELECT section, text FROM passages WHERE accession = ? ORDER BY n LIMIT ?", (accession, limit)).fetchall()
            total = con.execute("SELECT count(*) FROM passages WHERE accession = ?", (accession,)).fetchone()[0]
        return {**dict(f), "passages": [dict(r) for r in rows], "total": total}

    def search(self, query: str, ciks: list[str] | None, forms_out: tuple[str, ...], since: str, limit: int) -> list[dict]:
        """Passages matching an FTS5 query, best first ("score", higher is better)."""
        where, args = "passages_fts MATCH ? AND f.filed >= ?", [query, since]
        if ciks is not None:
            if not ciks:
                return []
            where += f" AND f.accession IN (SELECT accession FROM filers WHERE cik IN ({_marks(ciks)}))"
            args += ciks
        if forms_out:
            where += f" AND f.form NOT IN ({_marks(forms_out)})"
            args += forms_out
        with self.connect() as con:
            return [dict(r) for r in con.execute(
                f"""SELECT p.id, p.n, p.section, p.text, f.accession, f.form, f.filed, f.period, f.title, f.url, -bm25(passages_fts, 0.5, 1.0) AS score,
                           (SELECT min(cik) FROM filers WHERE accession = f.accession {f'AND cik IN ({_marks(ciks)})' if ciks else ''}) AS cik
                    FROM passages_fts JOIN passages p ON p.id = passages_fts.rowid JOIN filings f USING (accession)
                    WHERE {where} ORDER BY score DESC LIMIT ?""", [*(ciks or []), *args, limit])]

    def opening(self, accession: str, section: str = "") -> dict | None:
        """The first passage of a filing, or of the part of it whose section contains `section`."""
        with self.connect() as con:
            r = con.execute("SELECT p.id, p.n, p.section, p.text, f.accession, f.form, f.filed, f.period, f.title, f.url FROM passages p JOIN filings f USING (accession) "
                            "WHERE p.accession = ? AND p.section LIKE ? ORDER BY p.n LIMIT 1", (accession, f"%{section}%")).fetchone()
        return dict(r) if r else None

    def trades(self, cik: str, since: str) -> list[dict]:
        """Open-market buys and sales by insiders. A form and its amendment (4/A) say the same trade once."""
        with self.connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT t.owner, max(t.role) AS role, t.code, t.date, t.shares, t.price, max(t.plan) AS plan, max(f.filed) AS filed, max(f.url) AS url FROM trades t "
                "JOIN filings f USING (accession) WHERE t.cik = ? AND t.date >= ? AND t.code IN ('P', 'S') "
                "GROUP BY t.owner, t.code, t.date, t.shares, t.price ORDER BY t.date DESC", (cik, since))]
