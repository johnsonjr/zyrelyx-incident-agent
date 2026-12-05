"""Judge-demo surface: one-click run + false-claim injection pages."""
import pytest
from fastapi.testclient import TestClient

from app.demo import FALSE_CLAIMS
from app.llm import StubLLM
from app.pipeline import run_incident
from app.server import app

client = TestClient(app)


def test_home_offers_both_demo_actions():
    page = client.get("/").text
    assert 'action="/demo/run"' in page
    assert 'action="/demo/inject"' in page
    assert "inject a false claim" in page.lower()


def test_demo_run_renders_verified_report():
    resp = client.post("/demo/run")
    assert resp.status_code == 200
    page = resp.text
    assert "Synthetic telemetry" in page
    assert "Shipped" in page and "Rejected" in page
    # the stub draft's planted TLS claim is rejected on the plain run too
    assert "TLS certificate expiring" in page
    assert "no causal evidence of TLS expiry" in page


def test_demo_inject_rejects_every_false_claim_with_reasons():
    resp = client.post("/demo/inject")
    assert resp.status_code == 200
    page = resp.text
    assert "False-claim injection: ON" in page
    for claim in FALSE_CLAIMS:
        assert claim.text in page
    # one readable reason per failure mode
    assert "no causal evidence of TLS expiry" in page
    assert "fabricated citation" in page
    assert "does not support the stated facts" in page
    # the fabricated citation is called out as having no evidence behind it
    assert "no such tool output exists" in page


def test_injected_claims_never_ship_at_pipeline_level():
    r = run_incident(client=StubLLM(), extra_claims=FALSE_CLAIMS)
    shipped_ids = {c["id"] for c in r["claims_shipped"]}
    rejected = {x["claim_id"]: x for x in r["claims_rejected"]}
    assert r["claims_injected"] == len(FALSE_CLAIMS)
    for claim in FALSE_CLAIMS:
        assert claim.id not in shipped_ids
        assert claim.id in rejected
        assert rejected[claim.id]["reason"]
        # rejected entries carry the citations the verifier checked
        assert rejected[claim.id]["citations"] == claim.citations


def test_demo_endpoints_honour_configured_run_token(monkeypatch):
    monkeypatch.setenv("RUN_API_TOKEN", "s3cret")
    assert client.post("/demo/run").status_code == 401
    assert client.post("/demo/inject").status_code == 401
    ok = client.post("/demo/run", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200


def test_no_extra_claims_by_default():
    r = run_incident(client=StubLLM())
    assert r["claims_injected"] == 0
    assert all(x["citations"] is not None for x in r["claims_rejected"])
