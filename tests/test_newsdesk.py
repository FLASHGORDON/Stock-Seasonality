"""The news desk: what the reader keeps, the number check, broker digests, storage, answers and the API (offline: the
model's answers are given)."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from seasonality.newsdesk import answer as A
from seasonality.newsdesk import digest as D
from seasonality.newsdesk import llm, runner
from seasonality.newsdesk import reader as R
from seasonality.newsdesk.check import borrowed, effect, misplaced, unsupported
from seasonality.newsdesk.store import Store

KNOWN = {"NVDA": "NVIDIA Corp", "AMD": "ADVANCED MICRO DEVICES INC", "AAPL": "Apple Inc.", "DAL": "DELTA AIR LINES, INC."}
TEXT = ("Nvidia said on Tuesday it will buy the chip designer Example Labs for $1.5 billion in cash, its second purchase this year. "
        "The deal should close in March, the company said, and adds 1,200 engineers to its data-center business.")
GOOD = {"kind": "deal", "event_date": "2026-12-22", "finding": "Nvidia agreed to buy Example Labs for $1.5 billion in cash.",
        "facts": ["The deal adds 1,200 engineers."], "tickers": ["NVDA"], "matters": "high",
        "why": "Expands its data-center business.", "same_as": 0}


def ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def item(id_="s1", symbols=("NVDA",), hours=1.0, **kw):
    return {"id": id_, "title": "This stock might soar next quarter", "summary": "", "publisher": "Example Wire", "url": f"https://x.example/{id_}",
            "published": ago(hours), "symbols": list(symbols), **kw}


def story(**kw):
    return {**item(), "published": "2026-12-23T12:00:00Z", "feeds": ["NVDA"], "type": "story", **kw}


@pytest.fixture
def model(monkeypatch):
    """Give the model's next answers; returns the prompts it was sent."""
    sent, answers = [], []

    def ask(system, user, schema, max_tokens=700, urgent=False, stats=None):
        sent.append(user)
        if stats is not None:
            stats.update(queue_s=0.5, load_s=0.0, writing_s=4.0, tokens=80)
        a = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(llm, "ask", ask)
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": TEXT})
    monkeypatch.setattr(R, "listed", lambda: KNOWN)
    monkeypatch.setattr(R, "reported_on", lambda t: None)

    def use(*a):
        answers[:] = a
        return sent
    return use


@pytest.fixture
def desk(tmp_path, monkeypatch, model):
    monkeypatch.setattr(runner.N, "ticker_news", lambda s: [])
    monkeypatch.setattr(runner.N, "_newsletters", lambda syms: [])
    monkeypatch.setattr(D.B, "feed_items", lambda s, days=14: [])
    monkeypatch.setattr(A, "_company", lambda s: [])
    return runner.Desk(Store(tmp_path / "news.db"))


# ---------------------------------------------------------------- checks
def test_numbers_must_be_in_the_source():
    assert not unsupported("bought for $1.5 billion, its 2nd deal", TEXT)          # "second" counts as 2
    assert not unsupported("Revenue was $35.1 billion, up 12%", "revenue of $35,082 million rose 12.04%")
    assert unsupported("bought for $1.6 billion", TEXT) == [1.6]
    assert unsupported("up 13%", "rose 12.04%") == [13]


SINCE = ("Big funds bought internet stocks such as Nebius and Alphabet. All five are lower since. From their Sept. 30 prices, Nebius has "
         "fallen 61%, Alibaba 24%, Alphabet 17% and MercadoLibre 14%. So were the funds early, or wrong?")
KNOWN_ITEM = "Alphabet shares fell 1.6% after a hacker stole code from Gemini AI models."


def test_a_price_move_must_belong_to_the_event():
    assert misplaced("Alphabet shares fell 17% after a hacker stole code from Gemini AI models.", SINCE)       # no hack in the article
    both = SINCE + " Last week a hacker stole code from two of its Gemini models."
    assert misplaced("Alphabet shares fell 17% after a hacker stole code from Gemini AI models.", both)        # the hack is there, but 17% is since September
    assert not misplaced("Alphabet is down 17% since September 30, as funds bought internet stocks.", both)
    hack = "Alphabet said a hacker had stolen code from two Gemini models. Its stock fell 1.6% on Tuesday."
    assert not misplaced(KNOWN_ITEM, hack)
    assert not misplaced("Revenue rose 12% as cloud demand grew.", "Revenue rose 12% from the year before, on demand for cloud services.")
    assert not misplaced("Nvidia agreed to buy Example Labs for $1.5 billion in cash.", TEXT)


def test_a_summary_copied_from_a_known_item_is_noticed():
    assert borrowed("Alphabet shares fell 17% after a hacker stole code from Gemini AI models.", SINCE, [KNOWN_ITEM])
    assert not borrowed("Funds bought Nebius, Alibaba and Alphabet.", SINCE, [KNOWN_ITEM])
    same = "An attacker copied code from two Gemini models, Alphabet said. The shares fell after the news of the hacker."
    assert not borrowed("Alphabet shares fell after a hacker stole code from Gemini AI models.", same, [KNOWN_ITEM])       # the same event in other words
    assert not borrowed(GOOD["finding"], TEXT, ["Nvidia agreed to buy Example Labs for $1.5 billion."])


@pytest.mark.parametrize("second, state", [("Nebius has fallen 61% since September 30, and Alphabet 17%.", "kept"),
                                           ("Alphabet shares fell 17% after a hacker stole code from Gemini AI models.", "skipped")])
def test_a_copied_summary_is_read_again_without_the_list(model, monkeypatch, second, state):
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": SINCE})
    copied = {**GOOD, "kind": "investor", "tickers": ["GOOGL"], "facts": [], "why": "", "finding": "Alphabet shares fell 17% after a hacker stole code from Gemini AI models."}
    sent = model(copied, {**copied, "finding": second})
    recent = [{"id": "r1", "published": "2026-12-23T09:00:00Z", "finding": KNOWN_ITEM, "tickers": ["GOOGL"]}]
    v = R.read(story(feeds=["GOOGL"]), recent, {"GOOGL": "Alphabet Inc."})
    assert v["state"] == state and len(sent) == 2
    assert "Already known items" in sent[0] and "Already known items" not in sent[1]
    assert v["finding"] == (second if state == "kept" else None) and v["same_as"] is None


def test_companies_must_be_named_in_the_article():
    assert R.about(["NVDA", "AAPL", "ZZZZ"], ["AAPL"], TEXT, KNOWN) == ["NVDA"]    # Apple's feed, but not about Apple
    assert R.about(["$nvda", "GC=F"], ["GC=F"], TEXT, KNOWN) == ["NVDA", "GC=F"]
    assert R.about(["AMD"], [], "Advanced Micro Devices rose", KNOWN) == ["AMD"]
    assert R.about(["AMD"], [], "Advanced materials rose", KNOWN) == []


@pytest.mark.parametrize("kind, finding, arrow", [
    ("analyst", "Tigress lowered its Nvidia price target to $360 from $425.", "bad"),
    ("analyst", "UBS upgraded Rivian to Buy.", "good"),
    ("analyst", "UBS raised its rating but cut its target.", "neutral"),
    ("analyst", "Baird kept its Buy rating.", "neutral"),
    ("product", "Tesla began rolling out its Semi truck.", "neutral"),
    ("deal", "Caterpillar expanded its collaboration with NVIDIA.", "neutral"),
    ("capital", "Apple raised its dividend.", "neutral"),
])
def test_arrows_only_for_broker_changes(kind, finding, arrow):
    assert effect(kind, finding) == arrow


# ---------------------------------------------------------------- reader
def test_keeps_a_real_event(model):
    model(GOOD)
    v = R.read(story(), [], KNOWN)
    assert v["state"] == "kept" and v["tickers"] == ["NVDA"] and v["facts"] == ["The deal adds 1,200 engineers."]


@pytest.mark.parametrize("change, reason", [
    ({"kind": "prediction"}, "might happen"),
    ({"event_date": "2026-11-19"}, "old news"),
    ({"kind": "earnings", "event_date": "unknown"}, "old news"),
    ({"matters": "low"}, "matters"),
    ({"tickers": ["AAPL"]}, "not about"),
    ({"finding": "Nvidia agreed to buy Example Labs for $9 billion."}, "figures"),
    ({"kind": "analyst", "finding": "24/7 Wall St. upgraded Nvidia to Buy."}, "website"),
])
def test_sets_aside(model, monkeypatch, change, reason):
    model({**GOOD, **change})
    if "24/7" in change.get("finding", ""):
        monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": TEXT + " 24/7 Wall St. rates it Buy."})
    v = R.read(story(), [], KNOWN)
    assert v["state"] == "skipped" and reason in v["reason"]


def test_quoted_earnings_are_old_unless_just_filed(model, monkeypatch):
    model({**GOOD, "kind": "earnings", "event_date": "2026-12-23"})     # the model gives the article's own date
    monkeypatch.setattr(R, "reported_on", lambda t: "2026-11-19")
    assert R.read(story(), [], KNOWN)["reason"] == "repeats old news"
    monkeypatch.setattr(R, "reported_on", lambda t: "2026-12-22")
    assert R.read(story(), [], KNOWN)["state"] == "kept"


def test_unreadable_page_without_a_summary_never_reaches_the_model(model, monkeypatch):
    sent = model(GOOD)
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "unavailable"})
    v = R.read(story(), [], KNOWN)
    assert v["state"] == "skipped" and "only a headline" in v["reason"] and not sent


def test_a_websites_own_target_is_not_broker_news(model, monkeypatch):
    model({**GOOD, "kind": "analyst", "finding": "Analysts raised the Nvidia price target to $128."})
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": TEXT + " Our 24/7 Wall St. price target for Nvidia is $128."})
    assert "website" in R.read(story(), [], KNOWN)["reason"]
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": TEXT + " Baird raised its price target to $128."})
    v = R.read(story(), [], KNOWN)
    assert v["state"] == "kept"


def test_newsletter_views_are_kept(model):
    model({**GOOD, "kind": "opinion", "matters": "low", "tickers": []})
    v = R.read(story(type="newsletter", feeds=["CRWD"]), [], KNOWN)
    assert v["state"] == "kept" and v["tickers"] == ["CRWD"]


# ---------------------------------------------------------------- broker digest
def action(kind, firm, target=None, prior=None, to="Buy", frm="Hold", hours=5):
    return {"kind": kind, "firm": firm, "to_grade": to, "from_grade": frm, "target": target, "prior_target": prior, "tone": "neutral",
            "title": firm, "target_change_pct": (target / prior - 1) * 100 if target and prior else None, "published": ago(hours)}


def test_digest_rolls_up_what_matters():
    d = D.summarize("NVDA", [action("downgrade", "Alpha", 150, 200, "Hold", "Buy"), action("target_down", "Beta", 180, 200), action("target_down", "Gamma", 190, 200)])
    assert d["tone"] == "bad" and d["count"] == 3
    assert d["text"] == ("Alpha downgraded it to Hold from Buy; price targets: 3 cut, now $150 to $190; biggest move Alpha, -25% to $150.")


def test_digest_ignores_routine_actions():
    assert D.summarize("NVDA", []) is None
    assert D.summarize("NVDA", [action("reiterate", "Alpha", 200, 200), action("initiation", "Beta", 210)]) is None
    assert D.summarize("NVDA", [action("target_up", "Alpha", 205, 200), action("target_down", "Beta", 195, 200)]) is None
    assert "cut its target" in D.summarize("NVDA", [action("target_down", "Alpha", 160, 200)])["text"]


# ---------------------------------------------------------------- store and loop
def test_reads_searched_stock_first_then_newest(desk):
    s = desk.store
    s.add([item("old-amd", ["AMD"], 9), item("new", ["NVDA"], 1), item("mid", ["NVDA"], 2)])
    s.watch(["NVDA"])
    s.watch(["AMD"], urgent=True)
    assert [s.claim()["id"] for _ in range(3)] == ["old-amd", "new", "mid"]
    assert s.claim() is None                                             # all being read


def test_story_left_half_read_is_read_after_a_restart(desk):
    desk.store.add([item()])
    assert desk.store.claim() and desk.store.claim() is None
    Store(desk.store.path).reclaim()
    assert desk.store.claim()["id"] == "s1"


def test_story_is_stored_under_its_stock_and_read_once(desk, model):
    sent = model(GOOD)
    desk.store.add([item(symbols=["AAPL", "NVDA"])])
    assert desk.store.add([item(symbols=["AMD"])]) == 0                  # the same story in another feed
    assert desk.read_next() and not desk.read_next() and len(sent) == 1
    assert [i["finding"] for i in desk.store.kept(["NVDA"], 7)] == [GOOD["finding"]]
    assert desk.store.kept(["AAPL"], 7) == [] and desk.store.kept([], 7) == []
    assert desk.store.counts(["AMD"]) == {"waiting": 0, "kept": 1, "skipped": 0}


def test_any_ticker_can_be_searched(desk, model, monkeypatch):
    """Not on any list, foreign, and last in the news weeks ago."""
    sent = model({**GOOD, "tickers": ["TCS"], "finding": "Tata Consultancy won a contract."})
    monkeypatch.setattr(R.AR, "full", lambda url, words: {"status": "ok", "text": "Tata Consultancy Services said on Tuesday it won a large contract from a bank."})
    monkeypatch.setattr(runner.N, "company_info", lambda s: {"name": "Tata Consultancy Services Limited"})
    monkeypatch.setattr(runner.N, "ticker_news", lambda s: [item(f"t{n}", ["TCS.NS"], hours=24 * (20 + n)) for n in range(8)])
    d = desk.ticker("TCS.NS")
    assert d["counts"]["waiting"] == runner.QUIET_STORIES and d["found"] == 8
    desk.store.drop_queued(time.time() - 7 * 86400)         # the background's clean-up leaves them alone
    while desk.read_next():
        pass
    d = desk.ticker("TCS.NS")
    assert len(sent) == 5 and len(d["items"]) == 5 and d["items"][0]["tickers"] == ["TCS.NS"]


def test_busy_stock_reads_only_the_last_week():
    assert len(runner.Desk.worth_reading([item(str(n), hours=30 * n) for n in range(10)])) == 6


def test_second_report_joins_the_first(desk, model):
    model(GOOD, {**GOOD, "same_as": 1})
    desk.store.add([item("a", hours=5)])
    desk.read_next()
    desk.store.add([item("b", hours=1)])
    desk.read_next()
    [i] = desk.store.kept(["NVDA"], 7)
    assert i["id"] == "a" and [x["url"] for x in i["also"]] == ["https://x.example/b"]


def test_ollama_down_keeps_the_story_and_bad_answers_give_up(desk, model):
    desk.store.add([item()])
    model(llm.LLMError("Ollama isn't running", down=True))
    for _ in range(5):
        with pytest.raises(llm.LLMError):
            desk.read_next()
    assert desk.store.counts()["waiting"] == 1
    model(llm.LLMError("cut off"))
    for _ in range(3):
        with pytest.raises(llm.LLMError):
            desk.read_next()
    assert desk.store.counts() == {"waiting": 0, "kept": 0, "skipped": 1}


def test_people_go_ahead_of_background_reading():
    g, order = llm._Gate(), []
    g.enter(False)

    def call(name, urgent):
        g.enter(urgent)
        order.append(name)
        g.leave()
    threads = []
    for args in (("background", False), ("person", True)):
        threads.append(threading.Thread(target=call, args=args))
        threads[-1].start()
        time.sleep(0.05)
    g.leave()
    for t in threads:
        t.join(2)
    assert order == ["person", "background"]


# ---------------------------------------------------------------- answers
SRCS = [{"n": 1, "kind": "story", "title": "T", "publisher": "Wire", "url": "https://x.example/1", "published": "2026-12-22", "text": "Bought Example Labs for $1.5 billion."},
        {"n": 2, "kind": "brokers", "title": "B", "publisher": "Yahoo", "url": None, "published": "2026-12-23", "text": "3 targets cut."}]


def test_answer_drops_sentences_without_support(model):
    model({"answered": True, "points": [{"text": "It bought Example Labs for $1.5 billion [1].", "sources": [1]},
                                        {"text": "It bought Example Labs for $1.5 billion.", "sources": [2]},   # figure not in that source
                                        {"text": "The shares will rise.", "sources": []}, {"text": "More.", "sources": [9]}]})
    a = A.write(SRCS, "NVDA", "what did it buy?")
    assert a["points"] == [{"text": "It bought Example Labs for $1.5 billion.", "sources": [1]}] and a["dropped"] == 3
    assert [s["url"] for s in a["sources"]] == ["https://x.example/1"] and a["answered"]


def test_no_sources_no_model_call(model):
    sent = model({"answered": True, "points": []})
    assert A.write([], "NVDA")["answered"] is False and not sent


def test_brief_is_reused_until_news_changes(desk, model):
    sent = model(GOOD)
    desk.store.add([item("a")])
    desk.read_next()
    model({"answered": True, "points": [{"text": "It bought Example Labs.", "sources": [1]}]})
    desk.brief("NVDA")
    desk.brief("NVDA")
    assert len(sent) == 2
    model(GOOD)
    desk.store.add([item("b")])
    desk.read_next()
    model({"answered": True, "points": [{"text": "It bought Example Labs.", "sources": [1]}]})
    desk.brief("NVDA")
    assert len(sent) == 4


def test_what_the_search_box_was_asked():
    assert A.is_question("why is nvidia falling") and A.is_question("NVDA news?") and not A.is_question("GBP to INR")
    assert not A.is_question("Berkshire Hathaway")
    assert A.find_symbols("why is Nvidia falling?", KNOWN) == ["NVDA"]
    assert A.find_symbols("Is AMD ahead of $dal on AI?", {**KNOWN, "AI": "C3"}) == ["DAL", "AMD"]
    assert A.find_symbols("what happened to gold today", KNOWN) == ["GC=F"]
    assert A.find_symbols("what happened today", KNOWN) == []


# ---------------------------------------------------------------- API
def test_api(desk, model, monkeypatch):
    from seasonality.web.app import app
    monkeypatch.setattr(runner, "_desk", desk)
    model(GOOD)
    desk.store.add([item()])
    desk.read_next()
    c = app.test_client()
    d = c.get("/api/newsdesk?symbols=NVDA").get_json()
    assert d["status"]["ok"] and d["items"][0]["tickers"] == ["NVDA"] and d["counts"]["waiting"] == 0
    assert c.get("/api/newsdesk/stock/NVDA").get_json()["items"][0]["url"] == "https://x.example/s1"
    assert c.get("/api/newsdesk?symbols=not a ticker").status_code == 400
    assert c.get("/api/newsdesk/find?q=why is Nvidia falling?").get_json()["symbols"][0]["ticker"] == "NVDA"
    model({"answered": True, "points": [{"text": "It bought Example Labs.", "sources": [1]}]})
    assert c.post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": "what did it buy?"}).get_json()["points"]
    assert c.post("/api/newsdesk/ask", json={"symbols": []}).status_code == 400
    assert c.post("/api/newsdesk/ask", data="x").status_code == 415
    model(llm.LLMError("Ollama isn't running", down=True))
    r = c.post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": "why?"})
    assert r.status_code == 422 and "Ollama" in r.get_json()["error"]


def test_status_says_when_there_is_no_model(desk, monkeypatch):
    from seasonality.web.app import app
    monkeypatch.setattr(runner, "_desk", desk)
    c = app.test_client()
    assert c.get("/api/newsdesk/status").get_json()["ok"]
    monkeypatch.setattr(llm, "status", lambda: {"ok": False, "model": "test", "note": "Ollama isn't running."})
    d = c.get("/api/newsdesk/status").get_json()
    assert not d["ok"] and "Ollama" in d["note"]
    monkeypatch.setenv("NEWSDESK", "off")
    assert "turned off" in c.get("/api/newsdesk/status").get_json()["note"]


# ---------------------------------------------------------------- what happened: the timeline
def test_timeline_links_companies_by_story_newest_first(desk, monkeypatch):
    from seasonality.web import app as W
    monkeypatch.setattr(runner, "_desk", desk)
    monkeypatch.setattr(W.P, "my_tickers", lambda: ["NVDA", "AMD"])
    desk.store.add([item("old", hours=9 * 24), item("ancient", hours=15 * 24), item("new", ("NVDA", "AMD"), hours=1)])
    with desk.store.connect() as con:       # what the reader decided, without depending on its rules
        con.execute("UPDATE stories SET state = 'kept', kind = 'deal', finding = title, facts = '[]'")
        con.execute("INSERT INTO story_tickers SELECT ticker, 'about', story_id FROM story_tickers WHERE role = 'feed'")
    c = W.app.test_client()
    d = c.get("/api/newsdesk/timeline").get_json()
    assert [(i["id"], i["tickers"]) for i in d["items"]] == [("new", ["NVDA", "AMD"]), ("old", ["NVDA"])]
    assert [x["ticker"] for x in d["companies"]] == ["NVDA", "AMD"] and d["days"] == 14
    assert [i["id"] for i in c.get("/api/newsdesk/timeline?days=7").get_json()["items"]] == ["new"]
    assert [x["ticker"] for x in c.get("/api/newsdesk/timeline?symbols=AAPL,NVDA").get_json()["companies"]] == ["NVDA", "AMD", "AAPL"]
    assert c.get("/api/newsdesk/timeline?days=x").status_code == 400


def test_timeline_markets_show_what_was_listed_under_them(desk, monkeypatch):
    from seasonality.web import app as W
    monkeypatch.setattr(runner, "_desk", desk)
    monkeypatch.setattr(W.P, "my_tickers", lambda: ["NVDA", "GC=F"])
    desk.store.add([item("m", ("^GSPC", "NVDA")), item("c", ("NVDA",), hours=2)])
    with desk.store.connect() as con:
        con.execute("UPDATE stories SET state = 'kept', finding = title, facts = '[]'")
        con.execute("INSERT INTO story_tickers VALUES ('NVDA', 'about', 'c')")
    c = W.app.test_client()
    d = c.get("/api/newsdesk/timeline?only=1&symbols=^GSPC").get_json()
    assert [(i["id"], i["tickers"]) for i in d["items"]] == [("m", ["^GSPC"])]
    assert [(x["ticker"], x["name"], x["market"]) for x in d["companies"]] == [("^GSPC", "S&P 500", True)]
    assert [i["id"] for i in c.get("/api/newsdesk/timeline?only=1&symbols=NVDA").get_json()["items"]] == ["c"]      # only what's about it
    assert [x["ticker"] for x in c.get("/api/newsdesk/timeline").get_json()["companies"]] == ["NVDA", "GC=F"]
    assert c.get("/api/newsdesk/timeline?only=1").status_code == 400


def test_timeline_set_aside_and_cut(desk, monkeypatch):
    monkeypatch.setattr(runner, "TIMELINE_STORIES", 2)
    desk.store.add([item(f"s{h}", hours=h) for h in (1, 2, 3)])
    with desk.store.connect() as con:
        con.execute("UPDATE stories SET state = 'kept', finding = title, facts = '[]' WHERE id != 's1'")
        con.execute("UPDATE stories SET state = 'skipped', reason = 'opinion' WHERE id = 's1'")
        con.execute("INSERT INTO story_tickers SELECT ticker, 'about', story_id FROM story_tickers WHERE role = 'feed'")
    d = desk.timeline(["NVDA"])
    assert [i["id"] for i in d["items"]] == ["s2", "s3"] and not d["cut"]
    d = desk.timeline(["NVDA"], aside=True)
    assert [i["id"] for i in d["items"]] == ["s1", "s2"] and d["cut"] == ["NVDA"]
    assert d["items"][0]["aside"] and d["items"][0]["facts"] == ["Set aside: opinion"]


def test_timeline_without_the_model_shows_headlines(desk, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda: {"ok": False, "model": "test", "note": "Ollama isn't running."})
    monkeypatch.setattr(runner.N, "ticker_news", lambda s: [item("both", ("NVDA", "AMD")), item("old", (s,), hours=20 * 24)])
    d = desk.timeline(["NVDA", "AMD"])
    assert [(i["id"], i["tickers"]) for i in d["items"]] == [("both", ["NVDA", "AMD"])] and not d["status"]["ok"]


# ---------------------------------------------------------------- the week's news (main.py news)
def test_week_is_spread_over_its_days_and_named_headlines_go_first():
    rows = [item(f"today{n}", hours=n + 1) for n in range(5)] + [item("named", hours=9, title="Nvidia buys a lab"), item("old", hours=100)]
    assert [i["id"] for i in runner.spread(rows, 3, "NVIDIA Corp", "NVDA")] == ["named", "old", "today0"]


def test_fetch_week_queues_each_story_once_and_says_how_far_back_it_got(desk, monkeypatch):
    feeds = {"NVDA": [item(f"n{h}", hours=h) for h in range(1, 61)], "^GSPC": [item("n1", ("^GSPC",)), item("last-month", ("^GSPC",), hours=700)], "AMD": []}
    asked = []
    monkeypatch.setattr(runner.N, "ticker_news", lambda s, count: asked.append(count) or feeds[s])
    got = desk.fetch_week(list(feeds), per_stock=4)
    assert set(asked) == {runner.WEEK_DEEP} and got["new"] == 4
    rows = {s["symbol"]: s for s in got["stocks"]}
    assert (rows["NVDA"]["found"], rows["NVDA"]["picked"]) == (60, 4) and rows["NVDA"]["reach"] == pytest.approx(2.5, abs=0.01)
    assert rows["^GSPC"]["found"] == 1 and rows["^GSPC"]["reach"] is None and rows["AMD"]["found"] == 0
    assert desk.fetch_week(list(feeds), per_stock=4)["new"] == 0          # run again: nothing twice


def test_news_command(desk, model, monkeypatch, capsys):
    from seasonality import cli
    from seasonality.strategies import picks as P
    model(GOOD)
    monkeypatch.setattr(P, "my_tickers", lambda: ["NVDA", "GC=F"])
    monkeypatch.setattr(runner, "Desk", lambda: desk)
    monkeypatch.setattr(runner.N, "ticker_news", lambda s, count: [item()] if s == "NVDA" else [])
    monkeypatch.setattr(runner.N, "company_info", lambda s: {})
    assert runner.on_panel()[0] == "^GSPC" and runner.on_panel().count("GC=F") == 1 and runner.on_panel()[-1] == "NVDA"
    monkeypatch.setattr(llm, "status", lambda: {"ok": False, "model": "test", "note": "Ollama isn't running."})
    assert cli.main(["news"]) == 1 and "saved" in capsys.readouterr().out and desk.store.counts(["NVDA"])["waiting"] == 1
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    assert cli.main(["news"]) == 0 and "1 worth knowing" in capsys.readouterr().out
    assert [i["finding"] for i in desk.store.kept(["NVDA"], 7)] == [GOOD["finding"]]


def test_stopping_the_command_puts_the_story_back(desk, monkeypatch):
    desk.store.add([item()])
    monkeypatch.setattr(runner.R, "read", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        desk.read_next()
    assert desk.store.claim()["id"] == "s1"


def test_timeline_adds_the_broker_ratings(desk, monkeypatch):
    from seasonality.web import app as W
    monkeypatch.setattr(runner, "_desk", desk)
    desk.store.add([item("s", hours=2)])
    with desk.store.connect() as con:
        con.execute("UPDATE stories SET state = 'kept', finding = title, facts = '[]'")
        con.execute("INSERT INTO story_tickers VALUES ('NVDA', 'about', 's')")
    rows = [{**action("reiterate" if n == 0 else "downgrade" if n == 1 else "target_up", f"Firm {n}", hours=24 * (45 + n)), "id": f"b{n}", "type": "broker",
             "tone": "bad" if n == 1 else "good", "url": None, "publisher": f"Firm {n}"} for n in range(20)]
    asked = []
    monkeypatch.setattr(D.B, "feed_items", lambda s, days=14: asked.append((s, days)) or rows)
    get = lambda q: W.app.test_client().get(f"/api/newsdesk/timeline?only=1&{q}").get_json()["items"]
    items = get("ratings=1&symbols=NVDA,^GSPC")
    assert asked == [("NVDA", 90)] and [i["id"] for i in items] == ["s"] + [f"b{n}" for n in range(20)]      # one stock: all of them
    assert (items[2]["effect"], items[2]["matters"], items[3]["effect"], items[2]["firm"]) == ("bad", "high", "good", "Firm 1")
    assert {"to_grade", "target", "prior_target"} <= items[2].keys()
    monkeypatch.setattr(W.P, "my_tickers", lambda: ["NVDA"])
    several = W.app.test_client().get("/api/newsdesk/timeline?ratings=1").get_json()["items"]
    assert [i["id"] for i in several] == ["s"] + [f"b{n}" for n in range(1, 7)]      # the newest few, and not the repeated rating
    assert [i["id"] for i in get("symbols=NVDA")] == ["s"]


# ---------------------------------------------------------------- an answer, a sentence at a time
def test_streamed_points_are_checked_before_they_are_shown():
    raw = json.dumps({"answered": True, "points": [{"text": "Debt was $32.4 billion, \"net\" [1].", "sources": [1]}, {"text": "It has $99 billion.", "sources": [1]},
                                                   {"text": "It issued notes.", "sources": [1]}]})
    assert A._so_far(raw[:12]) == (False, []) and A._so_far(raw[:raw.index("It has")]) == (True, json.loads(raw)["points"][:1])
    assert A._so_far(raw) == (True, json.loads(raw)["points"]) and A._so_far('{"answered": false, "points": []}') == (False, [])


@pytest.mark.parametrize("answered", [True, False])
def test_write_hands_over_each_point_once(monkeypatch, answered):
    out = {"answered": answered, "points": [{"text": "Debt was $32.4 billion.", "sources": [1]}, {"text": "It has $99 billion.", "sources": [1]}, {"text": "It issued notes.", "sources": [1]}]}
    raw, when_told = json.dumps(out), []

    def ask(*a, on_text=None, **k):
        for n in range(1, len(raw) + 1):
            on_text(raw[:n])
            when_told.append(len([p for p in told if p]))
        return out
    monkeypatch.setattr(llm, "ask", ask)
    told, srcs = [], [{"n": 1, "kind": "filing", "title": "10-Q", "publisher": "SEC filing", "url": None, "published": "2026-11-20", "text": "Debt was $32.4 billion. It issued notes."}]
    got = A.write(srcs, "NVDA", "How much debt?", on_point=lambda p, s: told.append(p and (p["text"], s[0]["title"])))
    shown = [p for p in told if p]
    assert shown == ([("Debt was $32.4 billion.", "10-Q"), ("It issued notes.", "10-Q")] if answered else [])      # $99 billion isn't in the source
    assert [p["text"] for p in got["points"]] == ["Debt was $32.4 billion.", "It issued notes."] and got["dropped"] == 1 and got["answered"] is answered
    assert not answered or 1 in when_told       # the first came before the last was written


def test_ask_streams_and_stops_the_model(monkeypatch):
    lines = [{"message": {"content": c}} for c in ('{"a":', " 1}")] + [{"message": {"content": ""}, "done": True, "eval_count": 7, "load_duration": 0}]

    class Reply:
        status_code, closed = 200, False
        __enter__ = lambda self: self
        def __exit__(self, *a): Reply.closed = True
        iter_lines = lambda self: iter([json.dumps(x).encode() for x in lines])
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: Reply())
    seen, stats = [], {}
    assert llm.ask("s", "u", {}, stats=stats, on_text=seen.append) == {"a": 1} and seen == ["", '{"a":', '{"a": 1}', '{"a": 1}'] and stats["tokens"] == 7

    def leave(text):
        if text or queued:
            raise KeyError("gone")
    for queued in (False, True):        # gone while it writes: the reply is closed. Gone before its turn: the model isn't asked
        Reply.closed = False
        with pytest.raises(KeyError):
            llm.ask("s", "u", {}, on_text=leave)
        assert Reply.closed is not queued and not llm._gate.busy
    lines.pop()
    with pytest.raises(llm.LLMError, match="cut off"):
        llm.ask("s", "u", {}, on_text=seen.append)


def test_ask_endpoint_streams_lines(desk, monkeypatch):
    from seasonality.web import app as W
    monkeypatch.setattr(runner, "_desk", desk)
    point, src = {"text": "It issued notes.", "sources": [1]}, [{"n": 1, "title": "10-Q"}]

    def answer(symbols, question, waited, scope, on_point, chat, turn, means, tv):
        on_point(point, src)
        if question == "fail":
            raise llm.LLMError("Ollama isn't running")
        return {"answered": True, "points": [point], "sources": src, "dropped": 0}
    monkeypatch.setattr(desk, "answer", answer)
    ask = lambda q: [json.loads(x) for x in W.app.test_client().post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": q, "stream": True}).get_data(as_text=True).splitlines() if x]
    assert ask("debt?") == [{"point": point, "sources": src}, {"done": {"answered": True, "points": [point], "sources": src, "dropped": 0}}]
    assert ask("fail")[-1] == {"error": "Ollama isn't running"}
