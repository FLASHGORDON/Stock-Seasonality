"""cache/live_notes.db: what was said on TV and the notes on it, for 24 hours.

    windows   five minutes of transcript each; state "queued" until its notes are written
    notes     a headline and its points
    state     on or off, where the next window starts, the stream's address, which server is capturing

Everything is erased 24 hours after it was said (secure_delete: overwritten, not only unlinked). The app does it every few minutes while it
runs, on or off, and first thing when it starts. Nothing older is ever given out, erased yet or not.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from seasonality.config.paths import CACHE_DIR

PATH = CACHE_DIR / "live_notes.db"
KEEP = 24 * 3600
SCHEMA = """
CREATE TABLE IF NOT EXISTS windows (id INTEGER PRIMARY KEY, start REAL NOT NULL, "end" REAL NOT NULL, text TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued', tries INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, window_id INTEGER NOT NULL, start REAL NOT NULL, headline TEXT NOT NULL,
    points TEXT NOT NULL, tickers TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
MAX_TRIES = 3


class Store:
    def __init__(self, path: Path = PATH):
        self.path, self.lock = Path(path), threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        with self.lock:
            con = sqlite3.connect(self.path, timeout=20)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA secure_delete = ON")
            try:
                with con:
                    yield con
            finally:
                con.close()

    # ---------------------------------------------------------------- state
    def get(self, key: str, default=None):
        with self.connect() as con:
            row = con.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, **values) -> None:
        with self.connect() as con:
            con.executemany("INSERT OR REPLACE INTO state VALUES (?, ?)", [(k, json.dumps(v)) for k, v in values.items()])

    def claim(self, who: str, seconds: float) -> bool:
        """Only one server captures: the app and one started in a terminal can share this file."""
        now = time.time()
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT value FROM state WHERE key = 'holder'").fetchone()
            held, until = json.loads(row["value"]) if row else ("", 0)
            if held != who and until > now:
                return False
            con.execute("INSERT OR REPLACE INTO state VALUES ('holder', ?)", (json.dumps([who, now + seconds]),))
        return True

    # ---------------------------------------------------------------- what was said
    def prune(self) -> int:
        old = time.time() - KEEP
        with self.connect() as con:
            con.execute("DELETE FROM notes WHERE start < ?", (old,))
            return con.execute("DELETE FROM windows WHERE start < ?", (old,)).rowcount

    def add(self, start: float, end: float, text: str) -> None:
        with self.connect() as con:
            con.execute('INSERT INTO windows (start, "end", text) VALUES (?, ?, ?)', (start, end, text))

    def queued(self) -> dict | None:
        """The oldest window without its notes yet."""
        with self.connect() as con:
            row = con.execute("SELECT * FROM windows WHERE state = 'queued' AND start >= ? ORDER BY start LIMIT 1", (time.time() - KEEP,)).fetchone()
        return dict(row) if row else None

    def noted(self, window: dict, stories: list[dict]) -> None:
        with self.connect() as con:
            if con.execute("UPDATE windows SET state = 'noted' WHERE id = ? AND state = 'queued'", (window["id"],)).rowcount:
                con.executemany("INSERT INTO notes (window_id, start, headline, points, tickers) VALUES (?, ?, ?, ?, ?)",
                                [(window["id"], window["start"], s["headline"], json.dumps(s["points"]), json.dumps(s["tickers"])) for s in stories])

    def failed(self, window: dict) -> None:
        with self.connect() as con:
            con.execute("UPDATE windows SET tries = tries + 1, state = CASE WHEN tries + 1 >= ? THEN 'failed' ELSE state END WHERE id = ?", (MAX_TRIES, window["id"]))

    def notes(self, limit: int = 1000) -> list[dict]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM notes WHERE start >= ? ORDER BY start DESC, id LIMIT ?", (time.time() - KEEP, limit)).fetchall()
        return [{**dict(r), "points": json.loads(r["points"]), "tickers": json.loads(r["tickers"])} for r in rows]

    def any(self) -> bool:
        with self.connect() as con:
            return con.execute("SELECT 1 FROM windows WHERE start >= ? LIMIT 1", (time.time() - KEEP,)).fetchone() is not None

    def windows(self) -> list[dict]:
        """Everything said in the last 24 hours, latest first."""
        with self.connect() as con:
            return [dict(r) for r in con.execute('SELECT id, start, "end", text FROM windows WHERE start >= ? ORDER BY start DESC', (time.time() - KEEP,))]

    def said(self, window_id: int) -> dict | None:
        with self.connect() as con:
            row = con.execute('SELECT start, "end", text FROM windows WHERE id = ? AND start >= ?', (window_id, time.time() - KEEP)).fetchone()
        return dict(row) if row else None
