"""Where the app keeps its files (cache, PDF reports, API keys).

Running from the source tree (uv run main.py ...): next to the code, as before: cache/, reports/, .env.
Running as the packaged macOS app: the bundle is read-only, so ~/Library/Application Support/Stock Seasonality/.
STOCK_SEASONALITY_HOME overrides both.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Stock Seasonality"
FROZEN = bool(getattr(sys, "frozen", False))  # set by PyInstaller


def _home() -> Path:
    if os.environ.get("STOCK_SEASONALITY_HOME"):
        return Path(os.environ["STOCK_SEASONALITY_HOME"]).expanduser()
    if FROZEN:
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(__file__).resolve().parent.parent


HOME = _home()
CACHE_DIR = HOME / "cache"
# The packaged app puts PDFs where people look for them; an explicit STOCK_SEASONALITY_HOME keeps them inside it.
REPORT_DIR = (Path.home() / "Documents" / f"{APP_NAME} Reports"
              if FROZEN and not os.environ.get("STOCK_SEASONALITY_HOME") else HOME / "reports")
ENV_FILE = HOME / ".env"
