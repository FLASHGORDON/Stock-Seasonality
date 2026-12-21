"""The analyst's cases and counters, kept in cache/opportunities.json so they survive a restart."""
from __future__ import annotations

import json
import math
import os
import threading
from datetime import date
from pathlib import Path

from seasonality.config.paths import CACHE_DIR

PATH = CACHE_DIR / "opportunities.json"
KEEP_ENDED_DAYS = 7     # a case that stopped qualifying stays visible (as ended) this long


def plain(x):
    """JSON-safe: numpy scalars to Python, NaN/inf to None, dates to ISO strings."""
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if hasattr(x, "tolist") and not isinstance(x, (str, bytes)):  # numpy scalars and arrays, pandas Index
        return plain(x.tolist())
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, date):
        return x.isoformat()
    return x


class Store:
    def __init__(self, path: Path = PATH):
        self.path = path
        self.lock = threading.RLock()
        self.data = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text())
            if isinstance(d, dict) and isinstance(d.get("cases"), dict):
                return d
        except (OSError, ValueError):
            pass
        return {"cases": {}, "calls": {}, "usage": {"input_tokens": 0, "output_tokens": 0}, "last_run": None,
                "last_scan": None, "last_error": None}

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(plain(self.data), indent=1))
            os.replace(tmp, self.path)

    # ---------------------------------------------------------------- Claude call budget
    def calls_today(self, today: str | None = None) -> int:
        return int(self.data["calls"].get(today or date.today().isoformat(), 0))

    def count_call(self, usage: dict | None, today: str | None = None) -> None:
        with self.lock:
            today = today or date.today().isoformat()
            calls = {d: n for d, n in self.data["calls"].items() if d >= _days_ago(today, 30)}
            calls[today] = calls.get(today, 0) + 1
            self.data["calls"] = calls
            for k in ("input_tokens", "output_tokens"):
                self.data["usage"][k] = self.data["usage"].get(k, 0) + int((usage or {}).get(k) or 0)

    # ---------------------------------------------------------------- cases
    def cases(self) -> dict[str, dict]:
        return self.data["cases"]

    def mark_seen(self, tickers: list[str] | None = None) -> int:
        with self.lock:
            n = 0
            for t, c in self.data["cases"].items():
                if (tickers is None or t in tickers) and not c.get("seen"):
                    c["seen"] = True
                    n += 1
            if n:
                self.save()
            return n

    def prune(self, today: str | None = None) -> None:
        cutoff = _days_ago(today or date.today().isoformat(), KEEP_ENDED_DAYS)
        with self.lock:
            self.data["cases"] = {t: c for t, c in self.data["cases"].items()
                                  if c.get("active") or (c.get("ended") or "")[:10] >= cutoff}


def _days_ago(iso: str, days: int) -> str:
    from datetime import timedelta
    return (date.fromisoformat(iso) - timedelta(days=days)).isoformat()
