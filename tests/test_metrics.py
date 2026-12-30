"""Settings → Metrics: timing and fact checks of the news answers (offline: the model's replies are given)."""
import os
import pytest

from seasonality.newsdesk import answer as A
from seasonality.newsdesk import judge, llm, runner
from seasonality.newsdesk.store import Store

SOURCE = {"n": 1, "kind": "story", "title": "Nvidia buys Example Labs", "publisher": "Example Wire", "url": "https://x.example/1",
          "published": "2026-12-23T12:00:00Z", "text": "Nvidia agreed to buy Example Labs for $1.5 billion."}
ARTICLE = "Nvidia said on Tuesday it will buy the chip designer Example Labs for $1.5 billion in cash. The deal should close in March."
POINT = "Nvidia will buy Example Labs for $1.5 billion, closing in March."
ANSWER = {"answered": True, "points": [{"text": POINT, "sources": [1]}, {"text": "It paid $9 billion.", "sources": [1]}]}
FACTS = {"facts": ["Nvidia will buy Example Labs for $1.5 billion.", "The deal is closing in March."]}


def checks(*rows):
    return {"checks": [{"n": n, "quote": q, "verdict": v} for n, (q, v) in enumerate(rows, 1)]}


GOOD = checks(("will buy the chip designer Example Labs for $1.5 billion", "true"), ("The deal should close in March", "true"))


@pytest.fixture
def replies(monkeypatch):
    queue = []

    def ask(system, user, schema, max_tokens=700, urgent=False, stats=None, name=None):
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        if stats is not None:
            stats.update(queue_s=0.5, load_s=1.0, writing_s=4.0, tokens=80)
        return a
    monkeypatch.setattr(llm, "ask", ask)
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    monkeypatch.setattr(judge.AR, "full", lambda url, words: {"status": "ok", "text": ARTICLE})
    return queue


@pytest.fixture
def desk(tmp_path, monkeypatch, replies):
    monkeypatch.setattr(A, "sources", lambda store, *a: [SOURCE])
    return runner.Desk(Store(tmp_path / "news.db"))


# ---------------------------------------------------------------- the checker
def test_each_fact_gets_a_verdict_with_its_proof(replies):
    replies += [FACTS, GOOD]
    out = judge.check(POINT, [SOURCE])
    assert [(f["verdict"], f["basis"]) for f in out] == [("true", "article")] * 2 and "Example Labs" in out[0]["quote"]


@pytest.mark.parametrize("quote, said, verdict", [
    ("The deal should close in March", "true", "true"),
    ("The deal closes some time in the spring of next year", "true", "unsure"),       # an invented quote proves nothing
    ("", "wrong", "unsure"),
    ("The deal should close in March", "wrong", "wrong"),
    ("", "missing", "missing"),
    ("The deal should close in March", "missing", "unsure"),                           # it found the passage after all
    ("", "nonsense", "unsure"),
])
def test_a_verdict_needs_proof(replies, quote, said, verdict):
    replies += [{"facts": ["The deal is closing in March."]}, checks((quote, said))]
    assert judge.check("The deal is closing in March.", [SOURCE])[0]["verdict"] == verdict


def test_true_needs_the_figure_in_the_source(replies):
    text = "It paid $1.7 billion."
    replies += [{"facts": [text]}, checks(("for $1.5 billion in cash", "true"))]
    assert judge.check(text, [SOURCE])[0]["verdict"] == "unsure"


def test_what_the_split_lost_or_added_is_put_right(replies):
    replies += [{"facts": ["Nvidia will buy Example Labs for $1.5 billion.", "It has 900 engineers."]}, checks(("", "missing"), ("", "missing"))]
    long = "Nvidia will buy Example Labs for $1.5 billion because rivals wanted its engineers."
    assert [f["fact"] for f in judge.check(long, [SOURCE])] == ["Nvidia will buy Example Labs for $1.5 billion.", long]


def test_notes_are_used_when_the_page_cannot_be_read(replies, monkeypatch):
    monkeypatch.setattr(judge.AR, "full", lambda url, words: {"status": "unavailable"})
    replies += [{"facts": [SOURCE["text"]]}, checks(("agreed to buy Example Labs", "true"))]
    assert judge.check(SOURCE["text"], [SOURCE])[0]["basis"] == "notes"


# ---------------------------------------------------------------- recording and the report
def test_an_answer_is_timed_checked_and_reported(desk, replies):
    replies += [ANSWER, FACTS, checks(("will buy the chip designer Example Labs", "true"), ("", "missing"))]
    desk.answer(["NVDA"], "what did Nvidia buy?", waited=10)
    r = desk.metrics.report()
    assert (r["answers"], r["dropped"], r["waiting"], r["score"]["accuracy"]) == (1, 1, 1, None)     # the $9 billion never showed
    assert r["median_s"] >= 10 and r["parts"]["reading_s"] == 10 and r["parts"]["writing_s"] == 4
    assert desk.metrics.check_next() and not desk.metrics.check_next()
    r = desk.metrics.report()
    assert r["score"]["accuracy"] == 0.5 and r["waiting"] == 0 and r["daily"][0]["score"]["facts"] == 2 and r["versions"][0]["current"]
    assert desk.metrics.report(kind="brief")["answers"] == 0


def test_your_verdict_replaces_the_checkers(desk, replies):
    replies += [ANSWER, FACTS, checks(("will buy the chip designer Example Labs", "true"), ("", "missing"))]
    desk.answer(["NVDA"], "q?")
    desk.metrics.check_next()
    b, a = desk.metrics.report()["recent"][0]["points"][0]["facts"]      # what isn't true comes first
    assert (a["verdict"], b["verdict"]) == ("true", "missing")
    desk.metrics.overrule(b["id"], "true")
    desk.metrics.overrule(a["id"], "true")
    r = desk.metrics.report()
    assert (r["score"]["accuracy"], r["reviewed"], r["ruled"], r["agreed"]) == (1.0, 2, 2, 1)
    desk.metrics.overrule(b["id"], None)
    assert desk.metrics.report()["score"]["accuracy"] == 0.5 and not desk.metrics.overrule(999, "true")


def ask(desk, replies, question="q?", *a, answer=ANSWER, scopes=("news", "filings")):
    """One question as the page asks it: the news and the filings, at the same moment."""
    for scope in scopes:
        replies.append(answer)
        desk.answer(["NVDA"], question, 0, scope, None, *a)


def test_news_and_filings_are_one_question(desk, replies):
    ask(desk, replies, "old?")                       # no chat id, as before conversations: matched by when they started
    ask(desk, replies, "new?", "a" * 16, 1)
    replies += [llm.LLMError("cut off")]
    with pytest.raises(llm.LLMError):
        desk.answer(["NVDA"], "half?", 0, "news", None, "b" * 16, 1)
    ask(desk, replies, "half?", "b" * 16, 1, scopes=["filings"])
    r = desk.metrics.report()
    assert [(q["question"], len(q["points"])) for q in r["recent"]] == [("half?", 1), ("new?", 2), ("old?", 2)] and (r["answers"], r["failed"]) == (3, 0)
    assert r["recent"][0]["part_error"] == "cut off" and r["dropped"] == 5


def test_the_same_question_asked_again_later_is_another(desk, replies):
    ask(desk, replies)
    with desk.store.connect() as con:
        con.execute("UPDATE answers SET ts = ts - 60")
    ask(desk, replies)
    assert desk.metrics.report()["answers"] == 2


def test_turns_can_be_told_apart(desk, replies):
    ask(desk, replies, "alone?", "a" * 16, 1)
    for n in range(1, 6):
        ask(desk, replies, f"q{n}?", "b" * 16, n)
    ask(desk, replies, "alone too?", "c" * 16, 1)
    r = desk.metrics.report()
    assert [(t["turn"], t["answers"]) for t in r["turns"]] == [("single", 2), ("1", 1), ("2", 1), ("3", 1), ("4", 2)]
    assert (r["chats"], r["chat_questions"]) == (1, 5) and [q["question"] for q in r["recent"]] == ["alone too?", "q1?", "q2?", "q3?", "q4?", "q5?", "alone?"]
    for turn, n in (("single", 2), ("multi", 5), ("2", 1), ("4", 2)):
        part = desk.metrics.report(turn=turn)
        assert part["answers"] == n and part["turns"] == r["turns"]        # the table stays, to compare
    assert [(v["follow_up"], v["answers"]) for v in r["versions"]] == [(True, 4), (False, 3)]


def test_a_cache_from_before_conversations_still_opens(tmp_path):
    from seasonality.newsdesk import metrics as M
    store = Store(tmp_path / "news.db")
    M.Metrics(store)
    with store.connect() as con:
        con.executescript("DROP INDEX answers_by_chat; ALTER TABLE answers DROP COLUMN means; ALTER TABLE answers DROP COLUMN chat; ALTER TABLE answers DROP COLUMN turn;")
    assert M.Metrics(store).record("question", ["NVDA"], "q?", {}, 0, 1) and M.Metrics(store).report()["recent"][0]["place"] == "single"


def test_a_follow_up_is_answered_as_a_full_question(desk, replies, monkeypatch):
    asked = []
    monkeypatch.setattr(A, "sources", lambda store, symbols, question, *a: asked.append(question) or [SOURCE])
    ask(desk, replies, "what did Nvidia buy?", "a" * 16, 1)
    ask(desk, replies, "what about AMD?", "a" * 16, 2, "What did AMD buy?", answer={"answered": True, "points": [{"text": POINT, "sources": [1]}]})
    r = desk.metrics.report()
    assert asked[2:] == ["What did AMD buy?"] * 2 and [q["question"] for q in r["recent"]] == ["what did Nvidia buy?", "what about AMD?"]
    assert r["recent"][1]["means"] == "What did AMD buy?" and r["recent"][1]["points"] == [] and not r["recent"][1]["answered"]      # it only said the same again
    assert [h["question"] for h in desk.metrics.chat("a" * 16, 3)] == ["what did Nvidia buy?", "What did AMD buy?"]


HISTORY = [{"question": "how much debt does Nvidia have?", "symbols": ["NVDA"], "points": [{"text": "Nvidia has $32.4 billion of notes.", "sources": []}]}]


@pytest.mark.parametrize("q, said, want", [
    ("what about AMD?", None, "how much debt does AMD have?"),                  # the same question, another company: no model needed
    ("and what is it at AMD?", "How much debt does AMD have?", "How much debt does AMD have?"),
    ("how much could it cost?", "How much could it cost if Microsoft acquired Nvidia?", "how much debt does Nvidia have? how much could it cost?"),       # nobody said Microsoft
    ("when is it due?", "When is the $99 billion of debt due?", "how much debt does Nvidia have? when is it due?"),
    ("can they pay it?", "Can Nvidia pay the debt, given that it has $32.4 billion?", "Can Nvidia pay the debt?"),
    ("why?", llm.LLMError("cut off"), "how much debt does Nvidia have? why?"),
    ("what are the export risks?", None, "what are the export risks?"),         # complete already: the model isn't asked
])
def test_a_follow_up_in_full(replies, q, said, want):
    replies += [] if said is None else [said if isinstance(said, Exception) else {"question": said}]
    assert A.full_question(q, HISTORY, ["AMD"] if "AMD" in q else ["NVDA"], {"NVDA": "NVIDIA"}) == want and not replies


def test_only_what_was_shown_is_part_of_the_conversation(desk, replies):
    ask(desk, replies, "why did it fall?", "a" * 16, 1, answer={**ANSWER, "answered": False})
    assert desk.metrics.chat("a" * 16, 2) == [{"question": "why did it fall?", "symbols": ["NVDA"], "points": []}]


def test_what_was_said_before_is_not_said_again():
    again = lambda a, b: A._again(A._gist(a), A._gist(b))
    assert again("Nvidia has $32.4 billion in notes outstanding.", "Nvidia has $32.4 billion of senior notes outstanding as of October 25, 2026.")
    assert not again("Nvidia had $8.5 billion in notes outstanding a year earlier.", "Nvidia has $32.4 billion of senior notes outstanding.")


def test_a_follow_up_brings_the_sources_it_refers_to(monkeypatch):
    filing = {**SOURCE, "n": 4, "kind": "filing", "text": "Debt was $32.4 billion."}
    history = [{**HISTORY[0], "points": [{"text": "x", "sources": [SOURCE, filing]}]}]
    limits = []
    monkeypatch.setattr(A, "_filed", lambda symbols, question, *most: limits.append(most) or [{"kind": "filing", "text": "Notes are due in 2030."}])
    got = A.sources(None, ["NVDA"], "When is Nvidia's debt due?", "filings", history)
    assert [(s["n"], s["text"]) for s in got] == [(1, "Notes are due in 2030."), (2, "Debt was $32.4 billion.")]       # not the news story
    assert limits[0][1] < A.RT.BUDGET and len(A.sources(None, ["AMD"], "How much debt does AMD have?", "filings", history)) == 1      # Nvidia's figures aren't AMD's


def test_which_stock_a_follow_up_is_about(monkeypatch):
    known, named = {"NVDA": "NVIDIA", "AMD": "AMD", "TSLA": "Tesla"}, []
    monkeypatch.setattr(A, "name_in", lambda q: named.append(q) or "")
    for q, on, want in (("why did that happen?", ["NVDA"], ["NVDA"]), ("what about AMD?", ["NVDA"], ["AMD"]), ("is that more than AMD?", ["NVDA"], ["NVDA", "AMD"]),
                        ("and Nvidia alone?", ["NVDA", "AMD"], ["NVDA"]), ("and the debt?", ["NVDA"], ["NVDA"]), ("what happened next?", [], [])):
        assert A.follow_up(q, on, known) == want, q
    assert named == []                          # no wait for the model when nothing else could be named
    monkeypatch.setattr(A, "name_in", lambda q: "Rivian")
    monkeypatch.setattr(A.U, "search", lambda name: [type("C", (), {"ticker": "RIVN", "name": "Rivian Automotive"})])
    assert A.follow_up("what about rivian?", ["NVDA"], known) == ["RIVN"]


def test_reused_briefs_are_not_counted(desk, replies):
    replies += [ANSWER]
    desk.brief("NVDA", "NVIDIA")
    desk.brief("NVDA", "NVIDIA")
    assert desk.metrics.report()["answers"] == 1


def test_failures_are_recorded_but_not_timed(desk, replies):
    replies += [llm.LLMError("cut off")]
    with pytest.raises(llm.LLMError):
        desk.answer([], "q?")
    r = desk.metrics.report()
    assert (r["failed"], r["unanswered"], r["timed"], r["median_s"]) == (1, 0, 0, None)


def test_a_check_is_retried_then_given_up_and_waits_for_ollama(desk, replies):
    replies += [ANSWER, llm.LLMError("not running", down=True), *[llm.LLMError("cut off")] * 3]
    desk.answer(["NVDA"], "q?")
    for _ in range(4):
        assert desk.metrics.report()["waiting"] == 1
        with pytest.raises(llm.LLMError):
            desk.metrics.check_next()
    r = desk.metrics.report()
    assert (r["waiting"], r["unchecked"]) == (0, 1) and not desk.metrics.check_next()


def test_an_answer_survives_a_broken_recorder(desk, replies, monkeypatch):
    replies += [ANSWER]
    monkeypatch.setattr(desk.metrics, "record", lambda *a: 1 / 0)
    assert desk.answer(["NVDA"], "q?")["answered"]


# ---------------------------------------------------------------- API
def test_api(desk, replies, monkeypatch):
    from seasonality.web.app import app
    monkeypatch.setattr(runner, "get", lambda: desk)
    monkeypatch.setattr(runner, "enabled", lambda: True)
    c = app.test_client()
    replies += [ANSWER, FACTS, GOOD]
    assert c.post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": "q?", "waited": 2.5}).status_code == 200
    assert c.post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": "q?", "waited": -1}).status_code == 400
    desk.metrics.check_next()
    d = c.get("/api/metrics?days=7&kind=question").get_json()
    assert d["score"]["accuracy"] == 1 and d["parts"]["reading_s"] == 2.5
    fact = d["recent"][0]["points"][0]["facts"][0]["id"]
    assert c.post(f"/api/metrics/fact/{fact}", json={"yours": "wrong"}).status_code == 200
    assert c.get("/api/metrics?days=0").get_json()["score"]["accuracy"] == 0.5
    assert c.post(f"/api/metrics/fact/{fact}", json={"yours": "maybe"}).status_code == 400
    assert c.post("/api/metrics/fact/999", json={"yours": None}).status_code == 404
    chat = {"symbols": ["NVDA"], "question": "q?", "chat": "a" * 16, "turn": 1}
    replies += [ANSWER, ANSWER]
    assert c.post("/api/newsdesk/ask", json=chat).status_code == 200 and c.post("/api/newsdesk/ask", json={**chat, "turn": 2}).status_code == 200
    assert c.get("/api/metrics?turn=multi").get_json()["answers"] == 2 and c.get("/api/metrics?turn=x").status_code == 400
    for bad in ({"chat": "../x"}, {"chat": 5}, {"turn": 0}, {"turn": True}, {"turn": 2, "chat": None}):
        assert c.post("/api/newsdesk/ask", json={**chat, **bad}).status_code == 400
    replies += [{"question": "Why q?"}]
    found = c.get("/api/newsdesk/find?chat=" + "a" * 16 + "&turn=3&on=NVDA,AMD&q=why is that?").get_json()
    assert (found["question"], found["means"]) == ("why is that?", "Why q?") and [s["ticker"] for s in found["symbols"]] == ["NVDA", "AMD"]
    assert c.get("/api/metrics?days=x").status_code == 400 and c.get("/api/metrics?kind=x").status_code == 400
    assert c.get("/api/metrics", environ_base={"REMOTE_ADDR": "192.168.1.9"}).status_code == 403


def test_quotes_allow_small_slips():
    assert judge.quoted("will buy the chip designer, Example Labs for $1.5 billion", ARTICLE)
    assert not judge.quoted("will sell its whole chip business", ARTICLE) and not judge.quoted("", ARTICLE)


# ---------------------------------------------------------------- choosing the model
TAGS = {"models": [
    {"name": "small:2b", "size": 3_000, "details": {"parameter_size": "2B"}, "capabilities": ["completion"]},
    {"name": "nomic-embed-text:latest", "size": 9_000, "details": {"family": "nomic-bert"}, "capabilities": ["embedding"]},
    {"name": "old-bert:1", "size": 10, "details": {"family": "bert"}},
    {"name": "big:9b", "size": 7_000, "details": {}},
    {"name": "huge:cloud", "size": 0, "remote_host": "https://ollama.com", "capabilities": ["completion"]}]}


@pytest.fixture
def ollama(monkeypatch, tmp_path):
    from seasonality.config import settings as ST
    monkeypatch.setattr(ST, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(ST, "_from_file", set())
    monkeypatch.delenv("NEWS_MODEL", raising=False)

    class Reply:
        raise_for_status = staticmethod(lambda: None)
        json = staticmethod(lambda: TAGS)
    monkeypatch.setattr(llm.requests, "get", lambda url, timeout: Reply)
    monkeypatch.setattr(llm, "_unload", lambda name: None)
    return tmp_path / ".env"


def test_lists_every_model_and_says_which_cannot_be_used(ollama):
    assert [(m["name"], m["why_not"] is None) for m in llm.installed()] == [
        ("big:9b", True), ("small:2b", True), ("nomic-embed-text:latest", False), ("old-bert:1", False), ("huge:cloud", False)]


def test_choosing_a_model(ollama, desk, replies, monkeypatch):
    from seasonality.config import settings as ST
    from seasonality.web.app import app
    monkeypatch.setattr(runner, "get", lambda: desk)
    c, url = app.test_client(), "/api/newsdesk/models"
    ollama.write_text("OTHER=1\n")
    passed = {"answered": True, "points": [{"text": "Acme agreed to buy Example Labs.", "sources": [1]}]}
    replies += [llm.LLMError("cut off"), {**passed, "answered": False}, passed, passed]
    assert c.get(url).get_json()["current"] == llm.DEFAULT_MODEL
    for _ in range(2):      # no reply, then a useless one: failed its trial
        assert c.post(url, json={"model": "small:2b"}).status_code == 400 and llm.model() == llm.DEFAULT_MODEL
    assert c.post(url, json={"model": "small:2b"}).get_json()["current"] == "small:2b" == llm.model()
    assert ollama.read_text() == "OTHER=1\nNEWS_MODEL=small:2b\n"
    ollama.write_text("NEWS_MODEL=big:9b\n# saved by another process\n")
    assert llm.model() == "big:9b"
    for bad in ("absent:1b", "nomic-embed-text:latest", "huge:cloud"):
        assert c.post(url, json={"model": bad}).status_code == 400
    assert c.post(url, json={}).status_code == 400 and llm.model() == "big:9b"
    assert c.get(url, environ_base={"REMOTE_ADDR": "192.168.1.9"}).status_code == 403
    ST.load_dotenv()            # as at start-up: still the file's, so still changeable
    assert c.post(url, json={"model": "small:2b"}).status_code == 200 and llm.model() == "small:2b"
    monkeypatch.setattr(ST, "_from_file", set())
    monkeypatch.setenv("NEWS_MODEL", "from-shell")
    assert llm.model() == "from-shell" and c.post(url, json={"model": "small:2b"}).status_code == 409


def test_a_model_saved_within_one_tick_of_the_clock_is_seen(ollama):
    """Windows gives two quick writes the same time."""
    for name in ("small:2b", "other:2b"):
        ollama.write_text(f"NEWS_MODEL={name}\n")
        os.utime(ollama, (1_000_000_000, 1_000_000_000))
        assert llm.model() == name


def test_models_when_ollama_is_closed(ollama, monkeypatch):
    from seasonality.web.app import app

    def refuse(url, timeout):
        raise llm.requests.ConnectionError
    monkeypatch.setattr(llm.requests, "get", refuse)
    d = app.test_client().get("/api/newsdesk/models").get_json()
    assert d["models"] == [] and "isn't running" in d["note"]
