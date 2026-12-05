"""Local provider and deadline regression coverage without paid inference."""

import json
import os
import subprocess
import sys
from http.client import IncompleteRead
from threading import Event
from time import monotonic

from app import llm
from app.llm import OpenRouterLLM, StubLLM
from app.pipeline import run_incident


def test_truncated_http_provider_body_uses_stub_fallback(monkeypatch):
    class TruncatedBody:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, count=-1):
            raise IncompleteRead(b'{"choices": [')

    monkeypatch.setenv("OPENROUTER_API_KEY", "offline-test-value")
    monkeypatch.setattr(llm.urllib.request, "urlopen", lambda *args, **kwargs: TruncatedBody())

    result = run_incident(client=OpenRouterLLM())

    assert result["provider"] == "stub"
    assert result["claims_shipped"]
    assert "fell back" in result["degraded_mode"]


def test_nonresponding_provider_does_not_block_incident_return():
    release = Event()
    entered = Event()

    class BlockedProvider(StubLLM):
        def complete_json(self, system, user, max_tokens=1500):
            entered.set()
            if not release.wait(3):
                raise AssertionError("test provider was left blocked")
            return super().complete_json(system, user, max_tokens)

    start = monotonic()
    try:
        result = run_incident(client=BlockedProvider(), deadline_seconds=0.15)
        assert entered.is_set()
        assert monotonic() - start < 1.0
        assert "time budget" in result["degraded_mode"]
        assert "Insufficient evidence" in result["postmortem"]
    finally:
        release.set()


def test_completed_incident_trace_survives_process_restart(tmp_path):
    env = {**os.environ, "TRACE_DB_PATH": str(tmp_path / "traces.sqlite")}
    writer = """
from app.llm import StubLLM
from app.pipeline import run_incident
from app.tracing import list_traces

run_incident(client=StubLLM())
print(list_traces()[0]["trace_id"])
"""
    trace_id = subprocess.run(
        [sys.executable, "-c", writer], env=env, capture_output=True, text=True,
        check=True, timeout=10,
    ).stdout.strip()
    reader = """
import json
import sys
from app.tracing import get_trace

print(json.dumps(get_trace(sys.argv[1])))
"""
    output = subprocess.run(
        [sys.executable, "-c", reader, trace_id], env=env, capture_output=True, text=True,
        check=True, timeout=10,
    ).stdout
    persisted = json.loads(output)
    assert persisted["trace_id"] == trace_id
    assert {"incident.run", "agent.verify", "agent.report"} <= {
        span["name"] for span in persisted["spans"]
    }
