"""Trading 212 Public API client, locked to the paper-trading (demo) environment.

Only the demo server is ever contacted; there is deliberately no way to point this at the
live (real-money) API. Credentials come from the environment:

    export T212_API_KEY=...       # generated in the Trading 212 app while in Practice mode
    export T212_API_SECRET=...

Docs: https://docs.trading212.com/api
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time

import requests

from seasonality.market.prices import CACHE_DIR

DEMO_URL = "https://demo.trading212.com/api/v0"
ENVIRONMENT = "demo"
INSTRUMENTS_CACHE = CACHE_DIR / "t212_instruments.json"
INSTRUMENTS_TTL = 24 * 3600   # the instrument list barely changes, and the endpoint allows 1 call / 50s
GET_TTL = 5                   # account summary is limited to 1 call / 5s; reuse recent reads
log = logging.getLogger(__name__)


class T212Error(RuntimeError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def configured() -> bool:
    return bool(os.environ.get("T212_API_KEY"))


_LONDON_SHORT = {"BTl_EQ": "BT/A"}     # positions come without a shortName, and this one can't be read off its ticker


def _yahoo_symbol(t212_ticker: str, short_name: str | None) -> str | None:
    """'AAPL_US_EQ' -> 'AAPL', 'BRK_B_US_EQ' or shortName 'BRK.B' -> 'BRK-B'. London: 'TSCOl_EQ' -> 'TSCO.L',
    shortName 'BT/A' -> 'BT-A.L'. Other exchanges aren't mapped."""
    if t212_ticker.endswith("l_EQ"):
        sym = (short_name or _LONDON_SHORT.get(t212_ticker) or t212_ticker[: -len("l_EQ")]).upper().rstrip(".")
        return sym.replace(".", "-").replace("/", "-").replace("_", "-") + ".L"
    if not t212_ticker.endswith("_US_EQ"):
        return None
    sym = (short_name or t212_ticker[: -len("_US_EQ")]).upper()
    return sym.replace(".", "-").replace("/", "-").replace("_", "-")


class Trading212:
    def __init__(self, key: str | None = None, secret: str | None = None, session: requests.Session | None = None):
        key = _clean(key or os.environ.get("T212_API_KEY"))
        secret = _clean(secret if secret is not None else os.environ.get("T212_API_SECRET"))
        if not key:
            raise T212Error("Trading 212 isn't set up: add a Practice-mode API key and secret in Settings "
                            "(⚙ in the dashboard), or export T212_API_KEY and T212_API_SECRET.", 503)
        self.s = session or requests.Session()
        if secret:
            self.s.auth = (key, secret)              # current scheme: HTTP Basic, key:secret
        else:
            self.s.headers["Authorization"] = key    # legacy single-key header
        self._get_cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, path: str, **kw):
        try:
            res = self.s.request(method, DEMO_URL + path, timeout=20, **kw)
        except requests.RequestException as e:
            raise T212Error(f"Couldn't reach Trading 212: {e}") from e
        if res.status_code == 429:
            reset = res.headers.get("x-ratelimit-reset")
            wait = max(1, int(float(reset) - time.time())) if reset else None
            raise T212Error("Trading 212 rate limit hit" + (f"; try again in {wait}s." if wait else "."), 429)
        if res.status_code == 401:
            raise T212Error("Trading 212 didn't accept the API key/secret (401). Usual causes: the key was created "
                            "in Real money mode instead of Practice (they're separate), T212_API_SECRET is missing "
                            "or doesn't belong to this key, or the key was revoked.", 401)
        if res.status_code == 403:
            raise T212Error(f"The API key is valid but lacks permission for {path} (403). Create a new Practice key "
                            "with account, portfolio, orders (read + execute) and metadata enabled.", 403)
        if not res.ok:
            try:
                body = res.json()
                detail = body.get("message") or body.get("code") or body.get("errorMessage") or json.dumps(body)
            except ValueError:
                detail = res.text[:300]
            raise T212Error(f"Trading 212 error {res.status_code}: {detail}", 400 if res.status_code < 500 else 502)
        return res.json() if res.content else None

    def _get(self, path: str, ttl: float = GET_TTL):
        with self._lock:
            hit = self._get_cache.get(path)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            value = self._request("GET", path)
            self._get_cache[path] = (time.time(), value)
            return value

    def _invalidate(self) -> None:
        with self._lock:
            self._get_cache.clear()

    # ------------------------------------------------------------------ account
    def summary(self) -> dict:
        return self._get("/equity/account/summary")

    def positions(self) -> list[dict]:
        return self._get("/equity/positions")

    def orders(self) -> list[dict]:
        return self._get("/equity/orders")

    # ------------------------------------------------------------------ instruments
    def instruments(self) -> list[dict]:
        """All instruments tradable on the account, cached on disk for a day."""
        if INSTRUMENTS_CACHE.exists() and time.time() - INSTRUMENTS_CACHE.stat().st_mtime < INSTRUMENTS_TTL:
            return json.loads(INSTRUMENTS_CACHE.read_text())
        try:
            data = self._request("GET", "/equity/metadata/instruments")
        except T212Error:
            if INSTRUMENTS_CACHE.exists():
                log.warning("Using cached Trading 212 instrument list")
                return json.loads(INSTRUMENTS_CACHE.read_text())
            raise
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        INSTRUMENTS_CACHE.write_text(json.dumps(data))
        return data

    def symbol_map(self) -> dict[str, dict]:
        """Yahoo symbol -> Trading 212 instrument, for US and London stocks and ETFs."""
        return build_symbol_map(self.instruments())

    # ------------------------------------------------------------------ orders (paper money only)
    def market_order(self, t212_ticker: str, quantity: float) -> dict:
        """Positive quantity buys, negative sells. Queued until the open if the market is closed."""
        _check_quantity(quantity)
        out = self._request("POST", "/equity/orders/market", json={"ticker": t212_ticker, "quantity": quantity})
        self._invalidate()
        return out

    def limit_order(self, t212_ticker: str, quantity: float, limit_price: float, time_validity: str = "DAY") -> dict:
        _check_quantity(quantity)
        if not (limit_price > 0 and math.isfinite(limit_price)):
            raise T212Error("Limit price must be positive", 400)
        if time_validity not in ("DAY", "GOOD_TILL_CANCEL"):
            raise T212Error("time_validity must be DAY or GOOD_TILL_CANCEL", 400)
        out = self._request("POST", "/equity/orders/limit", json={
            "ticker": t212_ticker, "quantity": quantity, "limitPrice": round(limit_price, 2),
            "timeValidity": time_validity})
        self._invalidate()
        return out

    def cancel_order(self, order_id: int) -> None:
        self._request("DELETE", f"/equity/orders/{int(order_id)}")
        self._invalidate()


def _clean(v: str | None) -> str | None:
    """Drop whitespace and quotes that sneak in when pasting keys into `export`."""
    return v.strip().strip("'\"").strip() if v else v


def _check_quantity(q: float) -> None:
    if not (isinstance(q, (int, float)) and math.isfinite(q) and q != 0):
        raise T212Error("Quantity must be a non-zero number", 400)


def build_symbol_map(instruments: list[dict]) -> dict[str, dict]:
    out = {}
    for ins in instruments:
        if ins.get("type") not in ("STOCK", "ETF"):
            continue
        sym = _yahoo_symbol(ins.get("ticker", ""), ins.get("shortName"))
        if sym and sym not in out:
            out[sym] = ins
    return out


def position_symbol(pos: dict) -> str | None:
    ins = pos.get("instrument") or {}
    return _yahoo_symbol(ins.get("ticker", ""), None)


def shares_for(budget: float, price: float, decimals: int = 2) -> float:
    """Fractional share count that fits within `budget`, rounded down."""
    if not (budget > 0 and price > 0):
        return 0.0
    f = 10 ** decimals
    return math.floor(budget / price * f) / f


_client: Trading212 | None = None


def client() -> Trading212:
    """Shared client so the GET cache and rate limits are respected across requests."""
    global _client
    if _client is None:
        _client = Trading212()
    return _client
