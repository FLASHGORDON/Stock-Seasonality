"""The agents' wallets and records, kept in cache/agents.json so they survive a restart."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from seasonality.analyst.store import plain
from seasonality.config.paths import CACHE_DIR

log = logging.getLogger(__name__)

PATH = CACHE_DIR / "agents.json"


class Store:
    def __init__(self, path: Path = PATH):
        self.path = path
        self.lock = threading.RLock()
        self.data = {}
        self.load()

    def load(self) -> None:
        with self.lock:
            data = {"backend": "plan", "agents": {}, "archive": [], "calls": {}, "final": None, "last_error": None}
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                self.data = data
                return
            try:
                d = json.loads(text)
                if not isinstance(d, dict) or not isinstance(d.get("agents"), dict):
                    raise ValueError("not an agents file")
            except ValueError as e:  # months of records: set it aside rather than overwrite it
                bad = self.path.with_name(f"agents.unreadable-{datetime.now():%Y%m%d-%H%M%S}.json")
                os.replace(self.path, bad)
                log.error("Agents: %s couldn't be read (%s); kept as %s", self.path, e, bad)
                self.data = data
                return
            self.data = {**data, **d}

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(plain(self.data), indent=1), encoding="utf-8")
            os.replace(tmp, self.path)

    def count_call(self, today: str) -> None:
        with self.lock:
            self.data["calls"] = {today: self.data["calls"].get(today, 0) + 1}

    def calls_today(self, today: str) -> int:
        return int(self.data["calls"].get(today, 0))
