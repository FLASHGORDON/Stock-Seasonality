"""A year of SEC filings: reading documents, storing and finding passages, counting insider trades, and the two panes' answers
(offline: SEC's replies and the model's are given)."""
import json
from datetime import date, timedelta

import pytest

from seasonality.filings import parse as P
from seasonality.filings import retrieve as RT
from seasonality.filings import runner as FR
from seasonality.filings.store import KEEP_DAYS, Store
from seasonality.newsdesk import answer as A
from seasonality.newsdesk import llm
from seasonality.sec import edgar as SD
from seasonality.sec import edgar13f as E

CIK = "0001045810"


def day(ago: int) -> str:
    return (date.today() - timedelta(days=ago)).isoformat()


TENQ = """<html><head><title>x</title></head><body><div style="display:none"><ix:header>hidden facts 999</ix:header></div>
<p>FORM 10-Q</p><p>Exact name of registrant</p>
<table><tr><td>Item 1.</td><td>Financial Statements</td><td>3</td></tr><tr><td>Item 2.</td><td>Discussion</td><td>20</td></tr>
<tr><td>Item 3.</td><td>Risk</td><td>30</td></tr><tr><td>Item 4.</td><td>Controls</td><td>31</td></tr></table>
<p><b>Item 2.</b> Management’s Discussion and Analysis</p>
<p>Results of operations (in millions)</p>
<table><tr><td></td><td colspan=2>Oct 25, 2026</td><td>Oct 26, 2025</td></tr>
<tr><td>Data Center revenue</td><td>$</td><td>107,610</td><td>$ 51,215</td></tr><tr><td>Net loss</td><td>(</td><td>12</td><td>)</td><td>(3)</td></tr>
<tr><td>Margin</td><td>74.8</td><td>%</td><td>73.4 %</td></tr></table>
<p>Revenue grew on <span>demand</span> for <i>Rubin</i> systems.</p><p>41</p>
<p>Item 1A. Risk Factors</p><p>Export controls on China may reduce our revenue.</p></body></html>""".encode()

FORM4 = """<?xml version="1.0"?><ownershipDocument><issuer><issuerCik>0001045810</issuerCik><issuerName>NVIDIA CORP</issuerName></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isOfficer>1</isOfficer>
<officerTitle>CFO</officerTitle></reportingOwnerRelationship></reportingOwner><aff10b5One>1</aff10b5One><nonDerivativeTable>%s</nonDerivativeTable></ownershipDocument>"""
LINE = """<nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>%s</value></transactionDate>
<transactionCoding><transactionCode>%s</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>%s</value></transactionShares>
<transactionPricePerShare><value>%s</value></transactionPricePerShare><transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts></nonDerivativeTransaction>"""


def form4(*lines) -> bytes:
    return (FORM4 % "".join(LINE % x for x in lines)).encode()


# ---------------------------------------------------------------- reading a document
def test_tables_keep_headings_units_and_joined_numbers():
    got = dict(P.passages(TENQ, cover=True))
    text = got["Item 2. Management’s Discussion and Analysis"]
    assert "Oct 25, 2026 | Oct 26, 2025" in text and "Data Center revenue | $107,610 | $51,215" in text
    assert "Net loss | (12) | (3)" in text and "Margin | 74.8% | 73.4%" in text and "in millions" in text
    assert "Revenue grew on demand for Rubin systems." in text and "41" not in text.splitlines()
    assert got["Item 1A. Risk Factors"].startswith("Export controls")
    everything = " ".join(got.values())
    assert "hidden" not in everything and "registrant" not in everything and "Controls | 31" not in everything      # cover and contents


def test_a_long_table_repeats_its_headings_and_units():
    rows = "".join(f"<tr><td>Product line number {n}</td><td>{n * 1000 + 5}</td><td>{n}</td></tr>" for n in range(1, 120))
    got = P.passages(f"<p>Sales (in thousands)</p><table><tr><td></td><td>2026</td><td>2025</td></tr>{rows}</table>".encode())
    assert len(got) > 2 and all("2026 | 2025" in t and "in thousands" in t and len(t) <= P.PASSAGE + 60 for _, t in got)
    assert all(sum(f"Product line number {n} |" in t for _, t in got) == 1 for n in range(1, 120))      # nothing lost or repeated


def test_an_events_cover_and_signature_are_left_out():
    doc = b"<p>8-K</p><p>Delaware</p><p>Item 5.02 Departure of Directors</p><p>Jane Doe resigned as chief financial officer on Monday.</p><p>SIGNATURE</p><p>By: someone who signed it</p>"
    assert P.passages(doc, cover=True, event=True) == [("Item 5.02 Departure of Directors", "Jane Doe resigned as chief financial officer on Monday.")]


def test_a_paragraph_without_sentence_ends_is_still_cut():
    got = P.passages(f"<p>{'word ' * 2000}</p>".encode())
    assert len(got) > 5 and max(len(t) for _, t in got) <= P.PASSAGE and sum(t.count("word") for _, t in got) == 2000


def test_form_4_becomes_a_sentence_and_trades():
    got = P.ownership(form4(("2026-12-14", "S", "100", "10"), ("2026-12-14", "S", "300", "20"), ("2026-12-10", "F", "50", "0")))
    assert got["issuer"] == CIK and "Doe Jane (CFO)" in got["text"] and "sold 400 Common Stock at $17.50 each on average, $7,000 in all" in got["text"]
    assert "10b5-1" in got["text"] and [t["code"] for t in got["trades"]] == ["S", "S", "F"]


# ---------------------------------------------------------------- the library, with SEC's replies given
ROWS = [("0001-26-000001", "10-Q", 20, "", "nvda.htm"), ("0001-26-000002", "8-K", 10, "2.02,9.01", "ev.htm"), ("0001-26-000003", "4", 5, "", "xslF345X06/f4.xml"),
        ("0001-26-000004", "ARS", 200, "", "ars.pdf"), ("0001-25-000009", "10-K", 390, "", "old.htm")]
INDEX = b"""<table class="tableFile"><tr><th>Seq</th></tr><tr><td>1</td><td>8-K</td><td><a href="/x/ev.htm">ev.htm</a></td><td>8-K</td></tr>
<tr><td>2</td><td>PRESS RELEASE</td><td><a href="/x/pr.htm">pr.htm</a></td><td>EX-99.1</td></tr></table>"""


def submissions(rows=ROWS) -> bytes:
    cols = {"accessionNumber": [r[0] for r in rows], "form": [r[1] for r in rows], "filingDate": [day(r[2]) for r in rows], "reportDate": [day(r[2] + 25) for r in rows],
            "items": [r[3] for r in rows], "primaryDocument": [r[4] for r in rows], "primaryDocDescription": ["" for _ in rows]}
    return json.dumps({"filings": {"recent": cols}}).encode()


@pytest.fixture
def sec(monkeypatch):
    """SEC's replies by the end of the address; returns what was asked."""
    pages = {f"CIK{CIK}.json": submissions(), "nvda.htm": TENQ, "ev.htm": b"<p>Item 2.02 Results</p><p>NVIDIA announced its results; see the exhibit attached.</p>", "-index.htm": INDEX,
             "pr.htm": b"<p>EX-99.1 pr.htm</p><p>The board approved another $80 billion of share repurchases, and raised the dividend.</p>",
             "/f4.xml": form4((day(8), "S", "1000", "150"), (day(200), "S", "2000", "100"))}
    asked = []

    class Fake:
        ua = "Test Person test@example.org"

        def fresh(self, url):
            asked.append(url)
            page = next((p for end, p in pages.items() if url.endswith(end)), None)
            if page is None:
                raise E.EdgarError(f"HTTP 404 for {url}")
            if isinstance(page, Exception):
                raise page
            return page
    monkeypatch.setenv("SEC_USER_AGENT", Fake.ua)
    monkeypatch.setattr(SD, "fetcher", Fake)
    monkeypatch.setattr(SD, "_ciks", lambda f: {"NVDA": (CIK, "NVIDIA CORP"), "AMD": ("0000002488", "ADVANCED MICRO DEVICES INC")})
    monkeypatch.setattr(RT, "figures", lambda s: None)
    monkeypatch.setattr("seasonality.strategies.picks.my_tickers", lambda: ["NVDA", "GC=F"])
    asked_pages = lambda: [u.rsplit("/", 1)[1] for u in asked]
    return type("Sec", (), {"pages": pages, "asked": staticmethod(asked_pages)})


@pytest.fixture
def lib(sec, tmp_path, monkeypatch):
    out = FR.Library(Store(tmp_path / "lib.db"))
    monkeypatch.setattr(FR, "_library", out)
    return out


def read_all(lib):
    out = []
    while f := lib.read_next():
        out.append(f["form"])
        assert len(out) < 50
    return out


def test_a_year_is_listed_then_read_reports_first(lib, sec):
    assert lib.update() == 4            # last year's 10-K is over a year old; gold files nothing
    assert read_all(lib) == ["8-K", "10-Q", "4", "ARS"]
    assert lib.store.counts() == {"stored": 3, "waiting": 0, "later": 0, "unread": 1}
    assert "ars.pdf" not in sec.asked() and sec.asked().count("f4.xml") == 1
    n = len(sec.asked())
    assert lib.update() == 0 and len(sec.asked()) == n      # checked a moment ago
    assert [(f["form"], f["title"]) for f in lib.store.recent([CIK], 9, main=True)] == [("8-K", "Results"), ("10-Q", "Quarterly report")]


def test_what_is_too_old_is_dropped(lib):
    lib.update()
    read_all(lib)
    with lib.store.connect() as con:
        con.execute("UPDATE filings SET filed = ? WHERE form = '10-Q'", (day(KEEP_DAYS + 1),))
        con.execute("UPDATE companies SET synced = 0")
    lib.store.add("NVDA", CIK, [])
    with lib.store.connect() as con:
        assert con.execute("SELECT count(*) FROM filings").fetchone()[0] == 3
        assert not con.execute("SELECT 1 FROM passages_fts WHERE passages_fts MATCH 'rubin'").fetchall()


def test_a_banks_structured_notes_are_listed_but_not_read():
    rows = [(f"0001-26-{n:06}", "424B2", 3, "", "n.htm") for n in range(FR.MAX_NOTES + 1)] + [("0001-26-900000", "8-K", 3, "", "e.htm")]
    got = FR.listed(json.loads(submissions(rows)), CIK)
    assert [r["form"] for r in got if r["state"] == "queued"] == ["8-K"]


def test_a_missing_document_is_given_up_and_the_rest_are_read(lib, sec):
    del sec.pages["nvda.htm"]
    lib.update()
    read_all(lib)
    assert lib.store.counts()["unread"] == 2 and sec.asked().count("nvda.htm") == 3


@pytest.mark.parametrize("fault, wait", [(E.EdgarError("SEC said 403 Forbidden for x. Usually"), FR.BLOCKED), (E.EdgarError("HTTP 429 for x"), FR.BLOCKED),
                                         (E.EdgarError("HTTP 503 for x"), FR.RETRY), (TimeoutError(), FR.RETRY)])
def test_when_sec_is_away_the_filing_goes_back(lib, sec, fault, wait):
    lib.update()
    sec.pages["ev.htm"] = fault
    with pytest.raises(FR.Offline) as e:
        lib.read_next()
    assert e.value.wait == wait and lib.store.counts()["waiting"] == 2 and lib.store.claim()["form"] == "8-K"


# ---------------------------------------------------------------- finding what bears on a question
@pytest.fixture
def full(lib):
    lib.update()
    read_all(lib)
    return lib


def test_a_question_finds_its_passage(full):
    top = lambda q: full.sources(["NVDA"], q)[0]
    assert "Data Center revenue" in top("How much data center revenue did Nvidia have?")["text"]
    assert "Export controls on China" in top("what about china?")["text"]
    back = top("How much stock are they buying back?")
    assert "$80 billion" in back["text"] and back["publisher"] == "NVDA 8-K" and back["published"] == day(10) and "press release" in back["title"].lower()
    assert full.sources(["AMD"], "what about china?") == [] and full.sources([], "what about china?")      # no symbols: every company
    assert full.sources(["NVDA"], 'is "it (the) AND* the') == []        # nothing to search for, and no syntax error


def test_insider_sales_are_counted(full):
    text = full.sources(["NVDA"], "Are insiders selling?")[0]["text"]
    assert "In the last 90 days" in text and "1 sold 1,000 shares for $150,000, 100% of it under pre-arranged" in text
    assert "sold 3,000 shares for $350,000" in text and "None bought" in text
    assert not RT.about_insiders("How are iPhone sales doing?") and RT.about_insiders("did the CEO sell shares?")


def test_repeated_passages_and_long_ones_leave_room(lib):
    lib.store.follow("NVDA", CIK, "NVIDIA CORP")
    risk = "Tariffs could raise our costs and reduce demand for products across several regions including suppliers located abroad. "
    lib.store.add("NVDA", CIK, [{"accession": str(n), "form": "10-Q", "filed": day(n * 90 + 1), "period": None, "title": "Quarterly report", "url": f"https://x/{n}", "main": 1,
                                 "state": "queued", "note": None} for n in range(4)])
    for n in range(4):
        lib.store.save(str(n), [("Item 1A", risk * 3)] + [("Item 2", f"Tariff refund number {n}{k} " + " ".join(f"w{chr(97 + n)}{chr(97 + k)}{chr(97 + j)}xx" for j in range(20))) for k in range(5)])
    got = RT.find(lib.store, "tariffs?", [CIK])
    assert sum(risk in r["text"] for r in got) == 1 and len(got) <= RT.MOST
    assert max(sum(r["accession"] == a for r in got) for a in "0123") <= RT.PER_FILING
    assert len(RT.find(lib.store, "tariffs?", [CIK], budget=500)) < len(got)


# ---------------------------------------------------------------- answers
@pytest.fixture
def desk(full, tmp_path, monkeypatch):
    from seasonality.newsdesk import runner as ND
    from seasonality.newsdesk.store import Store as News
    sent = []

    def ask(system, user, schema, max_tokens=700, urgent=False, stats=None, name=None):
        sent.append(user)
        return {"answered": True, "points": [{"text": "Something was filed.", "sources": [1]}]} if "Write the brief" in user else {"answered": True, "points": [{"text": "It approved $80 billion of repurchases.", "sources": [1]}, {"text": "It has $999 billion of debt.", "sources": [1]}]}
    monkeypatch.setattr(llm, "ask", ask)
    monkeypatch.setattr(llm, "status", lambda: {"ok": True, "model": "test", "note": None})
    monkeypatch.setattr(A, "_company", lambda s: [{"kind": "filing", "title": "8-K: results", "publisher": "SEC filing", "url": None, "published": day(1), "text": "an 8-K line"},
                                                  {"kind": "brokers", "title": "b", "publisher": "Yahoo", "url": None, "published": day(1), "text": "a broker line"}])
    d = ND.Desk(News(tmp_path / "news.db"))
    monkeypatch.setattr(ND, "_desk", d)
    d.sent = sent
    return d


def test_each_pane_answers_from_its_own_sources(desk):
    a = desk.answer(["NVDA"], "how much is the buyback?", scope="filings")
    assert [p["text"] for p in a["points"]] == ["It approved $80 billion of repurchases."] and a["dropped"] == 1      # the invented debt is gone
    assert a["sources"][0]["publisher"] == "NVDA 8-K" and "broker line" not in desk.sent[-1]
    desk.answer(["NVDA"], "how much is the buyback?", scope="news")
    assert "broker line" in desk.sent[-1] and "$80 billion" not in desk.sent[-1] and "8-K line" not in desk.sent[-1]
    desk.answer(["NVDA"], "how much is the buyback?")          # the widget: both
    assert "broker line" in desk.sent[-1] and "$80 billion" in desk.sent[-1]


def test_a_figure_is_moved_to_the_passage_it_came_from(monkeypatch):
    src = lambda n, text, kind="filing": {"n": n, "kind": kind, "title": "t", "publisher": "p", "url": None, "published": day(3), "text": text}
    srcs = [src(1, "Nvidia may repurchase shares from time to time."), src(2, "Nvidia repurchased 28.9 million shares in August.")]
    told = lambda text, srcs: (monkeypatch.setattr(llm, "ask", lambda *a, **k: {"answered": True, "points": [{"text": text, "sources": [1]}]}), A.write(srcs, "NVDA", "q?"))[1]
    assert told("Nvidia repurchased 28.9 million shares.", srcs)["points"][0]["sources"] == [2]
    assert not told("Nvidia repurchased 31.4 million shares.", srcs)["points"]                              # in no source
    assert not told("Layoffs affected 28.9 million workers across Europe.", srcs)["points"]                  # same figure, other matter
    assert not told("Nvidia repurchased 28.9 million shares.", [srcs[0], {**srcs[1], "kind": "story"}])["points"]      # news stays strict


def test_each_pane_keeps_its_own_brief(desk):
    desk.brief("NVDA", "NVIDIA", scope="filings")
    assert "from its SEC filings" in desk.sent[-1] and "$80 billion" in desk.sent[-1]
    desk.brief("NVDA", "NVIDIA", scope="news")
    n = len(desk.sent)
    desk.brief("NVDA", "NVIDIA", scope="filings")
    desk.brief("NVDA", "NVIDIA", scope="news")
    assert len(desk.sent) == n


def test_api(desk, monkeypatch):
    from seasonality.web.app import app
    c = app.test_client()
    d = c.get("/api/library/stock/NVDA").get_json()
    assert d["status"] == "ok" and d["listed"] and d["counts"]["waiting"] == 0 and [f["form"] for f in d["filings"]] == ["8-K", "10-Q", "ARS"]
    assert [f["form"] for f in d["insider_filings"]] == ["4"] and "sold" in d["insiders"]["text"]
    with FR.get().store.connect() as con:
        con.execute("UPDATE filings SET state = 'queued' WHERE form = '4'")
    waiting = lambda q: c.get("/api/library/stock/NVDA", query_string={"q": q}).get_json()["counts"]["waiting"]
    assert waiting("any new debt?") == 0 and waiting("are insiders selling?") == 1
    assert c.get("/api/library/stock/GC=F").get_json()["status"] == "none"
    late = c.get("/api/library").get_json()
    assert [(f["ticker"], f["form"]) for f in late["filings"]] == [("NVDA", "8-K"), ("NVDA", "10-Q")] and late["companies"] == 1
    with desk.store.connect():
        acc = "0000000001-26-000001"
    assert c.get(f"/api/library/filing/{acc}").status_code == 404 and c.get("/api/library/filing/x").status_code == 404
    monkeypatch.setattr(FR.get().store, "text", lambda a, n: {"accession": a, "passages": [], "total": 0})
    assert c.get(f"/api/library/filing/{acc}").get_json()["accession"] == acc
    ask = lambda **kw: c.post("/api/newsdesk/ask", json={"symbols": ["NVDA"], "question": "how much is the buyback?", **kw})
    assert ask(scope="filings").get_json()["sources"][0]["kind"] == "filing" and ask(scope="gossip").status_code == 400
    monkeypatch.delenv("SEC_USER_AGENT")
    assert c.get("/api/library/stock/NVDA").get_json()["status"] == "no_contact"
    monkeypatch.setenv("SEC_USER_AGENT", "Test Person test@example.org")
    monkeypatch.setenv("FILINGS", "off")
    assert c.get("/api/library/stock/NVDA").get_json()["status"] == "off"


def test_command(lib, monkeypatch, capsys):
    from seasonality import cli
    monkeypatch.setattr(FR, "Library", lambda: lib)
    assert cli.main(["filings", "nvda"]) == 0 and "3 filings stored" in capsys.readouterr().out
    monkeypatch.setattr(SD, "contact", lambda: None)
    assert cli.main(["filings"]) == 1 and "SEC contact" in capsys.readouterr().out
