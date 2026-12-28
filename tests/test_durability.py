"""Startup, trace storage and run limits under bad or missing configuration."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from app import settings
from app.limits import WINDOW_SECONDS, CapacityError, MemoryRunLimiter, SqliteRunLimiter
from app.llm import StubLLM
from app.pipeline import run_incident
from app.tracing import STORE, TraceStore

PROBE = """
import json
from fastapi.testclient import TestClient
from app.server import app
c = TestClient(app)
run = c.post("/run")
print(json.dumps({"home": c.get("/").status_code, "health": c.get("/health").json(),
                  "run": run.status_code, "traces": len(c.get("/traces").json()["traces"])}))
"""


def boot(**env):
    clean = {k: v for k, v in os.environ.items()
             if k not in {"TRACE_DB_PATH", "MAX_RUNS_PER_MINUTE", "LLM_PROVIDER", "RUN_API_TOKEN"}}
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", PROBE], env={**clean, **env},
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_boots_with_blank_optional_settings(tmp_path):
    result = boot(TRACE_DB_PATH=str(tmp_path / "t.sqlite"), LLM_PROVIDER="", RUN_API_TOKEN="",
                  LLM_MODEL="", MAX_RUNS_PER_MINUTE="", MAX_ACTIVE_RUNS="zero")
    assert (result["home"], result["run"], result["traces"]) == (200, 200, 1)
    assert result["health"]["provider"] == "stub"


def test_unusable_trace_path_degrades_to_memory_instead_of_crashing(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    result = boot(TRACE_DB_PATH=str(blocker / "t.sqlite"))
    assert result["health"]["status"] == "ok"
    assert result["health"]["trace_store"] == result["health"]["run_limit_store"] == "memory"
    assert (result["run"], result["traces"]) == (200, 1)


def test_corrupt_trace_database_degrades_to_memory(tmp_path):
    path = tmp_path / "t.sqlite"
    path.write_bytes(b"this is not a database" * 100)
    assert boot(TRACE_DB_PATH=str(path))["health"]["trace_store"] == "memory"


def test_trace_database_directory_is_created(tmp_path):
    path = tmp_path / "new" / "dir" / "t.sqlite"
    assert boot(TRACE_DB_PATH=str(path))["health"]["trace_store"] == "sqlite"
    assert path.exists()


def test_default_trace_path_is_durable(monkeypatch):
    monkeypatch.delenv("TRACE_DB_PATH")
    assert settings.trace_db_path() == str(settings.ROOT / "data" / "traces.sqlite")
    monkeypatch.setenv("TRACE_DB_PATH", " ")
    assert settings.trace_db_path() == str(settings.ROOT / "data" / "traces.sqlite")
    monkeypatch.setenv("TRACE_DB_PATH", ":memory:")
    assert settings.trace_db_path() is None


def test_trace_survives_losing_the_database_mid_run(tmp_path, monkeypatch):
    store = TraceStore(str(tmp_path / "t.sqlite"))
    monkeypatch.setattr("app.tracing.STORE", store)

    def broken(*_):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(store, "_save", broken)
    monkeypatch.setattr(STORE, "export", store.export)
    report = run_incident(client=StubLLM())
    assert store.get(report["trace_id"])
    assert store.recent()[0][0] == report["trace_id"]


def test_trace_store_keeps_the_newest_fifty(tmp_path, monkeypatch):
    store = TraceStore(str(tmp_path / "t.sqlite"))
    monkeypatch.setattr(STORE, "export", store.export)
    ids = [run_incident(client=StubLLM())["trace_id"] for _ in range(53)]
    assert [tid for tid, _ in store.recent()] == ids[:2:-1]
    assert store.get(ids[0]) is None


def limiters(tmp_path, **limits):
    return [MemoryRunLimiter(**limits), SqliteRunLimiter(str(tmp_path / "l.sqlite"), **limits)]


def test_limiters_bound_rate_and_say_when_to_retry(tmp_path):
    for limiter in limiters(tmp_path, per_minute=2, max_active=5):
        for _ in range(2):
            with limiter.slot():
                pass
        with pytest.raises(CapacityError) as caught, limiter.slot():
            pass
        assert WINDOW_SECONDS - 5 <= caught.value.retry_after <= WINDOW_SECONDS


def test_limiters_bound_concurrency_and_release_after_errors(tmp_path):
    for limiter in limiters(tmp_path, per_minute=50, max_active=1):
        with pytest.raises(ZeroDivisionError), limiter.slot():
            with pytest.raises(CapacityError), limiter.slot():
                pass
            raise ZeroDivisionError
        with limiter.slot():
            pass


def test_sqlite_budget_is_shared_between_instances_and_threads(tmp_path):
    path = str(tmp_path / "l.sqlite")
    workers = [SqliteRunLimiter(path, per_minute=5, max_active=50) for _ in range(4)]
    admitted, refused = [], []

    def hit(limiter):
        for _ in range(4):
            try:
                with limiter.slot():
                    admitted.append(1)
            except CapacityError:
                refused.append(1)

    threads = [threading.Thread(target=hit, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert (len(admitted), len(refused)) == (5, 11)


def test_slot_left_by_a_crashed_process_expires(tmp_path):
    path = str(tmp_path / "l.sqlite")
    limiter = SqliteRunLimiter(path, per_minute=5, max_active=1)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO run_slots VALUES ('dead', ?, 1)", (time.time() - WINDOW_SECONDS - 1,))
    db.close()
    with limiter.slot():
        pass


def test_limiter_still_limits_when_its_database_disappears(tmp_path):
    path = tmp_path / "gone" / "l.sqlite"
    path.parent.mkdir()
    limiter = SqliteRunLimiter(str(path), per_minute=1, max_active=1)
    path.unlink()
    path.parent.rmdir()
    with limiter.slot():
        pass
    with pytest.raises(CapacityError), limiter.slot():
        pass
