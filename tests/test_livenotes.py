"""Notes from live TV (offline: the playlist, the sound and the model's replies are given)."""
import time

import pytest

from seasonality.livenotes import capture as C
from seasonality.livenotes import find as F
from seasonality.livenotes import notes as N
from seasonality.livenotes import runner as R
from seasonality.livenotes.store import KEEP, Store
from seasonality.newsdesk import llm

PLAYLIST = """#EXTM3U
#EXT-X-TARGETDURATION:5
#EXT-X-PROGRAM-DATE-TIME:2026-12-30T14:00:00.000+00:00
#EXTINF:5.0,
a.ts
#EXTINF:5.0,
https://x.example/b.ts
#EXT-X-DISCONTINUITY
#EXT-X-PROGRAM-DATE-TIME:2026-12-30T14:01:00Z
#EXTINF:4.5,
c.ts
"""
TALK = ("Good morning. Dollar Tree is opening 300 to 400 stores a year, says chief executive Mike Creedon, and he wants to win higher income shoppers. "
        "Oil is down two dollars at 77 a barrel, and Nvidia is falling. ") + "And we will keep watching this market for you here in New York all day long. " * 8
STORY = {"headline": "Dollar Tree to open 300 to 400 stores a year as Nvidia falls", "points": [
    {"quote": "Dollar Tree is opening 300 to 400 stores a year", "text": "Mike Creedon says the chain opens 300 to 400 stores a year."},
    {"quote": "he wants to win higher income shoppers", "text": "Creedon wants to attract shoppers with higher incomes."}]}


# ---------------------------------------------------------------- the stream
def test_pieces_carry_their_time():
    got = C.pieces(PLAYLIST, "https://y.example/live/list.m3u8")
    assert [(round(t - got[0][0]), n, u) for t, n, u in got] == [(0, 5.0, "https://y.example/live/a.ts"), (5, 5.0, "https://x.example/b.ts"), (60, 4.5, "https://y.example/live/c.ts")]


def test_windows_follow_each_other_without_gaps():
    found = [(1000.0 + 5 * n, 5.0, str(n)) for n in range(720)]         # an hour
    assert C.choose(found, None) == found[-60:]                         # the first time: the latest five minutes
    one = C.choose(found, 2000.0)
    two = C.choose(found, one[-1][0] + 5)
    assert len(one) == len(two) == 60 and int(two[0][2]) == int(one[-1][2]) + 1
    assert C.choose(found, 4400.0) == [] and C.choose([], None) == []   # not all broadcast yet
    assert C.choose(found, 5.0)[0] == found[0]                          # asleep for longer than the stream goes back


def test_a_run_waits_for_a_full_window(monkeypatch):
    now = 10_000.0
    listed = "#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:1970-01-01T02:46:40Z\n" + "#EXTINF:5.0,\np.ts\n" * 70
    monkeypatch.setattr(C, "fetch", lambda url: listed.encode() if url.endswith("m3u8") else b"x")
    monkeypatch.setattr(C, "decode", lambda sound: sound)
    monkeypatch.setattr(C, "transcribe", lambda sound: f"{len(sound)} pieces")
    out = C.capture(since=now, stream="https://y.example/s.m3u8")
    assert (out["start"], out["end"], out["text"]) == (now, now + 300, "60 pieces")
    assert C.capture(since=now + 300, stream=out["stream"]) == {"stream": out["stream"], "wait": 255}


def test_an_expired_address_is_looked_up_again(monkeypatch):
    def fetch(url):
        if "old" in url:
            raise C.requests.HTTPError("403")
        return PLAYLIST.encode()
    monkeypatch.setattr(C, "fetch", fetch)
    monkeypatch.setattr(C, "find_stream", lambda url: "https://y.example/new.m3u8")
    assert C.capture(since=1.8e9, stream="https://y.example/old.m3u8")["stream"].endswith("new.m3u8")


def test_a_line_repeated_over_music_is_kept_once():
    assert C.tidy([" Thank you. ", "Thank you.", "Thank you.", "", "Stocks fell."]) == "Thank you. Stocks fell."


# ---------------------------------------------------------------- the notes
def written(monkeypatch, *stories, text=TALK, before=()):
    monkeypatch.setattr(llm, "ask", lambda *a, **k: {"stories": list(stories)})
    return N.write(text, "Bloomberg", before)


def point(quote, text):
    return {"quote": quote, "text": text}


def test_a_story_becomes_a_note(monkeypatch):
    assert written(monkeypatch, STORY) == [{"headline": STORY["headline"], "points": [p["text"] for p in STORY["points"]]}]


@pytest.mark.parametrize("bad", [
    point("Dollar Tree is closing every store it has in Texas", "Creedon is closing stores."),           # words nobody said
    point("Oil is down two dollars at 77 a barrel", "Oil fell to $68 a barrel."),                        # a figure nobody said
    point("Oil is down two dollars at 77 a barrel", "The oil price fell, says Gary Gensler."),           # a name nobody said
    "nonsense",
])
def test_what_was_not_said_is_dropped(monkeypatch, bad):
    assert len(written(monkeypatch, {**STORY, "points": [*STORY["points"], bad]})[0]["points"]) == 2
    assert written(monkeypatch, {**STORY, "points": [STORY["points"][0], bad]}) == []                    # one point left: no story


def test_a_misheard_name_may_be_put_right():
    assert N.unheard("The chain, says Mike Creedon, is growing.", "says mike creeden") == []
    assert N.unheard("It was said by Gary Gensler.", "says gary cohn") == ["gensler"]


def test_the_same_story_is_told_once(monkeypatch):
    assert written(monkeypatch, STORY, before=["Dollar Tree plans 300 to 400 new stores a year"]) == [] and len(written(monkeypatch, STORY, STORY)) == 1
    assert not N.same("Dollar Tree to open 300 stores", "Fed holds rates as inflation cools")


def test_trailers_and_silence_make_no_notes(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "ask", lambda system, user, *a, **k: seen.append(user) or {"stories": []})
    N.write("In case you missed it on Surveillance. They nationalize 41 companies. Don't miss Bloomberg Surveillance every weekday. " + TALK, "Bloomberg")
    assert "nationalize" not in seen[0] and "Dollar Tree" in seen[0]
    assert N.write("Thank you.", "Bloomberg") == [] and len(seen) == 1


# ---------------------------------------------------------------- 24 hours, then gone
@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "live_notes.db")


def note(store, start, text="secretwords about stocks", headline="H"):
    store.add(start, start + 300, text)
    store.noted(store.queued(), [{"headline": headline, "points": ["a", "b"], "tickers": []}])


def test_everything_is_erased_after_a_day(store):
    now = time.time()
    with store.connect() as con:                # written the day before
        con.execute("INSERT INTO notes (window_id, start, headline, points, tickers) VALUES (1, ?, 'Yesterdaynote', '[]', '[]')", (now - KEEP - 60,))
        con.execute("INSERT INTO windows (id, start, \"end\", text) VALUES (99, ?, ?, 'yesterdaywords')", (now - KEEP - 60, now - KEEP))
    note(store, now - KEEP + 600, headline="New")
    assert [n["headline"] for n in store.notes()] == ["New"] and store.said(99) is None        # not given out even before it's erased
    assert b"yesterdaywords" in store.path.read_bytes()
    store.prune()
    left = store.path.read_bytes()
    assert b"yesterdaywords" not in left and b"Yesterdaynote" not in left and b"secretwords" in left


def test_one_server_captures(store):
    assert store.claim("a", 60) and not store.claim("b", 60) and store.claim("a", -1) and store.claim("b", 60)


def test_a_trailer_may_be_only_a_clip_and_its_sign_off():
    clip = "They nationalize 41 companies. " + "And that was the clip. " * 30 + "Don't miss Bloomberg Surveillance live every weekday. Oil fell."
    assert N.without_trailers(clip).strip() == "Oil fell."
    out = N.without_trailers("Stocks rose today. " + "We talked about it. " * 60 + clip)
    assert out.startswith("Stocks rose today.") and out.endswith("Oil fell.") and "41" not in out
    assert N.without_trailers("Investors don't miss much. Oil fell.") == "Investors don't miss much. Oil fell."


# ---------------------------------------------------------------- answers from what was said
SPOKEN = ("Welcome back to the program. Nvidia is falling because of new export rules, says our guest. Everybody has been watching that one closely. " + "And so it goes on here. " * 40
          + "In Cuba the strikes hit a missile site near Havana. The president spoke this morning. " + "We will see what comes of it. " * 40 + "Brent crude is at 87 dollars. The housing data are out.")


@pytest.mark.parametrize("q, symbols, want", [
    ("Why is Nvidia falling?", ["NVDA"], "export rules"),
    ("What did Bloomberg say about oil?", ["CL=F"], "87 dollars"),
    ("What did Bloomberg say about brent?", ["BZ=F"], "87 dollars"),
    ("What did Bloomberg say about Cuba?", [], "missile site"),
    ("Were there missile strikes near Havana?", [], "missile site"),
    ("What did Fidel say about Cuba?", [], None),                       # someone who never came up
    ("How did Apple do last quarter?", ["AAPL"], None),
    ("What did they say about bananas on TV?", [], None),
    ("Any news?", [], "export rules"),                                  # nothing to look for: the latest stories
])
def test_what_was_said_about_a_question(store, q, symbols, want):
    now = time.time()
    store.add(now - 600, now - 300, SPOKEN)
    store.noted(store.queued(), [{"headline": "Nvidia falls on export rules", "points": ["a", "b"], "tickers": []}])
    if q == "Any news?":
        q = "What are they saying on Bloomberg?"
    got = F.sources(q, symbols, {}, store)
    assert (want in got[0]["text"]) if want else got == [], got
    for s in got:
        assert len(s["text"]) <= F.SIZE + 300 and s["kind"] == "live" and now - 600 <= s["start"]


def test_two_names_that_never_meet(store):
    now = time.time()
    for n, text in enumerate(["Trump spoke.", "Trump left.", "Trump is back.", "Taiwan is an island."]):
        store.add(now - 2000 + 300 * n, now - 1700 + 300 * n, text)
    assert [s["text"] for s in F.sources("What did Trump say about Taiwan?", [], {}, store)] == ["Taiwan is an island."]


def test_what_is_older_than_a_day_is_no_source(store):
    with store.connect() as con:
        con.execute('INSERT INTO windows (start, "end", text) VALUES (?, ?, ?)', (time.time() - KEEP - 60, time.time() - KEEP, SPOKEN))
    assert F.sources("Why is Nvidia falling?", ["NVDA"], {}, store) == [] and not store.any()


def test_an_answer_from_tv(store, runner, monkeypatch):
    from seasonality.newsdesk import answer as A
    monkeypatch.setattr(R, "get", lambda: runner)
    store.add(time.time() - 600, time.time() - 300, SPOKEN)
    asked = []
    monkeypatch.setattr(llm, "ask", lambda system, user, *a, **k: asked.append((system, user)) or {"answered": True, "points": [
        {"text": "Bloomberg reported that the strikes hit a missile site near Havana.", "sources": [1]}, {"text": "In Cuba, says Gary Gensler, a site was hit.", "sources": [1]}]})
    out = A.answer(None, [], "x", "What did Bloomberg say about Cuba?", scope="news", tv=True)        # store None: no story is looked up
    assert [p["text"] for p in out["points"]] == ["Someone on Bloomberg said the strikes hit a missile site near Havana."] and out["dropped"] == 1
    assert "missile site" in out["sources"][0]["text"] and "live talk" in asked[0][0]


def test_answers_forget_tv_after_a_day(tmp_path, monkeypatch):
    from seasonality.newsdesk import metrics as M
    from seasonality.newsdesk.store import Store as News
    news, now = News(tmp_path / "news.db"), time.time()
    m = M.Metrics(news)
    src = lambda n, start: {"n": n, "kind": "live", "title": "t", "publisher": F.PUBLISHER, "url": None, "published": "2026-12-30", "start": start, "text": f"secretwords{n}"}
    story = {"n": 3, "kind": "story", "title": "t", "publisher": "p", "url": None, "published": "2026-12-30", "text": "kept"}
    m.record("question", [], "q?", {"sources": [src(1, now - KEEP - 9), src(2, now - 60), story]}, 0, 1, {"answered": True, "dropped": 0, "points": [
        {"text": "oldsentence", "sources": [1, 3]}, {"text": "newsentence", "sources": [2]}, {"text": "from a story", "sources": [3]}]}, chat="a" * 16)
    with news.connect() as con:
        con.execute("INSERT INTO answer_facts (point_id, fact, verdict, quote, basis) VALUES (1, 'oldfact', 'true', 'oldquote', 'notes')")
        con.execute("UPDATE answer_points SET state = 'checked' WHERE id = 1")
    assert m.forget_tv(now - KEEP) == 1 and m.forget_tv(now - KEEP) == 0
    assert [p["text"] for p in m.chat("a" * 16, 2)[0]["points"]] == ["newsentence", "from a story"]
    assert m.report()["score"]["true"] == 1                             # the verdict stays, its words don't
    left = b"".join(f.read_bytes() for f in tmp_path.glob("news.db*"))
    assert [w for w in (b"secretwords1", b"oldsentence", b"oldfact", b"oldquote") if w in left] == [] and b"secretwords2" in left


def test_only_this_computer_gets_answers_from_tv(runner, monkeypatch):
    from seasonality.newsdesk import runner as ND
    from seasonality.web.app import app
    got = []
    monkeypatch.setattr(R, "get", lambda: runner)
    monkeypatch.setattr(ND, "enabled", lambda: True)
    monkeypatch.setattr(ND, "get", lambda: type("D", (), {"answer": lambda self, *a: got.append(a[-1]) or {}})())
    note(runner.store, time.time() - 60)
    c, body = app.test_client(), {"symbols": [], "question": "q?", "scope": "news"}
    c.post("/api/newsdesk/ask", json=body)
    c.post("/api/newsdesk/ask", json=body, environ_base={"REMOTE_ADDR": "192.168.1.9"})
    assert got == [True, False]
    find = lambda q: c.get("/api/newsdesk/find", query_string={"q": q, "on": "NVDA"}).get_json()
    d = find("What did Bloomberg say about Cuba?")
    assert d["tv"] and d["symbols"] == [] and find("Why is Nvidia falling?")["tv"] is False


# ---------------------------------------------------------------- the loop
@pytest.fixture
def runner(store, monkeypatch):
    monkeypatch.setattr(R, "missing", lambda: None)
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    monkeypatch.setattr(llm, "ask", lambda *a, **k: {"stories": [STORY]})
    r = R.Runner(store)
    r.replies, r.asked = [], []
    monkeypatch.setattr(r, "_run", lambda ask: r.asked.append(ask) or r.replies.pop(0))
    return r


def test_off_it_only_erases(runner, store):
    store.add(time.time() - KEEP - 1000, 0, "old")
    assert runner.step() == R.PRUNE_EVERY and runner.asked == []
    with store.connect() as con:
        assert con.execute("SELECT count(*) FROM windows").fetchone()[0] == 0


def test_listens_writes_and_goes_on_from_there(runner):
    now = time.time()
    runner.turn(True)
    runner.replies += [{"stream": "s", "start": now - 300, "end": now, "text": TALK}, {"stream": "s", "wait": 290}]
    assert runner.step() <= 0                                       # there may be more to catch up on
    assert 280 < runner.step() <= 290
    assert [a["since"] for a in runner.asked] == [None, now] and runner.asked[1]["stream"] == "s"
    v = runner.view()
    assert v["on"] and v["notes"][0]["headline"] == STORY["headline"] and v["notes"][0]["tickers"] == ["NVDA"] and v["problem"] is None
    runner.turn(False)
    assert runner.view()["on"] is False and len(runner.view()["notes"]) == 1       # kept till its time is up


def test_without_the_model_the_transcript_waits(runner, monkeypatch):
    now = time.time()
    runner.turn(True)
    monkeypatch.setattr(llm, "status", lambda: {"ok": False, "model": "test", "note": "Ollama isn't running."})
    runner.replies += [{"stream": "s", "start": now - 300, "end": now, "text": TALK}, {"error": "The channel is off air.", "wait": 600}]
    runner.step()
    assert runner.view()["problem"] == "Ollama isn't running." and runner.view()["notes"] == []
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    assert 590 < runner.step() <= 600
    assert runner.view()["problem"] == "The channel is off air." and len(runner.view()["notes"]) == 1


def test_a_window_the_model_cannot_do_is_given_up(runner, monkeypatch):
    now = time.time()
    monkeypatch.setattr(llm, "ask", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("cut off")))
    runner.turn(True)
    runner.replies.append({"stream": "s", "start": now - 300, "end": now, "text": TALK})
    runner.step()
    assert runner.store.queued() is None


def test_api(runner, monkeypatch):
    from seasonality.web.app import app
    monkeypatch.setattr(R, "get", lambda: runner)
    c, away = app.test_client(), {"REMOTE_ADDR": "192.168.1.9"}
    assert c.get("/api/live/notes").get_json()["on"] is False
    assert c.post("/api/live/notes", json={"on": True}, environ_base=away).status_code == 403
    assert c.post("/api/live/notes", json={"on": True}).get_json()["on"] is True and c.post("/api/live/notes", json={"on": 1}).status_code == 400
    note(runner.store, time.time() - 60)
    w = c.get("/api/live/notes").get_json()["notes"][0]["window_id"]
    assert "secretwords" in c.get(f"/api/live/said/{w}").get_json()["text"] and c.get("/api/live/said/999").status_code == 404
    assert c.get(f"/api/live/said/{w}", environ_base=away).status_code == 403
    monkeypatch.setattr(R, "missing", lambda: "Live notes need two more packages.")
    assert c.post("/api/live/notes", json={"on": True}).status_code == 422
