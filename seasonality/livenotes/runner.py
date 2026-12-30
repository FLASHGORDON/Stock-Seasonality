"""The background loop: five minutes of Bloomberg at a time becomes text (capture.py), then notes (notes.py). Off until turned on in
the page's Live section. Whether on or off, it erases what is older than 24 hours."""
from __future__ import annotations

import importlib.util
import json
import logging
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from seasonality.config import paths
from seasonality.livenotes import notes as LN
from seasonality.livenotes.store import KEEP, Store
from seasonality.newsdesk import llm

log = logging.getLogger(__name__)

CHANNEL, URL = "Bloomberg", "https://www.youtube.com/@markets/live"
FIRST_RUN_DELAY = 40
PRUNE_EVERY = 600
TIMEOUT = 600          # a run: normally half a minute; the first also downloads the speech model
INSTALL = "uv sync --inexact --group live-notes"
RECENT = 24            # headlines a new one is compared with: about an hour's


def missing() -> str | None:
    """Why this copy of the app can't do it, or None."""
    if paths.FROZEN:
        return "Live notes work only when the app is run from its source code, not in the downloaded app."
    if not all(importlib.util.find_spec(m) for m in ("yt_dlp", "faster_whisper")):
        return f"Live notes need two more packages. In a terminal, in the app's folder: {INSTALL}. Then restart the app."
    return None


class Runner:
    def __init__(self, store: Store | None = None, forget=lambda before: None):
        """`forget(before)` erases what other parts of the app kept of what was said before that time."""
        self.store, self.forget = store or Store(), forget
        self.me = uuid.uuid4().hex
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.process: subprocess.Popen | None = None
        self.doing: str | None = None
        self.error: str | None = None           # of the capture
        self.note_error: str | None = None      # of the model
        self.next = 0.0                         # when the next window is complete

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.erase()
        self.thread = threading.Thread(target=self._loop, name="live-notes", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        self.wake.wait(FIRST_RUN_DELAY)
        while True:
            self.wake.clear()
            try:
                wait = self.step()
            except Exception as e:      # keep the loop alive; the page shows the error
                log.exception("Live notes failed")
                self.error, wait = f"{type(e).__name__}: {e}", 300
            finally:
                self.doing = None
            if wait > 0:
                self.wake.wait(min(wait, PRUNE_EVERY))

    def step(self) -> float:
        """Erase, capture what's due, write its notes. -> seconds until there's something to do."""
        self.erase()
        if not self.store.get("on") or missing() or not self.store.claim(self.me, TIMEOUT + PRUNE_EVERY + 60):
            return PRUNE_EVERY
        if self.next <= time.time():
            self.next = time.time() + self.capture()
        self.write()
        return self.next - time.time()

    def erase(self) -> None:
        self.store.prune()
        try:
            self.forget(time.time() - KEEP)
        except Exception:       # tried again in a few minutes
            log.exception("Live notes: couldn't erase what answers quoted")

    def capture(self) -> float:
        """One window. -> seconds until the next try; 0 when more may be waiting."""
        self.doing = "listening"
        out = self._run({"url": URL, "since": self.store.get("since"), "stream": self.store.get("stream")})
        if not self.store.get("on"):        # turned off meanwhile
            return PRUNE_EVERY
        if "error" in out:
            self.error = out["error"]
            log.warning("Live notes: %s", self.error)
            return out.get("wait", 600)
        self.error = None
        self.store.set(stream=out["stream"])
        if "wait" in out:
            return out["wait"]
        self.store.add(out["start"], out["end"], out["text"])
        self.store.set(since=out["end"])
        return 0

    def _run(self, ask: dict) -> dict:
        """The capture script, in a process of its own that ends and gives its memory back."""
        root = Path(__file__).resolve().parents[2]
        self.process = subprocess.Popen([sys.executable, "-m", "seasonality.livenotes.capture", "--json"], cwd=root, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            said, trouble = self.process.communicate(json.dumps(ask), timeout=TIMEOUT)
            return json.loads(said.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.communicate()
            return {"error": "Listening took too long.", "wait": 600}
        except (ValueError, IndexError):
            log.warning("Live notes: the capture ended without a result: %s", trouble[-600:])
            return {"error": "The sound couldn't be turned into text. The app's log says why.", "wait": 600}
        finally:
            self.process = None

    def write(self) -> None:
        """Notes for every window that has none yet. Without the model they wait; the transcript is kept meanwhile."""
        from seasonality.newsdesk.answer import find_symbols
        while self.store.get("on") and (w := self.store.queued()):
            if not (s := llm.status())["ok"]:
                self.note_error = s["note"]
                return
            self.doing = "writing"
            try:
                stories = LN.write(w["text"], CHANNEL, [n["headline"] for n in self.store.notes(RECENT)])
            except llm.LLMError as e:
                self.note_error = str(e)
                if e.down:
                    return
                self.store.failed(w)
                continue
            self.note_error = None
            # Company names only: in a transcript, capitals such as WTI or CTA are seldom a ticker
            self.store.noted(w, [{**s, "tickers": find_symbols(" ".join([s["headline"], *s["points"]]), {})} for s in stories])

    # ---------------------------------------------------------------- for the API
    def turn(self, on: bool) -> None:
        if on and (why := missing()):
            raise ValueError(why)
        self.store.set(on=on, **({"since": None} if on else {}))      # on: from now, not from where it stopped
        self.error = self.note_error = None
        self.next = 0.0
        if not on and (p := self.process):
            p.terminate()
        self.wake.set()

    def view(self) -> dict:
        on = bool(self.store.get("on"))
        return {"on": on, "can": missing(), "channel": CHANNEL, "url": URL, "hours": KEEP // 3600, "doing": self.doing if on else None,
                "problem": (self.error or self.note_error) if on else None, "next": self.next if on and self.next > time.time() else None, "notes": self.store.notes()}


_runner: Runner | None = None
_guard = threading.Lock()


def _forget(before: float) -> None:
    from seasonality.newsdesk import runner as ND
    ND.get().metrics.forget_tv(before)


def get() -> Runner:
    global _runner
    with _guard:
        if _runner is None:
            _runner = Runner(forget=_forget)
        return _runner


def start() -> None:
    get().start()
