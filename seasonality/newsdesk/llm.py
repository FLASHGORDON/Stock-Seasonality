"""The local model, through Ollama's HTTP API. Nothing here leaves the computer (unless OLLAMA_HOST points elsewhere).

Environment (shell or .env): NEWS_MODEL (default qwen3.5:9b; also chosen on the Settings page), OLLAMA_HOST (default http://127.0.0.1:11434).
"""
from __future__ import annotations

import json
import os
import threading
import time

import requests

from seasonality.config import settings as ST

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
    return ST.news_model()[0] or DEFAULT_MODEL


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


def installed() -> list[dict]:
    """Every model Ollama has: [{"name", "size" in bytes, "params", "why_not"}], those that can be used first, largest first.
    why_not says why a model can't read the news, else None. Raises LLMError when Ollama isn't running."""
    try:
        r = requests.get(f"{host()}/api/tags", timeout=3)
        r.raise_for_status()
        found = r.json().get("models") or []
    except (requests.RequestException, ValueError):
        raise LLMError("Ollama isn't running. Open the Ollama app (or run: ollama serve).", down=True) from None
    out = []
    for m in found:
        about, can = m.get("details") or {}, m.get("capabilities")      # older versions of Ollama don't list capabilities
        writes = "completion" in can if can else "bert" not in (about.get("family") or "")
        why = ("Runs on Ollama's servers, not on this computer" if m.get("remote_host") or m.get("remote_model")
               else None if writes else "Can't write text; it only indexes it for search")
        out.append({"name": m["name"], "size": m.get("size") or 0, "params": about.get("parameter_size") or "", "why_not": why})
    return sorted(out, key=lambda m: (m["why_not"] is not None, -m["size"]))


def _unload(name: str) -> None:
    """Free a model's memory now. Where two don't fit, Ollama makes the new one wait until the old one's KEEP_ALIVE is over."""
    try:
        requests.post(f"{host()}/api/generate", timeout=(4, 30), json={"model": name, "keep_alive": 0})
    except requests.RequestException:
        pass        # it only makes the switch slower


def choose(name: str) -> None:
    """Use this installed model from the next call on, if it passes a short trial (answer.trial). A model that can't
    do the job would have stories set aside for good after a few failures."""
    global _status
    found = next((m for m in installed() if m["name"] == name), None)
    if found is None:
        raise ValueError(f"Ollama doesn't have {name}.")
    if found["why_not"]:
        raise ValueError(f"{name} can't be used: {found['why_not'][0].lower()}{found['why_not'][1:]}.")
    from seasonality.newsdesk.answer import trial
    if name != model():
        _unload(model())
    try:
        passed = trial(name)
    except LLMError as e:
        if e.down:
            raise
        passed = False
    if not passed:
        raise ValueError(f"{name} couldn't answer a simple test question about a one-line story, so the model wasn't changed.")
    ST.save_news_model(name)
    _status = None


def _reply(r, on_text) -> dict:
    """A streamed reply, put back together as if it had come at once. on_text(everything so far) runs after each piece."""
    if r.status_code != 200:
        return {}
    said, last = "", {}
    for line in r.iter_lines():
        if not line:
            continue
        last = json.loads(line)
        if last.get("error"):
            raise LLMError(f"Ollama: {last['error']}"[:300])
        said += (last.get("message") or {}).get("content") or ""
        on_text(said)
    if not last.get("done"):
        raise LLMError("the model's answer was cut off")
    return {**last, "message": {"content": said}}


def ask(system: str, user: str, schema: dict, max_tokens: int = 700, urgent: bool = False, stats: dict | None = None,
        name: str | None = None, on_text=None) -> dict:
    """The model's answer as a dict in the given JSON schema. `stats` is filled with where the time went: queue_s waiting for
    another call, load_s loading the model, writing_s reading the prompt and writing, and the tokens written. on_text(raw JSON so
    far) is called while it writes; an exception from it stops the model."""
    global _status
    using = name or model()
    asked = time.monotonic()
    if stats is not None:
        stats["model"] = using
    _gate.enter(urgent)
    began = time.monotonic()
    try:
        if on_text:
            on_text("")         # given up on while it waited its turn? Then the model isn't started
        r = requests.post(f"{host()}/api/chat", timeout=TIMEOUT, **({"stream": True} if on_text else {}), json={
            "model": using, "stream": bool(on_text), "think": False, "format": schema, "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0, "num_ctx": CONTEXT, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        if on_text:
            with r:         # closing it early is what makes Ollama stop
                if r.status_code != 200:
                    r.content   # read why, before it closes
                streamed = _reply(r, on_text)
    except requests.ConnectionError:
        _status = None
        raise LLMError("Ollama isn't running", down=True) from None
    except requests.RequestException as e:
        raise LLMError(f"Ollama didn't answer: {type(e).__name__}") from None
    except ValueError:
        raise LLMError("the model's answer was cut off or wasn't valid JSON") from None
    finally:
        ended = time.monotonic()
        _gate.leave()
    if r.status_code != 200:
        _status = None
        try:
            why = r.json().get("error")
        except ValueError:
            why = None
        raise LLMError(f"Ollama: {why or f'HTTP {r.status_code}'}"[:300], down=r.status_code == 404)
    try:
        body = streamed if on_text else r.json()
        if stats is not None:
            load = (body.get("load_duration") or 0) / 1e9      # Ollama counts in nanoseconds
            stats.update(queue_s=began - asked, load_s=load, writing_s=max(0.0, ended - began - load), tokens=body.get("eval_count"))
        out = json.loads(body["message"]["content"])
    except (ValueError, KeyError, TypeError):
        raise LLMError("the model's answer was cut off or wasn't valid JSON") from None
    if not isinstance(out, dict):
        raise LLMError("the model's answer wasn't in the expected format")
    return out
