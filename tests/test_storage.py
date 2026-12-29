"""Durable traces and run limits: WAL, locks, restarts, 429s and concurrency."""
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.server as server
from app import limits, storage, tracing
from app.limits import LimitReached, run_limiters

client = TestClient(server.app)
FORM = {"scenario": "s01", "inject": "preset"}


@pytest.fixture
def traces_db(tmp_path, monkeypatch):
    """Point the app's trace store at a database file."""
    path = str(tmp_path / "traces.db")
    monkeypatch.setattr(tracing.STORE, "database", tracing._Store(path).database)
    monkeypatch.setattr(tracing.STORE, "traces", {})
    return path


@pytest.fixture
def limits_db(tmp_path, monkeypatch):
    path = str(tmp_path / "rate_limits.db")
    monkeypatch.setattr(server, "LIMITERS", run_limiters(path))
    return path


@contextmanager
def _locked(path):
    with closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False)) as db:
        db.execute("BEGIN EXCLUSIVE")
        yield db


def _mode(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("PRAGMA journal_mode").fetchone()[0]


def _wait_for(check):
    deadline = time.monotonic() + 5
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


# ---------------------------------------------------------------- SQLite files


def test_both_files_use_wal_and_wait_for_locks(traces_db, limits_db):
    assert _mode(traces_db) == _mode(limits_db) == "wal"
    assert storage.BUSY_TIMEOUT_MS == 5000
    with tracing.STORE.database.read() as db:
        assert db.execute("PRAGMA busy_timeout").fetchone() == (5000,)


def test_missing_parent_directories_are_created(tmp_path):
    path = tmp_path / "a" / "b" / "traces.db"
    tracing._Store(str(path))
    assert path.exists()


def test_database_written_before_wal_keeps_its_traces(tmp_path):
    path = str(tmp_path / "old.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE incident_traces "
                   "(trace_id TEXT PRIMARY KEY, completed_ns INTEGER, spans TEXT)")
        db.execute("INSERT INTO incident_traces VALUES ('old', 1, '[]')")
    assert _mode(path) == "delete"
    assert tracing._Store(path).get("old") == [] and _mode(path) == "wal"


def test_startup_fails_when_wal_is_unavailable(monkeypatch, tmp_path):
    real = storage.Database._open
    monkeypatch.setattr(storage.Database, "_open", staticmethod(lambda path: real(":memory:")))
    with pytest.raises(RuntimeError, match="WAL"):
        storage.Database(str(tmp_path / "x.db"), "SELECT 1")


# ---------------------------------------------------------------- traces under a lock


def test_short_lock_delays_the_save_but_loses_nothing(traces_db):
    with _locked(traces_db) as holder:
        release = threading.Timer(0.4, holder.rollback)
        release.start()
        started = time.monotonic()
        response = client.post("/workspace/run", data=FORM)
        release.join()
    assert response.status_code == 200 and time.monotonic() - started >= 0.3
    assert tracing.STORE.traces == {}
    (saved,) = tracing._Store(traces_db).recent()
    assert f"/traces/{saved[0]}" in response.text


def test_long_lock_keeps_the_trace_readable_and_saves_it_later(traces_db, monkeypatch, caplog):
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_MS", 20)
    monkeypatch.setattr(tracing, "_RETRY_S", 0.05)
    with _locked(traces_db):
        response = client.post("/workspace/run", data=FORM)
        assert response.status_code == 200
        assert "agent.verify" in response.text and "could not be loaded" not in response.text
        (listed,) = client.get("/traces").json()["traces"]
        assert client.get(f"/traces/{listed['trace_id']}").status_code == 200
        assert "Could not save 1 incident trace(s)" in caplog.text
    _wait_for(lambda: not tracing.STORE.traces)
    assert [tid for tid, _ in tracing._Store(traces_db).recent()] == [listed["trace_id"]]


def test_unsaved_traces_are_written_at_shutdown(traces_db, monkeypatch):
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_MS", 20)
    monkeypatch.setattr(tracing.STORE, "_retry_later", lambda: None)
    with TestClient(server.app) as running:
        with _locked(traces_db):
            trace_id = running.post("/run").json()["trace_id"]
        assert tracing._Store(traces_db).get(trace_id) is None
    assert tracing._Store(traces_db).get(trace_id)


def test_unreadable_trace_storage_is_a_503_and_never_breaks_a_run(traces_db, monkeypatch):
    def fail(*_):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(tracing.STORE, "get", fail)
    monkeypatch.setattr(tracing.STORE, "recent", fail)
    for path in ("/traces", "/traces/x"):
        response = client.get(path)
        assert response.status_code == 503 and response.headers["retry-after"] == "5"
        assert "disk" not in response.text
    page = client.post("/workspace/run", data=FORM)
    assert page.status_code == 200 and "could not be loaded" in page.text


@pytest.mark.parametrize("durable", [True, False])
def test_other_requests_do_not_push_out_traces(durable, traces_db, monkeypatch):
    if not durable:
        monkeypatch.setattr(tracing.STORE, "database", None)
    trace_id = client.post("/run").json()["trace_id"]
    for _ in range(tracing._MAX_TRACES + 5):
        client.get("/health")
    assert client.get(f"/traces/{trace_id}").status_code == 200
    assert tracing.STORE.open == {}


@pytest.mark.parametrize("durable", [True, False])
def test_only_the_newest_traces_are_kept(durable, traces_db, monkeypatch):
    if not durable:
        monkeypatch.setattr(tracing.STORE, "database", None)
    monkeypatch.setattr(tracing, "_MAX_TRACES", 3)
    ids = [client.post("/run").json()["trace_id"] for _ in range(5)]
    assert [t["trace_id"] for t in client.get("/traces").json()["traces"]] == ids[:1:-1]


# ---------------------------------------------------------------- run limits


def test_limits_are_generous_for_the_stub_and_tight_for_live_runs():
    assert limits.LIMITS == {"stub": {"per_minute": 120, "active": 4},
                             "live": {"per_minute": 15, "active": 2}}


def test_judges_clicking_through_every_scenario_are_not_limited(limits_db):
    for judge in range(4):
        for sid in server.SCENARIOS:
            response = client.post("/workspace/run", data={**FORM, "scenario": sid},
                                   headers={"x-forwarded-for": f"198.51.100.{judge}"})
            assert response.status_code == 200


@pytest.mark.parametrize("path, data", [
    ("/run", None), ("/demo/run", None), ("/demo/inject", None), ("/workspace/run", FORM)])
def test_limit_survives_a_restart_on_every_route(path, data, limits_db, monkeypatch):
    monkeypatch.setattr(server.LIMITERS["stub"], "per_minute", 2)
    assert [client.post("/run").status_code for _ in range(2)] == [200, 200]

    restarted = run_limiters(limits_db)
    monkeypatch.setattr(restarted["stub"], "per_minute", 2)
    monkeypatch.setattr(server, "LIMITERS", restarted)
    response = client.post(path, data=data)
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert f"Try again in {response.headers['retry-after']} seconds" in response.text


def test_limit_survives_a_real_process_exit(limits_db):
    subprocess.run([sys.executable, "-c", """
import sys
from app.limits import run_limiters
with run_limiters(sys.argv[1])["live"].slot():
    sys.stdout.flush()
    import os; os._exit(0)
""", limits_db], check=True, timeout=20, cwd=Path(__file__).parent.parent)
    limiter = run_limiters(limits_db)["live"]
    for _ in range(limiter.per_minute - 1):
        with limiter.slot():
            pass
    with pytest.raises(LimitReached), limiter.slot():
        pass


def test_retry_after_is_when_the_oldest_run_leaves_the_window(limits_db, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])
    limiter = run_limiters(limits_db)["live"]
    for _ in range(limiter.per_minute):
        with limiter.slot():
            pass
    now[0] = 1042.5
    with pytest.raises(LimitReached) as refused, limiter.slot():
        pass
    assert refused.value.retry_after == 18
    now[0] += refused.value.retry_after
    with limiter.slot():
        pass


def test_clock_set_back_does_not_block_runs(limits_db, monkeypatch):
    now = [100_000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])
    limiter = run_limiters(limits_db)["live"]
    for _ in range(limiter.per_minute):
        with limiter.slot():
            pass
    now[0] -= 3600
    with limiter.slot():
        pass


def test_processes_sharing_a_file_cannot_exceed_the_limit(limits_db):
    pair = [run_limiters(limits_db)["stub"] for _ in range(2)]
    for limiter in pair:
        limiter.per_minute, limiter.active = 10, 100
    results = []

    def start(limiter):
        try:
            with limiter.slot():
                results.append("ran")
        except LimitReached:
            results.append("refused")
    threads = [threading.Thread(target=start, args=(pair[i % 2],)) for i in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (results.count("ran"), results.count("refused")) == (10, 20)


def test_live_runs_have_their_own_count(limits_db):
    limiters = run_limiters(limits_db)
    limiters["stub"].per_minute = 1
    with limiters["stub"].slot():
        pass
    with pytest.raises(LimitReached), limiters["stub"].slot():
        pass
    with limiters["live"].slot():
        pass


def test_concurrency_cap_refuses_then_recovers(limits_db, monkeypatch):
    release, running = threading.Event(), threading.Semaphore(0)
    real = server.run_incident

    def slow(*args, **kwargs):
        running.release()
        assert release.wait(10)
        return real(*args, **kwargs)
    monkeypatch.setattr(server, "run_incident", slow)
    cap, statuses = limits.LIMITS["stub"]["active"], []
    threads = [threading.Thread(target=lambda: statuses.append(client.post("/run").status_code))
               for _ in range(cap)]
    try:
        for thread in threads:
            thread.start()
        for _ in threads:
            assert running.acquire(timeout=10)
        refused = client.post("/workspace/run", data=FORM)
        assert refused.status_code == 429 and refused.headers["retry-after"] == "2"
        assert "Other runs are still in progress" in refused.text
        assert client.get("/health").status_code == 200
    finally:
        release.set()
        for thread in threads:
            thread.join(10)
    assert statuses == [200] * cap
    assert client.post("/run").status_code == 200
    with closing(sqlite3.connect(limits_db)) as db:  # the refused run was not counted
        assert db.execute("SELECT COUNT(*) FROM run_starts").fetchone() == (cap + 1,)


def test_failed_runs_give_their_slot_back(limits_db, monkeypatch):
    def explode(*_, **__):
        raise server.LLMError("down")
    monkeypatch.setattr(server, "run_incident", explode)
    for _ in range(limits.LIMITS["stub"]["active"] + 1):
        assert client.post("/run").status_code == 503


def test_no_run_starts_when_the_limit_cannot_be_checked(limits_db, monkeypatch, caplog):
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_MS", 20)
    monkeypatch.setattr(server, "run_incident", lambda *_, **__: pytest.fail("a run started"))
    with _locked(limits_db):
        for path, data in (("/run", None), ("/workspace/run", FORM)):
            response = client.post(path, data=data)
            assert response.status_code == 503 and response.headers["retry-after"] == "5"
            assert "run limit could not be checked" in response.text
    assert "Run refused" in caplog.text
    assert server.LIMITERS["stub"]._running == 0


@pytest.mark.parametrize("env, expected", [
    ({}, None),
    ({"TRACE_DB_PATH": "/data/traces.db"}, "/data/rate_limits.db"),
    ({"TRACE_DB_PATH": "/data/traces.db", "RATE_LIMIT_DB_PATH": "/tmp/r.db"}, "/tmp/r.db"),
    ({"RATE_LIMIT_DB_PATH": "/tmp/r.db"}, "/tmp/r.db"),
])
def test_rate_limit_file_defaults_to_beside_the_traces(env, expected, monkeypatch):
    for name in ("TRACE_DB_PATH", "RATE_LIMIT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert limits.database_path() == expected
