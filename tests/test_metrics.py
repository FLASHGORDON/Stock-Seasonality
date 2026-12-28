"""Settings → Metrics: timing and fact checks of the news answers (offline: the model's replies are given)."""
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
    monkeypatch.setattr(A, "sources", lambda store, symbols: [SOURCE])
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
    a, b = desk.metrics.report()["recent"][0]["points"][0]["facts"]
    desk.metrics.overrule(b["id"], "true")
    desk.metrics.overrule(a["id"], "true")
    r = desk.metrics.report()
    assert (r["score"]["accuracy"], r["reviewed"], r["ruled"], r["agreed"]) == (1.0, 2, 2, 1)
    desk.metrics.overrule(b["id"], None)
    assert desk.metrics.report()["score"]["accuracy"] == 0.5 and not desk.metrics.overrule(999, "true")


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


def test_models_when_ollama_is_closed(ollama, monkeypatch):
    from seasonality.web.app import app

    def refuse(url, timeout):
        raise llm.requests.ConnectionError
    monkeypatch.setattr(llm.requests, "get", refuse)
    d = app.test_client().get("/api/newsdesk/models").get_json()
    assert d["models"] == [] and "isn't running" in d["note"]
