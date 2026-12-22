"""Live news channels for the widget's Live tab.

Only the outlets' own free 24/7 streams, played through YouTube's official embed player. Each channel is a YouTube
handle; its current live video is read from the public https://www.youtube.com/@handle/live page (cached for 10
minutes), so a channel that isn't streaming shows as off air instead of a broken player.

You can add your own streams (a YouTube link, or an HLS .m3u8 / video URL you're entitled to watch). They're kept in
cache/live_custom.json and played directly by the widget; the server never fetches or relays them.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import parse_qs, urlparse

import requests

from seasonality.config.paths import CACHE_DIR

log = logging.getLogger(__name__)

# (handle, name, group). Checked live and embeddable in December 2026.
CHANNELS = [
    ("markets", "Bloomberg", "Markets"),
    ("YahooFinance", "Yahoo Finance", "Markets"),
    ("CBSNews", "CBS News 24/7", "US news"),
    ("ABCNews", "ABC News Live", "US news"),
    ("NBCNews", "NBC News NOW", "US news"),
    ("LiveNOWFOX", "LiveNOW from FOX", "US news"),
    ("ScrippsNews", "Scripps News", "US news"),
    ("Reuters", "Reuters", "US news"),
    ("SkyNews", "Sky News", "World"),
    ("aljazeeraenglish", "Al Jazeera English", "World"),
    ("dwnews", "DW News", "World"),
    ("France24_en", "France 24", "World"),
    ("euronews", "Euronews", "World"),
]
TTL = 10 * 60
CUSTOM = CACHE_DIR / "live_custom.json"
MAX_CUSTOM = 20
# requests' own User-Agent, unchanged: a browser one gets YouTube's cookie-consent page (in the UK/EU) instead.
HEADERS = {"Accept-Language": "en-US,en;q=0.8"}
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
HANDLE = re.compile(r"^[A-Za-z0-9._-]{3,30}$")

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def parse_live_page(html: str) -> dict:
    """{live, video_id, title} from a channel's /live page. Not live: the page is the channel's home page instead."""
    canon = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"', html)
    live = '"isLiveNow":true' in html
    embeddable = '"playableInEmbed":false' not in html
    title = re.search(r'<meta name="title" content="([^"]*)"', html)
    return {"live": bool(canon and live and embeddable), "video_id": canon[1] if canon else None,
            "title": unescape(title[1]) if title else None,
            "note": None if embeddable else "this stream can't be played outside YouTube"}


def resolve(handle: str) -> dict:
    """The channel's current live stream (cached). Never raises: a failed lookup reads as off air."""
    with _lock:
        hit = _cache.get(handle)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        r = requests.get(f"https://www.youtube.com/@{handle}/live", headers=HEADERS, timeout=10)
        r.raise_for_status()
        out = parse_live_page(r.text)
    except requests.RequestException as e:
        log.warning("Live check for @%s failed: %s", handle, e)
        out = {"live": False, "video_id": None, "title": None, "note": "couldn't check right now"}
    out["checked"] = time.strftime("%H:%M")
    with _lock:
        _cache[handle] = (time.time(), out)
    return out


# ---------------------------------------------------------------- your own streams
def classify(url: str) -> dict:
    """What kind of stream a link is: {kind: youtube, video_id | handle} or {kind: hls | video}. Raises ValueError."""
    url = (url or "").strip()
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname or len(url) > 1000:
        raise ValueError("Paste a full http(s) link")
    host = u.hostname.lower().removeprefix("www.").removeprefix("m.")
    if host in ("youtube.com", "youtu.be"):
        vid = (parse_qs(u.query).get("v") or [None])[0]
        parts = [p for p in u.path.split("/") if p]
        if host == "youtu.be" and parts:
            vid = parts[0]
        elif parts[:1] in (["live"], ["embed"], ["shorts"]) and len(parts) > 1:
            vid = parts[1]
        if vid and VIDEO_ID.match(vid):
            return {"kind": "youtube", "video_id": vid}
        if parts and parts[0].startswith("@") and HANDLE.match(parts[0][1:]):
            return {"kind": "youtube", "handle": parts[0][1:]}
        raise ValueError("That YouTube link isn't a video or a channel (@name)")
    path = u.path.lower()
    if path.endswith(".m3u8"):
        return {"kind": "hls"}
    if path.endswith((".mp4", ".m4v", ".mov", ".webm")):
        return {"kind": "video"}
    raise ValueError("Use a YouTube link, an HLS stream (.m3u8) or a video file link (.mp4)")


def custom() -> list[dict]:
    try:
        items = json.loads(CUSTOM.read_text())
        return [i for i in items if isinstance(i, dict) and "id" in i and "url" in i][:MAX_CUSTOM]
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    CUSTOM.parent.mkdir(parents=True, exist_ok=True)
    CUSTOM.write_text(json.dumps(items, indent=1))


def add_custom(name: str, url: str) -> dict:
    name = " ".join((name or "").split())[:40]
    info = classify(url)
    items = custom()
    if len(items) >= MAX_CUSTOM:
        raise ValueError(f"You can keep up to {MAX_CUSTOM} streams; remove one first")
    item = {"id": uuid.uuid4().hex[:10], "name": name or urlparse(url).hostname, "url": url.strip(), **info}
    _save([*items, item])
    return item


def remove_custom(item_id: str) -> bool:
    items = custom()
    keep = [i for i in items if i["id"] != item_id]
    _save(keep)
    return len(keep) != len(items)


# ---------------------------------------------------------------- what the tab shows
def channels() -> list[dict]:
    """Every channel with its live status, then your own streams. Lookups run in parallel."""
    mine = custom()
    handles = [h for h, _, _ in CHANNELS] + [m["handle"] for m in mine if m.get("handle")]
    with ThreadPoolExecutor(8) as pool:
        status = dict(zip(handles, pool.map(resolve, handles)))
    out = []
    for h, name, group in CHANNELS:
        s = status[h]
        out.append({"id": h, "name": name, "group": group, "kind": "youtube", "custom": False, **s,
                    "page": f"https://www.youtube.com/@{h}/live"})
    for m in mine:
        row = {"id": m["id"], "name": m["name"], "group": "Yours", "custom": True, "kind": m["kind"], "url": m["url"],
               "page": m["url"], "title": None, "note": None}
        if m.get("handle"):
            row.update({k: v for k, v in status[m["handle"]].items()})
        elif m["kind"] == "youtube":
            row.update(live=True, video_id=m["video_id"])
        else:
            row.update(live=True, video_id=None)
        out.append(row)
    return out
