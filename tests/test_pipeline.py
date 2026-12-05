from app.llm import StubLLM
from app.pipeline import run_incident


def test_stub_run_end_to_end():
    r = run_incident(client=StubLLM())
    assert len(r["claims_shipped"]) >= 8
    rejected_texts = " ".join(x["text"] for x in r["claims_rejected"])
    assert "TLS certificate expiring" in rejected_texts
    assert r["degraded_mode"] is None
    # every shipped claim cites at least one tool output
    assert all(c["citations"] for c in r["claims_shipped"])


def test_injected_failures_absorbed_with_degraded_note():
    r = run_incident(client=StubLLM(), inject=True)
    assert len(r["claims_shipped"]) >= 8
    assert r["degraded_mode"] is not None
    assert "absorbed by retry" in r["degraded_mode"]


def test_unknown_service_graceful():
    r = run_incident({"service": "billing-svc", "severity": "SEV2"},
                     client=StubLLM())
    assert r["claims_shipped"] == []
    assert "Insufficient evidence" in r["postmortem"]


def test_window_restriction_still_rejects_tls():
    r = run_incident({"service": "payments-api", "window": ["02:00", "02:10"]},
                     client=StubLLM())
    rejected_texts = " ".join(x["text"] for x in r["claims_rejected"])
    assert "TLS certificate expiring" in rejected_texts
