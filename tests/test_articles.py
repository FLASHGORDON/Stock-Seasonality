"""Article reader: extraction, trimming, teaser detection and the public-address guard (offline)."""
import json
import socket

import pytest

from seasonality.market import articles as AR

SENT = "Shares of the company rose after it reported better quarterly results than analysts expected. "


class FakeResponse:
    def __init__(self, body: str, url="https://news.example.com/story", status=200):
        self.url, self.status_code, self.headers, self._body = url, status, {"content-type": "text/html"}, body.encode()
        self.is_redirect = False

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield self._body

    def close(self):
        pass


@pytest.fixture
def serve(monkeypatch):
    monkeypatch.setattr(AR, "_cache", {})

    def use(body, **kw):
        monkeypatch.setattr(AR, "_get", lambda url: FakeResponse(body, **kw))
    return use


def test_reads_json_ld_article_body_and_trims_at_a_sentence(serve):
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "NewsArticle", "headline": "Results beat",
                                                        "articleBody": SENT * 60}]}
    serve(f'<html><head><script type="application/ld+json">{json.dumps(ld)}</script></head><body><p>x</p></body></html>')
    a = AR.article("https://news.example.com/story")
    assert a["status"] == "ok" and a["title"] == "Results beat" and a["truncated"]
    assert AR.MIN_WORDS <= a["words"] <= AR.MAX_WORDS and a["text"].endswith(".")


def test_falls_back_to_article_paragraphs_without_boilerplate(serve):
    paras = "".join(f"<p>{SENT * 2}</p>" for _ in range(6))
    serve(f"<html><title>T</title><body><nav><p>{SENT}</p></nav><article>{paras}"
          "<p>Subscribe to our newsletter for more.</p></article><footer><p>All rights reserved</p></footer></body></html>")
    a = AR.article("https://news.example.com/story")
    assert a["status"] == "ok" and not a["truncated"] and "newsletter" not in a["text"]
    assert a["words"] == len((SENT * 12).split())


def test_teaser_only_pages_are_unavailable(serve):
    serve("<html><body><article><p>Only the first sentence of the story is shown here for free.</p></article></body></html>")
    a = AR.article("https://news.example.com/paywalled")
    assert a["status"] == "unavailable" and "teaser" in a["reason"]


def test_refuses_local_and_private_addresses(monkeypatch):
    monkeypatch.setattr(AR, "_cache", {})
    for ip in ("127.0.0.1", "192.168.1.10", "10.0.0.5", "169.254.169.254"):
        monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, ip=ip: [(None, None, None, "", (ip, 0))])
        a = AR.article(f"https://looks-public.example.com/{ip}")
        assert a["status"] == "unavailable" and "public" in a["reason"]
    assert AR.article("ftp://example.com/x")["status"] == "unavailable"


def test_trim_keeps_short_text_whole():
    assert AR.trim("One two three.") == ("One two three.", False)


def test_paragraphs_survive_the_cut():
    text = "\n\n".join(["One two three four five."] * 100)
    cut, short = AR.trim(text)
    assert short and cut.count("\n\n") == 79 and len(cut.split()) == 400
