"""The news desk's memory, cache/news.db.

    stories        every story seen: what the model made of it, or why it was set aside
    story_tickers  which stocks a story is about (role "about", decided by the reader) or whose feed it came from ("feed")
    watched        the stocks to read for: the ones on screen lately, and the one you're looking at now
    briefs         the last brief per stock, reused until its sources change
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from seasonality.config.paths import CACHE_DIR
from seasonality.newsdesk.check import effect

PATH = CACHE_DIR / "news.db"
MAX_TRIES = 3
CLAIM = 5 * 60         # a story being read this long was dropped by a server that stopped; read it again
SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL, url TEXT, publisher TEXT, label TEXT, summary TEXT,
    published TEXT, ts REAL NOT NULL, state TEXT NOT NULL, claimed REAL NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0,
    kind TEXT, finding TEXT, facts TEXT, matters TEXT, why TEXT, reason TEXT, basis TEXT, same_as TEXT,
    model TEXT, read_at TEXT
);
CREATE TABLE IF NOT EXISTS story_tickers (
    ticker TEXT NOT NULL, role TEXT NOT NULL, story_id TEXT NOT NULL REFERENCES stories(id),
    PRIMARY KEY (ticker, role, story_id)
);
CREATE TABLE IF NOT EXISTS watched (ticker TEXT PRIMARY KEY, seen REAL NOT NULL, urgent REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS briefs (ticker TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, made_at TEXT NOT NULL, answer TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS stories_by_state ON stories (state, ts);
CREATE INDEX IF NOT EXISTS tickers_by_story ON story_tickers (story_id);
"""
_OPEN = "(s.state = 'queued' OR (s.state = 'reading' AND s.claimed < :stale))"


def when(iso: str | None) -> float:
    try:
        d = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return 0.0


class Store:
    def __init__(self, path: Path = PATH):
        self.path = Path(path)
        self.lock = threading.RLock()       # one writer at a time in this process
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA secure_delete = ON")     # an answer can quote live TV, kept for 24 hours: no change may leave an old copy behind
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # ---------------------------------------------------------------- what to read
    def watch(self, tickers: list[str], urgent: bool = False) -> None:
        now = time.time()
        with self.lock, self.connect() as con:
            con.executemany("INSERT INTO watched VALUES (?, ?, ?) ON CONFLICT (ticker) DO UPDATE SET seen = excluded.seen, "
                            "urgent = max(urgent, excluded.urgent)", [(t, now, now if urgent else 0) for t in tickers])

    def watched(self, within: float, limit: int) -> list[str]:
        with self.connect() as con:
            return [r["ticker"] for r in con.execute("SELECT ticker FROM watched WHERE seen > ? ORDER BY urgent DESC, seen DESC LIMIT ?",
                                                     (time.time() - within, limit))]

    def add(self, items: list[dict]) -> int:
        """Queue feed items not seen before. A known story that turns up in another stock's feed gets that feed too."""
        new = 0
        with self.lock, self.connect() as con:
            for i in items:
                new += con.execute(
                    "INSERT OR IGNORE INTO stories (id, type, title, url, publisher, label, summary, published, ts, state) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued')",
                    (i["id"], i.get("type") or "story", i["title"], i.get("url"), i.get("publisher"), i.get("label"),
                     i.get("summary"), i.get("published"), when(i.get("published")))).rowcount
                con.executemany("INSERT OR IGNORE INTO story_tickers VALUES (?, 'feed', ?)", [(t, i["id"]) for t in i["symbols"]])
        return new

    def claim(self, urgent_within: float = 600) -> dict | None:
        """The next story to read: for the stock someone is looking at first, then the newest."""
        now = time.time()
        with self.lock, self.connect() as con:
            con.execute("BEGIN IMMEDIATE")      # two servers on one cache (app and terminal) don't read the same story
            r = con.execute(f"""SELECT s.*, (SELECT max(w.urgent) FROM story_tickers t JOIN watched w USING (ticker)
                                             WHERE t.story_id = s.id AND t.role = 'feed' AND w.urgent > :urgent) AS asked
                                FROM stories s WHERE {_OPEN} ORDER BY asked DESC NULLS LAST, s.ts DESC LIMIT 1""",
                            {"stale": now - CLAIM, "urgent": now - urgent_within}).fetchone()
            if r is None:
                return None
            con.execute("UPDATE stories SET state = 'reading', claimed = ? WHERE id = ?", (now, r["id"]))
            feeds = [x["ticker"] for x in con.execute("SELECT ticker FROM story_tickers WHERE story_id = ? AND role = 'feed'", (r["id"],))]
        return {**dict(r), "feeds": feeds, "asked": bool(r["asked"])}

    def reclaim(self) -> None:
        """At start-up: stories a stopped server was in the middle of go back in the queue. (If another server is
        reading one right now, it's read twice, which does no harm.)"""
        with self.lock, self.connect() as con:
            con.execute("UPDATE stories SET state = 'queued' WHERE state = 'reading'")

    def release(self, story_id: str, failed: str | None = None) -> None:
        """Put a story back. With `failed`, count the attempt, and give up on the story after a few."""
        with self.lock, self.connect() as con:
            con.execute("UPDATE stories SET state = 'queued', tries = tries + ? WHERE id = ?", (bool(failed), story_id))
            con.execute("UPDATE stories SET state = 'skipped', reason = ? WHERE id = ? AND tries >= ?", (failed, story_id, MAX_TRIES))

    def save(self, story_id: str, v: dict, model: str) -> None:
        with self.lock, self.connect() as con:
            con.execute("UPDATE stories SET state=?, kind=?, finding=?, facts=?, matters=?, why=?, reason=?, basis=?, "
                        "same_as=?, model=?, read_at=? WHERE id=?",
                        (v["state"], v["kind"], v["finding"], json.dumps(v["facts"]), v["matters"], v["why"], v["reason"],
                         v["basis"], v["same_as"], model, datetime.now(timezone.utc).isoformat(timespec="seconds"), story_id))
            con.execute("DELETE FROM story_tickers WHERE story_id = ? AND role = 'about'", (story_id,))
            con.executemany("INSERT INTO story_tickers VALUES (?, 'about', ?)", [(t, story_id) for t in v["tickers"]])

    def drop_queued(self, before: float) -> None:
        """Old unread stories (after days with the computer off) aren't worth the model's time."""
        with self.lock, self.connect() as con:
            con.execute("UPDATE stories SET state = 'skipped', reason = 'too old by the time it could be read' "
                        "WHERE state = 'queued' AND type != 'newsletter' AND ts < ? AND id NOT IN (SELECT story_id FROM "
                        "story_tickers JOIN watched USING (ticker) WHERE role = 'feed' AND urgent > ?)",
                        (before, time.time() - 86400))      # a stock searched today keeps its older stories

    # ---------------------------------------------------------------- what was found
    def _rows(self, con, where: str, args: list, limit: int) -> list[dict]:
        out = []
        for r in con.execute(f"SELECT s.* FROM stories s WHERE {where} ORDER BY s.ts DESC LIMIT ?", [*args, limit]).fetchall():
            tick = {"about": [], "feed": []}
            for x in con.execute("SELECT ticker, role FROM story_tickers WHERE story_id = ? ORDER BY rowid", (r["id"],)):
                tick[x["role"]].append(x["ticker"])
            out.append({**{k: r[k] for k in ("id", "type", "title", "url", "publisher", "label", "published", "kind", "finding",
                                            "matters", "why", "reason", "basis", "same_as")},
                        "effect": effect(r["kind"], r["finding"]), "facts": json.loads(r["facts"] or "[]"), "tickers": tick["about"], "feeds": tick["feed"]})
        return out

    @staticmethod
    def _in(tickers: list[str], role: str) -> str:
        return f"s.id IN (SELECT story_id FROM story_tickers WHERE role = '{role}' AND ticker IN ({','.join('?' * len(tickers))}))"

    def kept(self, tickers: list[str] | None, days: float, limit: int = 60, role: str = "about") -> list[dict]:
        """Items worth knowing, newest first, each with the other reports of the same event under "also".
        tickers=None means every stock. role="feed" means listed under them, whoever they're about."""
        since = time.time() - days * 86400
        if tickers is not None and not tickers:
            return []
        with self.connect() as con:
            where = "s.state = 'kept' AND s.ts > ?" + (f" AND {self._in(tickers, role)}" if tickers else "")
            rows = self._rows(con, where, [since, *(tickers or [])], limit * 3)
        first = {r["id"]: {**r, "also": []} for r in rows}
        out = []
        for r in reversed(rows):            # oldest first, so a report joins the one it repeats
            root = first.get(r["same_as"])
            if root:
                root["also"].append({k: r[k] for k in ("title", "url", "publisher", "published")})
            else:
                out.append(first[r["id"]])
        return out[::-1][:limit]

    def skipped(self, ticker: str, days: float, limit: int = 40) -> list[dict]:
        with self.connect() as con:
            return self._rows(con, f"s.state = 'skipped' AND s.ts > ? AND {self._in([ticker], 'feed')}",
                              [time.time() - days * 86400, ticker], limit)

    def aside(self, ticker: str, days: float, limit: int = 40, role: str = "about") -> list[dict]:
        """Stories that name the stock but weren't worth keeping (skipped() lists the whole feed, whoever it's about)."""
        with self.connect() as con:
            return self._rows(con, f"s.state = 'skipped' AND s.ts > ? AND {self._in([ticker], role)}",
                              [time.time() - days * 86400, ticker], limit)

    def counts(self, tickers: list[str] | None = None, days: float = 7) -> dict:
        """{"waiting", "kept", "skipped"} over the last days, for these stocks' feeds or all."""
        with self.connect() as con:
            rows = con.execute("SELECT s.state, count(*) AS n FROM stories s WHERE s.ts > ?"
                               + (f" AND {self._in(tickers, 'feed')}" if tickers else "") + " GROUP BY s.state",
                               [time.time() - days * 86400, *(tickers or [])])
            n = {r["state"]: r["n"] for r in rows}
        return {"waiting": n.get("queued", 0) + n.get("reading", 0), "kept": n.get("kept", 0), "skipped": n.get("skipped", 0)}

    # ---------------------------------------------------------------- briefs
    def brief(self, ticker: str, fingerprint: str) -> dict | None:
        with self.connect() as con:
            r = con.execute("SELECT * FROM briefs WHERE ticker = ? AND fingerprint = ?", (ticker, fingerprint)).fetchone()
        return {**json.loads(r["answer"]), "made_at": r["made_at"]} if r else None

    def save_brief(self, ticker: str, fingerprint: str, answer: dict) -> None:
        with self.lock, self.connect() as con:
            con.execute("INSERT OR REPLACE INTO briefs VALUES (?, ?, ?, ?)",
                        (ticker, fingerprint, datetime.now(timezone.utc).isoformat(timespec="seconds"), json.dumps(answer)))
