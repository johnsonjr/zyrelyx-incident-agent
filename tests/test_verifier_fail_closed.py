"""Malformed claims and evidence are rejected on the record, never raised."""
import json

import pytest

from app import agents
from app.agents import Claim
from app.llm import StubLLM, Usage
from app.pipeline import run_incident
from app.telemetry import TelemetryService

FACTS = {"metric": "pool_active", "from": 12, "to": 40}
OUT = TelemetryService().get_all_metrics()


def _reject(claim, outputs=OUT):
    shipped, rejected = agents.verify_all([claim], outputs)
    assert shipped == []
    assert len(rejected) == 1
    record = rejected[0]
    assert record["reason_code"] in agents.REJECTION_CODES
    assert record["reason"]
    json.dumps(record, allow_nan=False).encode("utf-8")
    return record


@pytest.mark.parametrize("citations, code", [
    (None, "missing_citations"),
    ([], "missing_citations"),
    ("metrics:pool", "malformed_citations"),
    ({"metrics:pool": 1}, "malformed_citations"),
    (0, "malformed_citations"),
    ([None], "malformed_citations"),
    ([["metrics:pool"]], "malformed_citations"),
    ([float("nan")], "malformed_citations"),
    (["metrics:pool", 7], "malformed_citations"),
    (["  "], "malformed_citations"),
    (["x" * 81], "malformed_citations"),
    ([f"metrics:{i}" for i in range(9)], "malformed_citations"),
    (["metrics:pool", "metrics:pool"], "duplicate_citation"),
    (["metrics:pool-backup"], "unknown_evidence"),
    (["metrics:pool", "metrics:nope"], "unknown_evidence"),
    (["\ud800"], "unknown_evidence"),
])
def test_bad_citations_are_rejected_with_a_code(citations, code):
    record = _reject(Claim("x", "Pool saturated.", "metric_change", citations, FACTS))
    assert record["reason_code"] == code
    assert all(isinstance(cid, str) for cid in record["citations"])


@pytest.mark.parametrize("text, kind, facts, code", [
    (None, "metric_change", FACTS, "invalid_claim"),
    ("x" * 1001, "metric_change", FACTS, "invalid_claim"),
    ("Pool.", ["metric_change"], FACTS, "invalid_claim"),
    ("Pool.", "metric_change", None, "invalid_claim"),
    ("Pool.", "astrology", FACTS, "invalid_facts"),
    ("Pool.", "metric_change", {**FACTS, "metric": ["pool_active"]}, "invalid_facts"),
    ("Pool.", "metric_change", {**FACTS, "metric": "p99_ms"}, "citation_mismatch"),
    ("Pool.", "metric_change", {**FACTS, "to": 400}, "unsupported_facts"),
    ("Pool.", "root_cause", {"cause": "db_crash"}, "unsupported_root_cause"),
])
def test_other_bad_fields_are_rejected_with_a_code(text, kind, facts, code):
    record = _reject(Claim("x", text, kind, ["metrics:pool"], facts))
    assert record["reason_code"] == code
    assert len(record["text"]) <= 1000


@pytest.mark.parametrize("payload", [None, [], {}, {"service": "payments-api", "series": None}])
def test_malformed_evidence_is_rejected_not_raised(payload):
    claim = Claim("x", "Pool saturated.", "metric_change", ["metrics:pool"], FACTS)
    assert _reject(claim, {"metrics:pool": payload})["reason_code"] == "unusable_evidence"


def test_one_malformed_claim_does_not_discard_the_rest_of_the_draft():
    class PartlyMalformed(StubLLM):
        def complete_json(self, system, user, max_tokens=1500):
            if "DRAFT" not in system:
                return super().complete_json(system, user, max_tokens)
            deploy = {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"}
            return {"claims": [
                {"text": "null", "kind": "deploy", "citations": None, "facts": deploy},
                {"text": "absent", "kind": "deploy", "facts": deploy},
                {"text": "good", "kind": "deploy", "citations": ["events:deploys"], "facts": deploy},
            ]}, Usage()

    result = run_incident(client=PartlyMalformed())

    assert result["degraded_mode"] is None
    assert [c["id"] for c in result["claims_shipped"]] == ["c3"]
    assert [(r["claim_id"], r["reason_code"]) for r in result["claims_rejected"]] == [
        ("c1", "missing_citations"), ("c2", "missing_citations")]


def test_unknown_service_rejects_injected_claims_on_the_record():
    claim = Claim("x", "Pool saturated.", "metric_change", ["metrics:pool"], FACTS)
    result = run_incident({"service": "billing-svc"}, client=StubLLM(), extra_claims=[claim])
    assert result["claims_shipped"] == []
    assert result["tool_outputs"] == {}
    assert result["claims_injected"] == 1
    assert result["claims_rejected"][0]["reason_code"] == "unknown_evidence"


def test_rejected_facts_are_bounded_and_json_safe():
    facts = {"metric": "x" * 500, "from": float("nan"), "to": 10 ** 400, "nested": {"a": [1]},
             7: None, "flag": True, "bad\ud800": "\ud800", "ok": 3.5, "ninth": 1}
    record = _reject(Claim("x", "Pool.", "metric_change", ["metrics:pool"], facts))
    assert record["facts"] == {
        "metric": "x" * 160, "from": "(number out of range)", "to": "(number out of range)",
        "nested": "(dict)", "(int)": None, "flag": True, "bad?": "?", "ok": 3.5}


@pytest.mark.parametrize("facts", [None, [], "metric=pool_active"])
def test_facts_that_are_not_an_object_are_recorded_as_empty(facts):
    assert _reject(Claim("x", "Pool.", "metric_change", ["metrics:pool"], facts))["facts"] == {}
