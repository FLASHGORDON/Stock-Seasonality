import os

import pytest

from seasonality.config import settings as ST
from seasonality.web import app as web


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(ST, "ENV_FILE", path)
    monkeypatch.setattr(ST, "_from_file", set())
    for k in ST.KEYS:
        monkeypatch.delenv(k, raising=False)
    yield path
    for k in ST.KEYS:
        os.environ.pop(k, None)


def test_save_keeps_other_lines_and_updates_in_place(env_file):
    env_file.write_text("# my notes\nOTHER=1\nexport FRED_API_KEY='old'\n")
    ST.load_dotenv()
    assert os.environ["FRED_API_KEY"] == "old"
    ST.save({"FRED_API_KEY": "new", "T212_API_KEY": "abc", "NOT_A_KEY": "x"})
    assert env_file.read_text() == "# my notes\nOTHER=1\nFRED_API_KEY=new\nT212_API_KEY=abc\n"
    assert os.environ["FRED_API_KEY"] == "new" and "NOT_A_KEY" not in os.environ
    if os.name == "posix":   # Windows has no permission bits (stat says 0o666); the user's profile ACL covers it there
        assert oct(env_file.stat().st_mode & 0o777) == "0o600"


def test_clear_removes_key(env_file):
    ST.save({"ANTHROPIC_API_KEY": "sk-1"})
    ST.save({"ANTHROPIC_API_KEY": ""})
    assert "ANTHROPIC_API_KEY" not in env_file.read_text()
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_shell_variable_wins_and_is_reported(env_file, monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "from-shell")
    env_file.write_text("FRED_API_KEY=from-file\n")
    ST.load_dotenv()
    assert os.environ["FRED_API_KEY"] == "from-shell"
    fred = next(k for k in ST.status() if k["name"] == "FRED_API_KEY")
    assert fred["set"] and fred["from_shell"]


def test_rejects_quotes_and_spaces(env_file):
    with pytest.raises(ValueError):
        ST.save({"FRED_API_KEY": "a b"})


def test_settings_api_never_returns_secrets_and_is_local_only(env_file):
    c = web.app.test_client()
    r = c.post("/api/settings", json={"T212_API_KEY": "secret123"}, base_url="http://127.0.0.1:8060")
    assert r.status_code == 200 and "secret123" not in r.get_data(as_text=True)
    assert c.get("/api/settings", base_url="http://127.0.0.1:8060").status_code == 200
    # From another device on the LAN, or a rebound hostname: refused.
    assert c.get("/api/settings", environ_base={"REMOTE_ADDR": "192.168.1.20"},
                 base_url="http://192.168.1.5:8050").status_code == 403
    assert c.get("/api/settings", base_url="http://evil.example:8060").status_code == 403
    assert c.post("/api/settings", data="T212_API_KEY=x", base_url="http://127.0.0.1:8060").status_code == 415
