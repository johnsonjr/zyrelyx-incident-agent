"""Environment settings. Unset, blank and invalid values all fall back to a
safe default, because Compose passes unset variables through as blanks and a
bad optional value must not stop the server from starting."""
from __future__ import annotations

import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_LOG = logging.getLogger(__name__)


def text(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def positive_int(name: str, default: int) -> int:
    raw = text(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        _LOG.warning("%s must be a positive integer, using %d", name, default)
        return default
    return value


def provider() -> str:
    return text("LLM_PROVIDER", "stub").lower()


def trace_db_path() -> str | None:
    """SQLite path for traces and run limits. None keeps both in memory."""
    path = text("TRACE_DB_PATH", str(ROOT / "data" / "traces.sqlite"))
    return None if path == ":memory:" else path
