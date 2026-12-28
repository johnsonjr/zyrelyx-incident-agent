"""Rate and concurrency limits for incident runs.

SqliteRunLimiter keeps its counters in the trace database, so every worker
process on one node shares a single budget and a restart does not reset it.
MemoryRunLimiter covers one process. To enforce one budget across nodes,
implement the same `slot()` contract on a shared store such as Redis.
"""
from __future__ import annotations

import logging
import math
import sqlite3
import time
import uuid
from collections import deque
from contextlib import closing, contextmanager
from threading import Lock

WINDOW_SECONDS = 60
_LOG = logging.getLogger(__name__)


class CapacityError(Exception):
    def __init__(self, retry_after: float):
        super().__init__("incident run capacity reached")
        self.retry_after = max(1, math.ceil(retry_after))


class MemoryRunLimiter:
    kind = "memory"

    def __init__(self, per_minute: int, max_active: int):
        self.per_minute, self.max_active = per_minute, max_active
        self._starts: deque[float] = deque()
        self._active = 0
        self._lock = Lock()

    @contextmanager
    def slot(self):
        with self._lock:
            now = time.monotonic()
            while self._starts and self._starts[0] <= now - WINDOW_SECONDS:
                self._starts.popleft()
            if self._active >= self.max_active:
                raise CapacityError(1)
            if len(self._starts) >= self.per_minute:
                raise CapacityError(self._starts[0] + WINDOW_SECONDS - now)
            self._starts.append(now)
            self._active += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1


class SqliteRunLimiter:
    kind = "sqlite"

    def __init__(self, path: str, per_minute: int, max_active: int):
        self.path, self.per_minute, self.max_active = path, per_minute, max_active
        self._fallback = MemoryRunLimiter(per_minute, max_active)
        with closing(self._connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS run_slots ("
                       "id TEXT PRIMARY KEY, started REAL NOT NULL, active INTEGER NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=2, isolation_level=None)

    def _acquire(self) -> str:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            # Runs finish well inside the window, so an older active row was
            # left by a crashed process. Future rows mean the clock moved back.
            db.execute("DELETE FROM run_slots WHERE started <= ? OR started > ?",
                       (now - WINDOW_SECONDS, now + 5))
            starts, active, oldest = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(active), 0), MIN(started) FROM run_slots").fetchone()
            if active >= self.max_active or starts >= self.per_minute:
                db.execute("COMMIT")
                raise CapacityError(1 if active >= self.max_active
                                    else oldest + WINDOW_SECONDS - now)
            slot_id = uuid.uuid4().hex
            db.execute("INSERT INTO run_slots VALUES (?, ?, 1)", (slot_id, now))
            db.execute("COMMIT")
            return slot_id

    def _release(self, slot_id: str):
        try:
            with closing(self._connect()) as db:
                db.execute("UPDATE run_slots SET active = 0 WHERE id = ?", (slot_id,))
        except sqlite3.Error:
            _LOG.exception("Run slot was not released and will expire on its own")

    @contextmanager
    def slot(self):
        try:
            slot_id = self._acquire()
        except sqlite3.Error:
            _LOG.exception("Run limit store unavailable, limiting this process only")
            with self._fallback.slot():
                yield
            return
        try:
            yield
        finally:
            self._release(slot_id)


def build_limiter(path: str | None, per_minute: int, max_active: int):
    if path:
        try:
            return SqliteRunLimiter(path, per_minute, max_active)
        except sqlite3.Error:
            _LOG.exception("Run limit store unavailable, limiting this process only")
    return MemoryRunLimiter(per_minute, max_active)
