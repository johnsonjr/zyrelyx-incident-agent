"""SQLite files shared by the trace store and the run limiter.

Files use WAL mode, so a writer never blocks readers, and every connection
waits out short locks instead of failing on them.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path

BUSY_TIMEOUT_MS = 5000


class Database:
    """One SQLite file, or a private in-memory database when path is None."""

    def __init__(self, path: str | None, schema: str):
        self.path = path
        self._lock = threading.Lock()
        self._memory = None
        if path is None:
            self._memory = self._open(":memory:")
        else:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            with self.read() as db:
                (mode,) = db.execute("PRAGMA journal_mode=WAL").fetchone()
            if mode != "wal":
                raise RuntimeError(f"{path} cannot use SQLite WAL mode (got {mode!r}); "
                                   "put it on a local disk")
        with self.write() as db:
            db.execute(schema)

    @staticmethod
    def _open(path: str) -> sqlite3.Connection:
        db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        return db

    @contextmanager
    def read(self):
        if self._memory is not None:
            with self._lock:
                yield self._memory
        else:
            with closing(self._open(self.path)) as db:
                yield db

    @contextmanager
    def write(self):
        """A transaction that takes the write lock first, so checks and updates
        inside it are atomic across threads and processes."""
        with self.read() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db
