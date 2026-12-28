"""API keys kept in the .env file (see paths.ENV_FILE), editable from the dashboard's Settings page.

Variables already exported in the shell win over the file, as they always have for the terminal.
"""
from __future__ import annotations

import os
import re

from seasonality.config.paths import ENV_FILE

# name -> (label, help text, link to get one)
KEYS: dict[str, tuple[str, str, str]] = {
    "ANTHROPIC_API_KEY": ("Claude API key", "Turns on “Ask Claude” about a stock.",
                          "https://console.anthropic.com/settings/keys"),
    "FRED_API_KEY": ("FRED API key", "Optional. Adds CPI release dates to the event study.",
                     "https://fred.stlouisfed.org/docs/api/api_key.html"),
    "T212_API_KEY": ("Trading 212 API key", "Practice-mode key for paper trading (Settings → API in the app).",
                     "https://helpcentre.trading212.com/hc/en-us/articles/14584770928157"),
    "T212_API_SECRET": ("Trading 212 API secret", "Shown with the key when you generate it.", ""),
    "SEC_USER_AGENT": ("SEC contact: your name and email", "SEC requires a name and email on every request. Turns on "
                       "company fundamentals for Buy the dip, 8-K filing flags and the Investors (13F) search. "
                       "Sent only to sec.gov, e.g. “Jane Doe jane@example.com”.",
                       "https://www.sec.gov/os/accessing-edgar-data"),
}
PLAIN = {"SEC_USER_AGENT"}  # not a secret: shown back on the Settings page, and may contain spaces
_from_file: set[str] = set()  # keys this process took from the file (so a later edit may replace them)
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _read() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            m = _LINE.match(line)
            if m and not line.lstrip().startswith("#"):
                out[m[1]] = m[2].strip().strip("'\"")
    return out


def load_dotenv() -> None:
    """Copy the file's values into os.environ, without overriding variables set in the shell."""
    for k, v in _read().items():
        if k not in os.environ or k in _from_file:
            os.environ[k] = v
            _from_file.add(k)


def status() -> list[dict]:
    """What the Settings page shows: never the secrets themselves."""
    return [{"name": k, "label": label, "help": help_, "link": link, "secret": k not in PLAIN,
             "value": os.environ.get(k, "") if k in PLAIN else None,
             "set": bool(os.environ.get(k)),
             "from_shell": bool(os.environ.get(k)) and k not in _from_file}
            for k, (label, help_, link) in KEYS.items()]


def save(updates: dict[str, str | None]) -> None:
    """Set (non-empty string) or clear (None/"") known keys in the file and in this process."""
    updates = {k: (v or "").strip() for k, v in updates.items() if k in KEYS}
    for k, v in updates.items():
        if k in PLAIN:
            if re.search(r"['\"\\\n\r]", v) or len(v) > 200:
                raise ValueError(f"{KEYS[k][0]} can't contain quotes or line breaks.")
            if v and not re.fullmatch(r"\S.*\s\S+@\S+\.\S+", v):
                raise ValueError("Enter your name and then your email, e.g. “Jane Doe jane@example.com”.")
        elif re.search(r"[\s'\"\\]", v):
            raise ValueError(f"{KEYS[k][0]} can't contain spaces or quotes.")
    _write(updates)
    for k, v in updates.items():
        if v:
            os.environ[k] = v
            _from_file.add(k)
        elif k in _from_file:
            os.environ.pop(k, None)
            _from_file.discard(k)
    from seasonality.broker import trading212
    trading212._client = None  # rebuilt with the new key on next use


def _write(updates: dict[str, str]) -> None:
    """Set or (empty string) remove these lines of the file, leaving the rest as it is."""
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    kept, done = [], set()
    for line in lines:
        m = _LINE.match(line)
        if m and m[1] in updates:
            if updates[m[1]] and m[1] not in done:
                kept.append(f"{m[1]}={updates[m[1]]}")
            done.add(m[1])
        else:
            kept.append(line)
    kept += [f"{k}={v}" for k, v in updates.items() if v and k not in done]
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(kept) + "\n")
    ENV_FILE.chmod(0o600)   # owner only. On Windows this does nothing; the folder's ACL (the user's profile) applies


# ---------------------------------------------------------------- the news desk's model
_model: tuple[tuple, str] | None = None       # (the file's path and time when read, what it said)


def news_model() -> tuple[str, bool]:
    """(NEWS_MODEL or "", is it set in the shell?). Read from the file whenever that changes, so a model chosen in the
    dashboard also reaches the desktop app, which is another process."""
    global _model
    if os.environ.get("NEWS_MODEL", "").strip() and "NEWS_MODEL" not in _from_file:
        return os.environ["NEWS_MODEL"].strip(), True
    stamp = (ENV_FILE, ENV_FILE.stat().st_mtime_ns if ENV_FILE.exists() else 0)
    if _model is None or _model[0] != stamp:
        _model = (stamp, _read().get("NEWS_MODEL", ""))
    return _model[1], False


def save_news_model(name: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][\w.:/-]{0,199}", name):
        raise ValueError("That isn't a model name.")
    _write({"NEWS_MODEL": name})
