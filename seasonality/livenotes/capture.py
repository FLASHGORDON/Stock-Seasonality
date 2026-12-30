"""Turn a few minutes of a live YouTube stream into text, on this computer.

Run by runner.py every five minutes in a process of its own, so the speech model's memory (650 MB) is free in between. By hand:

    python -m seasonality.livenotes.capture                  the last five minutes of Bloomberg, as text

The stream's playlist holds its last hour with the time of every five-second piece. So nothing has to listen all the time: each run
fetches the pieces since the last one, sound only, and after a sleep the missed part (up to an hour) can still be had.

It looks at the stream like any visitor who isn't signed in. If YouTube wants a sign-in or refuses, it says so and stops; it doesn't
try to get round that. Needs the "live-notes" packages: uv sync --inexact --group live-notes
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urljoin

import requests

from seasonality.config.paths import CACHE_DIR

URL = "https://www.youtube.com/@markets/live"
WINDOW = 300           # seconds of sound per run
MODEL = "base.en"      # 9x as fast as speech on an M1 Pro; small.en gets more names right and takes three times the work
THREADS = 4
RATE = 16_000
# Names the speech model otherwise spells by ear ("CalShee"). It only makes them likelier; it can't put them in.
HINT = ("Bloomberg, S&P 500, Nasdaq, Fed, FOMC, Treasury yields, basis points, Nvidia, AMD, TSMC, Micron, OpenAI, Anthropic, Kalshi, Polymarket, "
        "Palantir, CoreWeave, Tesla, SpaceX, BlackRock, KKR, JPMorgan, Goldman Sachs, Bitcoin, WTI, Brent, OPEC, ECB, CFTC, SEC.")


class CaptureError(Exception):
    """Said to the user as it is. `wait`: seconds before it's worth trying again."""

    def __init__(self, message: str, wait: int = 600):
        super().__init__(message)
        self.wait = wait


def find_stream(url: str) -> str:
    """The address of the stream's sound: a playlist of short pieces."""
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Quiet()}) as y:
            info = y.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        if re.search(r"sign in|not a bot|confirm", str(e), re.I):
            raise CaptureError("YouTube asked for a sign-in, so the stream can't be read right now.", 3600) from None
        if re.search(r"not currently live|offline|will begin|no video", str(e), re.I):
            raise CaptureError("The channel is off air.") from None
        raise CaptureError("The stream couldn't be opened. If it stays that way, update yt-dlp.", 1800) from None
    if info.get("live_status") != "is_live":
        raise CaptureError("The channel is off air.")
    found = [f for f in info.get("formats") or [] if "m3u8" in (f.get("protocol") or "")]
    sound = [f for f in found if f["format_id"] in ("234", "233")]      # the better sound-only one first
    best = sorted(sound, key=lambda f: f["format_id"], reverse=True) or sorted((f for f in found if f.get("acodec") not in (None, "none")), key=lambda f: f.get("tbr") or 0)
    if not best:
        raise CaptureError("The stream has no sound that can be read.", 1800)
    return best[0]["url"]


class _Quiet:
    debug = info = warning = error = staticmethod(lambda *a, **k: None)


def pieces(playlist: str, base: str) -> list[tuple[float, float, str]]:
    """[(when it starts, seconds, address)] from an HLS playlist."""
    out, at, length = [], None, 0.0
    for line in playlist.splitlines():
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            at = datetime.fromisoformat(line.split(":", 1)[1].strip().replace("Z", "+00:00")).timestamp()
        elif line.startswith("#EXTINF:"):
            length = float(re.match(r"#EXTINF:([\d.]+)", line)[1])
        elif line and not line.startswith("#") and at is not None:
            out.append((at, length, urljoin(base, line)))
            at += length
    return out


def choose(found: list[tuple[float, float, str]], since: float | None, window: float = WINDOW) -> list[tuple[float, float, str]]:
    """The pieces of the next full window after `since` (None: the latest one). Empty when it hasn't all been broadcast yet."""
    if not found:
        return []
    end = found[-1][0] + found[-1][1]
    start = max(found[0][0], end - window if since is None else since)
    if since is not None and end < start + window:
        return []
    return [p for p in found if start - 0.5 * p[1] <= p[0] < start + window - 0.5 * p[1]]


def fetch(url: str) -> bytes:
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.content


def decode(sound: bytes):
    """The sound as the speech model wants it: 16,000 numbers a second."""
    import av
    import numpy as np
    out, to = [], av.AudioResampler("s16", "mono", RATE)
    with av.open(io.BytesIO(sound)) as c:
        for frame in c.decode(audio=0):
            out += [x.to_ndarray() for x in to.resample(frame)]
    out += [x.to_ndarray() for x in to.resample(None)]
    return np.concatenate(out, axis=1)[0].astype(np.float32) / 32768


def transcribe(audio) -> str:
    from faster_whisper import WhisperModel
    model = WhisperModel(os.environ.get("LIVE_NOTES_SPEECH") or MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS, download_root=str(CACHE_DIR / "speech"))
    said, _ = model.transcribe(audio, language="en", beam_size=1, vad_filter=True, condition_on_previous_text=False, hotwords=HINT)
    return tidy(s.text for s in said if s.no_speech_prob < 0.8)


def tidy(parts) -> str:
    """One text. Over music the speech model says the same line again and again; it's kept once."""
    out = []
    for p in (" ".join(p.split()) for p in parts):
        if p and p not in out[-3:]:
            out.append(p)
    return " ".join(out)


def capture(url: str = URL, since: float | None = None, stream: str | None = None) -> dict:
    """{"stream", "start", "end", "text"}, or {"stream", "wait": seconds} when the next window isn't complete. `stream` is what an
    earlier run found; it works for some hours."""
    found = None
    if stream:
        try:
            found = pieces(fetch(stream).decode(), stream)
        except requests.RequestException:
            pass            # it has expired: look again
    if not found:
        stream = find_stream(url)
        try:
            found = pieces(fetch(stream).decode(), stream)
        except requests.RequestException as e:
            code = getattr(e.response, "status_code", None)
            raise CaptureError(f"YouTube refused the stream (HTTP {code})." if code else "The stream couldn't be reached.", 1800 if code else 300) from None
    if not found:
        raise CaptureError("The stream is empty right now.")
    take = choose(found, since)
    if not take:
        return {"stream": stream, "wait": max(5, round(max(found[0][0], since) + WINDOW - found[-1][0] - found[-1][1]) + 5)}
    try:
        with ThreadPoolExecutor(4) as pool:
            sound = b"".join(pool.map(fetch, [p[2] for p in take]))
    except requests.RequestException:
        raise CaptureError("Part of the stream couldn't be fetched.", 60) from None
    return {"stream": stream, "start": take[0][0], "end": take[-1][0] + take[-1][1], "text": transcribe(decode(sound))}


def main() -> int:
    """With --json: {"url", "since", "stream"} on stdin, the result or {"error", "wait"} on stdout."""
    if hasattr(os, "nice"):
        os.nice(10)         # everything else on this computer goes first
    ask = json.load(sys.stdin) if "--json" in sys.argv[1:] else None
    try:
        out = capture(**ask) if ask is not None else capture()
    except CaptureError as e:
        out = {"error": str(e), "wait": e.wait}
    if ask is not None:
        print(json.dumps(out))
        return 0
    print(out.get("error") or f"{time.strftime('%H:%M', time.localtime(out['start']))} to {time.strftime('%H:%M', time.localtime(out['end']))}\n\n{out['text']}")
    return "error" in out


if __name__ == "__main__":
    sys.exit(main())
