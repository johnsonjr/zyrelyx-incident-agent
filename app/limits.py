"""Limits on incident runs.

Starts per minute are kept in SQLite, so a restart does not reset them.
Concurrent runs are counted in memory: they end with the process, and a stored
count would leave slots taken after a crash.
"""
from __future__ import annotations

import math
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .storage import Database

WINDOW_S = 60
# Stub runs are free and take milliseconds, so several judges can click around
# at once. Live runs cost money, so they keep a tighter limit of their own.
LIMITS = {"stub": {"per_minute": 120, "active": 4}, "live": {"per_minute": 15, "active": 2}}


class LimitReached(Exception):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class RunLimiter:
    def __init__(self, database: Database, pool: str, per_minute: int, active: int):
        self.pool, self.per_minute, self.active = pool, per_minute, active
        self._database = database
        self._lock = threading.Lock()
        self._running = 0

    @contextmanager
    def slot(self):
        """Hold one run slot. Raises LimitReached if there is none, and
        sqlite3.Error if the count cannot be checked; neither starts a run."""
        with self._lock:
            if self._running >= self.active:
                raise LimitReached("Other runs are still in progress. Try again in a few seconds.", 2)
            self._running += 1
        try:
            self._count_start()
            yield
        finally:
            with self._lock:
                self._running -= 1

    def _count_start(self):
        with self._database.write() as db:
            now = time.time()
            # Starts from the future mean the clock was set back; keeping them
            # could block runs for far longer than a minute.
            db.execute("DELETE FROM run_starts WHERE started_at <= ? OR started_at > ?",
                       (now - WINDOW_S, now))
            count, oldest = db.execute(
                "SELECT COUNT(*), MIN(started_at) FROM run_starts WHERE pool = ?",
                (self.pool,)).fetchone()
            if count < self.per_minute:
                db.execute("INSERT INTO run_starts VALUES (?, ?)", (self.pool, now))
                return
        wait = max(1, math.ceil(oldest + WINDOW_S - now))
        raise LimitReached(f"Too many runs in the last minute. Try again in {wait} seconds.", wait)


def database_path() -> str | None:
    """RATE_LIMIT_DB_PATH, or a file beside the trace database. A separate file
    keeps a lock on the traces from holding up the limiter."""
    traces = os.environ.get("TRACE_DB_PATH")
    return (os.environ.get("RATE_LIMIT_DB_PATH")
            or (str(Path(traces).with_name("rate_limits.db")) if traces else None))


def run_limiters(path: str | None) -> dict[str, RunLimiter]:
    database = Database(path, "CREATE TABLE IF NOT EXISTS run_starts "
                              "(pool TEXT NOT NULL, started_at REAL NOT NULL)")
    return {pool: RunLimiter(database, pool, **limit) for pool, limit in LIMITS.items()}
