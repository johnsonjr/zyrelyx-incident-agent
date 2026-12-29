import pytest

import app.server as server
from app.limits import run_limiters


@pytest.fixture(autouse=True)
def fresh_limiters(monkeypatch):
    """Tests share one app, so each gets its own run count."""
    monkeypatch.setattr(server, "LIMITERS", run_limiters(None))
