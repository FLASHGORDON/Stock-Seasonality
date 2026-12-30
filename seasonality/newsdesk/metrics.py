"""How well the news answers do: how long each took, and what share of its facts are true. Settings → Metrics.

Every brief and answer the model writes is recorded in cache/news.db with where its time went. Its sentences then wait for
the background loop, which has judge.py check them one at a time when nobody is waiting for the model.

The page asks the news and the filings separately, so a question is two rows in `answers`; the report puts them back together.

Accuracy = true / (true + wrong + not in the source). "Unsure" facts are left out. Your own verdict replaces the checker's.
"""
from __future__ import annotations

import hashlib
import json
import logging
import statistics
import time
from datetime import datetime

from seasonality.newsdesk import answer as A
from seasonality.newsdesk import judge, llm

log = logging.getLogger(__name__)

PARTS = ("reading_s", "sources_s", "queue_s", "load_s", "writing_s")
CLAIM = 5 * 60
MAX_TRIES = 3
RECENT = 50
TURNS = ("single", "1", "2", "3", "4")      # a question alone, or its place in a conversation (4: and later)
TOGETHER = 3           # seconds: a news row and a filings row that started this close are one question
ERASED = "(Erased: this came from live TV, which is kept for 24 hours.)"
SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, symbols TEXT NOT NULL, question TEXT NOT NULL,
    model TEXT NOT NULL, prompt TEXT NOT NULL, answered INTEGER NOT NULL, dropped INTEGER NOT NULL, error TEXT,
    reading_s REAL, sources_s REAL, queue_s REAL, load_s REAL, writing_s REAL, total_s REAL, tokens INTEGER
);
CREATE TABLE IF NOT EXISTS answer_points (
    id INTEGER PRIMARY KEY, answer_id INTEGER NOT NULL REFERENCES answers(id), text TEXT NOT NULL, sources TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued', claimed REAL NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS answer_facts (
    id INTEGER PRIMARY KEY, point_id INTEGER NOT NULL REFERENCES answer_points(id), fact TEXT NOT NULL, verdict TEXT NOT NULL,
    quote TEXT NOT NULL, basis TEXT NOT NULL, yours TEXT
);
CREATE INDEX IF NOT EXISTS answers_by_time ON answers (ts);
CREATE INDEX IF NOT EXISTS points_by_answer ON answer_points (answer_id);
CREATE INDEX IF NOT EXISTS points_by_state ON answer_points (state);
CREATE INDEX IF NOT EXISTS facts_by_point ON answer_facts (point_id);
"""


def prompt_version(follow_up: bool = False) -> str:
    """Changes when the wording or limits of the answer prompt do, so before and after can be compared. Follow-ups have a prompt of their own."""
    parts = [A.SYSTEM, A.LIVE, A.BRIEF, A.FILINGS_BRIEF, A.ANSWER, A.SCHEMA, A.MAX_ITEMS, A.MAX_FILINGS, A.DAYS, A.STOCK_DAYS]
    if follow_up:
        parts += [A.REWRITE, A.HISTORY, A.CARRIED]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:6]


class Metrics:
    def __init__(self, store):
        self.store = store
        with store.lock, store.connect() as con:
            con.executescript(SCHEMA)
            have = {c["name"] for c in con.execute("PRAGMA table_info(answers)")}
            for name, kind in (("chat", "TEXT"), ("turn", "INTEGER NOT NULL DEFAULT 1"), ("means", "TEXT")):      # caches from before conversations
                if name not in have:
                    con.execute(f"ALTER TABLE answers ADD COLUMN {name} {kind}")
            con.execute("CREATE INDEX IF NOT EXISTS answers_by_chat ON answers (chat)")

    # ---------------------------------------------------------------- recording
    def record(self, kind: str, symbols: list[str], question: str, stats: dict, reading: float, elapsed: float,
               out: dict | None = None, error: str | None = None, chat: str | None = None, turn: int = 1, means: str | None = None) -> int:
        """One brief or answer. `reading` is how long the page first waited for new stories to be read, `elapsed` the
        server's own time, and `stats` what answer.py and llm.py measured on the way. `means`: a follow-up as a full question."""
        out = out or {"answered": False, "points": [], "dropped": 0}
        by_n = {s["n"]: s for s in stats.get("sources") or []}
        with self.store.lock, self.store.connect() as con:
            row = con.execute(
                "INSERT INTO answers (ts, kind, symbols, question, model, prompt, answered, dropped, error, reading_s, sources_s, "
                "queue_s, load_s, writing_s, total_s, tokens, chat, turn, means) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), kind, ",".join(symbols), question, stats.get("model") or llm.model(), prompt_version(turn > 1), out["answered"], out["dropped"], error,
                 reading, *(stats.get(p) for p in PARTS[1:]), reading + elapsed, stats.get("tokens"), chat, turn, means)).lastrowid
            con.executemany("INSERT INTO answer_points (answer_id, text, sources) VALUES (?, ?, ?)",
                            [(row, p["text"], json.dumps([by_n[n] for n in p["sources"]])) for p in out["points"]])
        return row

    def chat(self, chat: str, before: int) -> list[dict]:
        """A conversation's questions before this turn, with what was shown for them, oldest first: [{"question", "symbols", "points": [{"text", "sources": [with their text]}]}]."""
        out = {}
        with self.store.connect() as con:
            for r in con.execute("SELECT a.turn, coalesce(a.means, a.question) question, a.symbols, p.text, p.sources FROM answers a LEFT JOIN answer_points p ON p.answer_id = a.id AND a.answered "
                                 "WHERE a.chat = ? AND a.turn < ? ORDER BY a.turn, a.id, p.id", (chat, before)):
                q = out.setdefault(r["turn"], {"question": r["question"], "symbols": [], "points": []})
                q["symbols"] = list(dict.fromkeys([*q["symbols"], *filter(None, r["symbols"].split(","))]))
                if r["text"] and r["text"] != ERASED:
                    q["points"].append({"text": r["text"], "sources": json.loads(r["sources"])})
        return list(out.values())

    def forget_tv(self, before: float) -> int:
        """Erase the sentences that rest on what was said on TV before then, with the transcript they quote: it's kept for 24 hours
        (seasonality/livenotes). How long the answer took and the verdicts on it stay. -> how many sentences"""
        with self.store.lock, self.store.connect() as con:
            old = [p["id"] for p in con.execute("SELECT id, sources FROM answer_points WHERE sources LIKE '%\"kind\": \"live\"%' AND text != ?", (ERASED,))
                   if any(s["kind"] == "live" and s["start"] < before for s in json.loads(p["sources"]))]
            for i in old:
                con.execute("UPDATE answer_points SET text = ?, sources = '[]', state = CASE state WHEN 'checked' THEN state ELSE 'failed' END WHERE id = ?", (ERASED, i))
                con.execute("UPDATE answer_facts SET fact = ?, quote = '' WHERE point_id = ?", (ERASED, i))
        if old:
            with self.store.lock, self.store.connect() as con:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")      # the write-ahead log has a copy
        return len(old)

    # ---------------------------------------------------------------- checking
    def check_next(self) -> bool:
        """Check one sentence, the newest answer's first. False when there's nothing to check."""
        now = time.time()
        with self.store.lock, self.store.connect() as con:
            con.execute("BEGIN IMMEDIATE")      # the app and a terminal server can share one cache
            p = con.execute("SELECT * FROM answer_points WHERE state = 'queued' OR (state = 'checking' AND claimed < ?) "
                            "ORDER BY answer_id DESC, id LIMIT 1", (now - CLAIM,)).fetchone()
            if p is None:
                return False
            con.execute("UPDATE answer_points SET state = 'checking', claimed = ? WHERE id = ?", (now, p["id"]))
        try:
            facts = judge.check(p["text"], json.loads(p["sources"]))
        except Exception as e:
            count = not (isinstance(e, llm.LLMError) and e.down)       # Ollama being closed isn't the sentence's fault
            with self.store.lock, self.store.connect() as con:
                con.execute("UPDATE answer_points SET tries = tries + ?, state = CASE WHEN tries + ? >= ? THEN 'failed' ELSE 'queued' END "
                            "WHERE id = ?", (count, count, MAX_TRIES, p["id"]))
            raise
        with self.store.lock, self.store.connect() as con:
            # Only if still ours: another server may have taken over a check that ran past CLAIM
            if con.execute("UPDATE answer_points SET state = 'checked' WHERE id = ? AND state = 'checking' AND claimed = ?", (p["id"], now)).rowcount:
                con.executemany("INSERT INTO answer_facts (point_id, fact, verdict, quote, basis) VALUES (?, ?, ?, ?, ?)",
                                [(p["id"], f["fact"], f["verdict"], f["quote"], f["basis"]) for f in facts])
        return True

    def overrule(self, fact_id: int, yours: str | None) -> bool:
        with self.store.lock, self.store.connect() as con:
            return bool(con.execute("UPDATE answer_facts SET yours = ? WHERE id = ?", (yours, fact_id)).rowcount)

    # ---------------------------------------------------------------- the Metrics page
    def report(self, days: int | None = 30, kind: str | None = None, turn: str | None = None) -> dict:
        """Everything the page shows, for the last `days` (None: all), one kind of answer (None: both), and one of TURNS or "multi", every
        question of a conversation (None: any). The table by turn is there whichever turn is picked, to compare."""
        with self.store.connect() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM answers WHERE ts > ? AND (? IS NULL OR kind = ?) ORDER BY ts DESC, id DESC",
                                                 (time.time() - days * 86400 if days else 0, kind, kind))]
            points, facts = {}, {}
            for p in con.execute("SELECT id, answer_id, text, state, sources FROM answer_points ORDER BY id"):
                points.setdefault(p["answer_id"], []).append(dict(p))
            for f in con.execute("SELECT * FROM answer_facts ORDER BY id"):
                facts.setdefault(f["point_id"], []).append(dict(f))
        for r in rows:
            r["points"] = points.get(r["id"], [])
            for p in r["points"]:
                p["facts"] = sorted(facts.get(p["id"], []), key=_worst)
                srcs = json.loads(p["sources"])
                p["from"] = "filings" if srcs and all(s.get("kind") == "filing" for s in srcs) else "news"
                p["sources"] = [{k: s.get(k) for k in ("title", "publisher", "url")} for s in srcs]
        asked = _questions(rows)
        by_turn = {t: [r for r in asked if r["place"] == t] for t in TURNS}
        chats = {r["chat"] for r in asked if r["turns"] > 1}
        rows = [r for r in asked if turn is None or r["place"] == turn or turn == "multi" and r["turns"] > 1]
        by_day, versions = {}, {}
        for r in sorted(rows, key=lambda r: r["ts"]):
            by_day.setdefault(datetime.fromtimestamp(r["ts"]).date().isoformat(), []).append(r)
            versions.setdefault((r["model"], r["prompt"]), []).append(r)
        every = [f for r in rows for p in r["points"] for f in p["facts"]]
        ruled = [f for f in every if f["yours"] and f["verdict"] != "unsure"]
        timed = [r for r in rows if _timed(r)]
        return {
            **_group(rows), "failed": sum(bool(r["error"]) for r in rows), "dropped": sum(r["dropped"] for r in rows),
            "unanswered": sum(not r["answered"] and not r["error"] for r in rows),
            "waiting": sum(p["state"] in ("queued", "checking") for r in rows for p in r["points"]),
            "unchecked": sum(p["state"] == "failed" for r in rows for p in r["points"]),
            "parts": {k: statistics.fmean(r[k] or 0 for r in timed) for k in PARTS} if timed else None,
            "reviewed": sum(bool(f["yours"]) for f in every), "ruled": len(ruled),
            "agreed": sum((f["yours"] == "true") == (f["verdict"] == "true") for f in ruled),
            "daily": [{"day": d, **_group(rs)} for d, rs in by_day.items()],
            "versions": [{"model": m, "prompt": p, "since": rs[0]["ts"], "follow_up": p == prompt_version(True),
                          "current": m == llm.model() and p in (prompt_version(), prompt_version(True)), **_group(rs)}
                         for (m, p), rs in reversed(versions.items())],
            "turns": [{"turn": t, **_group(rs)} for t, rs in by_turn.items() if rs],
            "chats": len(chats), "chat_questions": sum(r["turns"] > 1 for r in asked),
            "recent": rows[:RECENT],
        }


def _worst(f: dict) -> int:
    """Sorts facts by what needs a look: wrong, not in the source, unsure, true."""
    return ("wrong", "missing", "unsure", "true").index(f["yours"] or f["verdict"])


def _questions(rows: list[dict]) -> list[dict]:
    """One row per question, or brief, from its news row and its filings row. A conversation's questions stay together, in the order they
    were asked; the newest comes first."""
    asked, alone = {}, {}
    for r in rows:
        if r["chat"]:
            asked.setdefault((r["chat"], r["turn"]), []).append(r)
            continue
        start, same = r["ts"] - r["total_s"], (r["kind"], r["question"] or r["symbols"])       # no id: both waited since the same moment
        near = alone.get(same)
        if near and len(near) == 1 and abs(near[0]["ts"] - near[0]["total_s"] - start) < TOGETHER:
            near.append(r)
        else:
            asked[r["id"]] = alone[same] = [r]
    out, last, turns = [_merged(rs) for rs in asked.values()], {}, {}
    for r in out:
        r["chat"] = r["chat"] or f"alone{r['id']}"
        last[r["chat"]] = max(last.get(r["chat"], 0), r["ts"])
        turns[r["chat"]] = turns.get(r["chat"], 0) + 1
    for r in out:
        r["turns"] = turns[r["chat"]] if r["kind"] == "question" else 0
        r["place"] = None if not r["turns"] else "single" if r["turns"] == 1 else str(min(r["turn"], 4))
    return sorted(out, key=lambda r: (-last[r["chat"]], r["turn"]))


def _merged(rows: list[dict]) -> dict:
    """The two were asked at once, so the time is the slower one's. It failed only if neither answered."""
    main = max(rows, key=lambda r: (_timed(r), r["total_s"]))
    error, answered = next((r["error"] for r in rows if r["error"]), None), any(r["answered"] for r in rows)
    out = {**main, "id": min(r["id"] for r in rows), "ts": max(r["ts"] for r in rows), "symbols": max((r["symbols"] for r in rows), key=len),
           "answered": answered, "error": None if answered else error, "part_error": error if answered else None, "dropped": sum(r["dropped"] for r in rows),
           "points": sorted((p for r in rows for p in r["points"]), key=lambda p: min(map(_worst, p["facts"]), default=9))}
    return {**out, "score": _score([out])}


def _timed(r: dict) -> bool:
    """Did the model write something? A failed answer, or one with no stored news to write from, says nothing about speed."""
    return not r["error"] and r["writing_s"] is not None


def _score(rows: list[dict]) -> dict:
    n = dict.fromkeys(judge.VERDICTS, 0)
    for r in rows:
        for p in r["points"]:
            for f in p["facts"]:
                n[f["yours"] or f["verdict"]] += 1
    counted = n["true"] + n["wrong"] + n["missing"]
    return {**n, "facts": counted, "accuracy": n["true"] / counted if counted else None}


def _group(rows: list[dict]) -> dict:
    t = sorted(r["total_s"] for r in rows if _timed(r))
    return {"answers": len(rows), "answered": sum(bool(r["answered"]) for r in rows), "timed": len(t), "median_s": statistics.median(t) if t else None,
            "slow_s": t[max(0, -(-len(t) * 9 // 10) - 1)] if t else None, "score": _score(rows)}      # 9 in 10 were at least this fast
