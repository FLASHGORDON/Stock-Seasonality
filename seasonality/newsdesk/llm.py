"""The local model, through Ollama's HTTP API. Nothing here leaves the computer (unless OLLAMA_HOST points elsewhere).

Environment (shell or .env): NEWS_MODEL (default qwen3.5:9b), OLLAMA_HOST (default http://127.0.0.1:11434).
"""
from __future__ import annotations

import json
import os
import threading
import time

import requests

DEFAULT_MODEL = "qwen3.5:9b"
CONTEXT = 8192         # tokens; one size for every call, because a different size makes Ollama reload the model
KEEP_ALIVE = "3m"      # then the model's memory is freed until the next story
TIMEOUT = (4, 180)     # connect, read seconds (the first call also loads the model)
STATUS_TTL = 15


class LLMError(Exception):
    """The model couldn't answer. `down` means Ollama or the model is missing, so trying another story is pointless."""

    def __init__(self, message: str, down: bool = False):
        super().__init__(message)
        self.down = down


def model() -> str:
    return os.environ.get("NEWS_MODEL", "").strip() or DEFAULT_MODEL


def host() -> str:
    h = os.environ.get("OLLAMA_HOST", "").strip().rstrip("/") or "127.0.0.1:11434"
    h = h if h.startswith(("http://", "https://")) else f"http://{h}"
    h = h.replace("//0.0.0.0", "//127.0.0.1")    # what people set to make Ollama listen everywhere; not an address to call
    return h if h.count(":") > 1 else f"{h}:11434"


class _Gate:
    """One call at a time; a person waiting for an answer goes ahead of background reading."""

    def __init__(self):
        self.cond = threading.Condition()
        self.busy, self.people = False, 0

    def enter(self, urgent: bool) -> None:
        with self.cond:
            self.people += urgent
            self.cond.wait_for(lambda: not self.busy and (urgent or not self.people))
            self.people -= urgent
            self.busy = True

    def leave(self) -> None:
        with self.cond:
            self.busy = False
            self.cond.notify_all()


_gate = _Gate()
_status: tuple[float, dict] | None = None


def status() -> dict:
    """{"ok", "model", "note"}: is Ollama running, and does it have the model?"""
    global _status
    if _status and time.time() - _status[0] < STATUS_TTL and _status[1]["model"] == model():
        return _status[1]
    want, note = model(), None
    try:
        r = requests.get(f"{host()}/api/tags", timeout=3)
        r.raise_for_status()
        have = {m.get("name") for m in r.json().get("models", [])}
        if want not in have and f"{want}:latest" not in have:
            note = f"Ollama doesn't have {want}. In a terminal: ollama pull {want}"
    except (requests.RequestException, ValueError):
        note = "Ollama isn't running. Open the Ollama app (or run: ollama serve)."
    _status = (time.time(), {"ok": note is None, "model": want, "note": note})
    return _status[1]


def ask(system: str, user: str, schema: dict, max_tokens: int = 700, urgent: bool = False) -> dict:
    """The model's answer as a dict in the given JSON schema."""
    global _status
    _gate.enter(urgent)
    try:
        r = requests.post(f"{host()}/api/chat", timeout=TIMEOUT, json={
            "model": model(), "stream": False, "think": False, "format": schema, "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0, "num_ctx": CONTEXT, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    except requests.ConnectionError:
        _status = None
        raise LLMError("Ollama isn't running", down=True) from None
    except requests.RequestException as e:
        raise LLMError(f"Ollama didn't answer: {type(e).__name__}") from None
    finally:
        _gate.leave()
    if r.status_code != 200:
        _status = None
        try:
            why = r.json().get("error")
        except ValueError:
            why = None
        raise LLMError(f"Ollama: {why or f'HTTP {r.status_code}'}"[:300], down=r.status_code == 404)
    try:
        out = json.loads(r.json()["message"]["content"])
    except (ValueError, KeyError, TypeError):
        raise LLMError("the model's answer was cut off or wasn't valid JSON") from None
    if not isinstance(out, dict):
        raise LLMError("the model's answer wasn't in the expected format")
    return out
