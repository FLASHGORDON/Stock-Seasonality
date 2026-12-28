"""Tests never touch the filings stored on this computer, and never ask SEC."""
import pytest

from seasonality.filings import runner, store


@pytest.fixture(autouse=True)
def _own_filings(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PATH", tmp_path / "filings.db")
    monkeypatch.setattr(runner, "_library", None)
