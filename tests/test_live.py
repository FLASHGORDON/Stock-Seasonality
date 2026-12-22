"""Live news channels: reading a channel's /live page, classifying your own stream links, and the local-only API."""
import pytest

from seasonality.market import live as LV

LIVE_PAGE = """<html><head><meta name="title" content="LIVE: Markets &amp; more">
<link rel="canonical" href="https://www.youtube.com/watch?v=KQp-e_XQnDE"></head>
<script>var x = {"isLiveNow":true,"playableInEmbed":true};</script></html>"""
HOME_PAGE = """<html><head><meta name="title" content="Some Channel">
<link rel="canonical" href="https://www.youtube.com/channel/UC123"></head></html>"""


def test_parse_live_page():
    got = LV.parse_live_page(LIVE_PAGE)
    assert got == {"live": True, "video_id": "KQp-e_XQnDE", "title": "LIVE: Markets & more", "note": None}


def test_parse_off_air_and_not_embeddable():
    assert LV.parse_live_page(HOME_PAGE)["live"] is False
    blocked = LV.parse_live_page(LIVE_PAGE.replace('"playableInEmbed":true', '"playableInEmbed":false'))
    assert blocked["live"] is False and blocked["note"]


@pytest.mark.parametrize("url, want", [
    ("https://www.youtube.com/watch?v=KQp-e_XQnDE", {"kind": "youtube", "video_id": "KQp-e_XQnDE"}),
    ("https://youtu.be/KQp-e_XQnDE?t=3", {"kind": "youtube", "video_id": "KQp-e_XQnDE"}),
    ("https://m.youtube.com/live/KQp-e_XQnDE", {"kind": "youtube", "video_id": "KQp-e_XQnDE"}),
    ("https://www.youtube.com/@SkyNews/live", {"kind": "youtube", "handle": "SkyNews"}),
    ("https://example.com/news/index.m3u8?token=1", {"kind": "hls"}),
    ("http://example.com/clip.MP4", {"kind": "video"}),
])
def test_classify(url, want):
    assert LV.classify(url) == want


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/passwd", "https://example.com/page.html",
                                 "https://www.youtube.com/feed/trending", "not a link"])
def test_classify_rejects(url):
    with pytest.raises(ValueError):
        LV.classify(url)


@pytest.fixture
def no_network(monkeypatch, tmp_path):
    monkeypatch.setattr(LV, "CUSTOM", tmp_path / "live_custom.json")
    monkeypatch.setattr(LV, "resolve", lambda h: {"live": h != "dwnews", "video_id": "KQp-e_XQnDE", "title": h, "note": None})


def test_custom_streams_round_trip(no_network):
    a = LV.add_custom("  My   feed ", "https://example.com/a.m3u8")
    b = LV.add_custom("", "https://www.youtube.com/@SkyNews")
    assert a["name"] == "My feed" and b["name"] == "www.youtube.com"
    rows = {r["id"]: r for r in LV.channels()}
    assert rows["dwnews"]["live"] is False and rows["markets"]["live"] is True
    assert rows[a["id"]]["kind"] == "hls" and rows[a["id"]]["live"] is True
    assert rows[b["id"]]["video_id"] == "KQp-e_XQnDE"     # a channel link plays whatever that channel has live
    assert LV.remove_custom(a["id"]) and not LV.remove_custom(a["id"])
    assert [m["id"] for m in LV.custom()] == [b["id"]]


def test_api_add_is_local_only(no_network):
    from seasonality.web.app import app
    c = app.test_client()
    body = {"name": "x", "url": "https://example.com/a.m3u8"}
    assert c.post("/api/live/custom", json=body, environ_base={"REMOTE_ADDR": "192.168.1.9"}).status_code == 403
    assert c.post("/api/live/custom", data="url=x", content_type="application/x-www-form-urlencoded").status_code == 415
    assert c.post("/api/live/custom", json={"url": "ftp://x"}).status_code == 422
    made = c.post("/api/live/custom", json=body).get_json()
    assert any(r["id"] == made["id"] for r in c.get("/api/live").get_json()["channels"])
    assert c.delete(f"/api/live/custom/{made['id']}", environ_base={"REMOTE_ADDR": "10.0.0.2"}).status_code == 403
    assert c.delete(f"/api/live/custom/{made['id']}").status_code == 200
