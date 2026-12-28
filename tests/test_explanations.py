"""Rejections must explain themselves, and every explanation must be true."""
from dataclasses import replace

import pytest

from app.agents import Claim, verify_claim
from app.llm import StubLLM
from app.pipeline import run_incident
from app.scenarios import DECOYS
from app.telemetry import TWIN_ID
from app.verifier import explain
from eval.breaker import evidence, mutants

DECOY = {c.id: c for c in DECOYS}


@pytest.mark.parametrize("claim", DECOYS, ids=lambda c: c.id)
def test_every_decoy_is_rejected_with_needed_and_found(claim):
    record = explain(claim, evidence())
    assert record["verdict"] == "rejected"
    assert record["code"] != "supported"
    assert record["reason"] and record["expected"] and record["observed"]
    assert record["published_text"] is None


def test_tls_decoy_is_contradicted_by_its_own_citation():
    record = explain(DECOY["inj-tls"], evidence())
    assert record["evidence"][0]["lines"] == [
        "01:52:00 WARN TLS certificate for payments-db expires in 29 days"]
    assert "29 days left" in record["observed"]
    assert record["counterfactual"]["evidence_twin"]


@pytest.mark.parametrize("claim", DECOYS, ids=lambda c: c.id)
def test_suggested_changes_really_pass_the_gate(claim):
    out = evidence()
    counterfactual = explain(claim, out)["counterfactual"]
    if not counterfactual["changes"]:
        assert counterfactual["supported_text"] is None
        return
    changes = {c["field"]: c["to"] for c in counterfactual["changes"]}
    citations = changes.pop("citations", claim.citations)
    corrected = replace(claim, citations=citations, facts={**claim.facts, **changes})
    assert verify_claim(corrected, out) is None


def test_metric_correction_keeps_the_number_that_was_right():
    changes = explain(DECOY["inj-wrongnum"], evidence())["counterfactual"]["changes"]
    assert changes == [{"field": "to", "from": 500, "to": 3920}]


def test_same_tls_claim_ships_only_where_the_certificate_expired():
    assert verify_claim(DECOY["inj-tls"], evidence()) is not None
    assert verify_claim(DECOY["inj-tls"], evidence(TWIN_ID)) is None


@pytest.mark.parametrize("edit", ["no expiry", "no handshake failure", "errors came first"])
def test_tls_cause_needs_the_whole_chain(edit):
    out = evidence(TWIN_ID)
    logs = out["logs:payments-api"]
    if edit == "no expiry":
        logs = [e for e in logs if not e["msg"].endswith("expired") or e["level"] == "ERROR"]
    elif edit == "no handshake failure":
        logs = [e for e in logs if e["level"] != "ERROR"]
    else:
        logs = logs + [{"ts": "2026-12-03T02:10:00Z", "service": "payments-api",
                        "level": "ERROR", "msg": "connection reset by peer"}]
    assert verify_claim(DECOY["inj-tls"], {**out, "logs:payments-api": logs}) is not None


def test_twin_run_publishes_tls_and_drops_the_retry_storm():
    report = run_incident({"service": "payments-api", "incident": TWIN_ID}, client=StubLLM())
    causes = [c["facts"]["cause"] for c in report["claims_shipped"] if c["kind"] == "root_cause"]
    assert causes == ["tls_expiry"]
    assert "Renew the expired certificate" in report["postmortem"]
    assert "Restore retry backoff" not in report["postmortem"]


def test_unread_source_is_not_called_fabricated():
    out = evidence()
    del out["logs:checkout-api"]
    record = explain(DECOY["inj-badcfg"], out)
    assert record["code"] == "uncollected_citation"
    assert record["evidence"] == [{"citation": "logs:checkout-api", "found": False, "lines": []}]


def test_no_single_edit_of_a_supported_claim_survives():
    out = evidence()
    claim = Claim("m", "pool", "metric_change", ["metrics:pool"],
                  {"metric": "pool_active", "from": 12, "to": 40})
    assert verify_claim(claim, out) is None
    assert [change for change, m in mutants(claim) if verify_claim(m, out) is None] == []


@pytest.mark.parametrize("facts", [
    {}, {"cause": ["tls_expiry"]}, {"cause": {"a": 1}}, {"metric": 5, "from": float("nan"), "to": 1},
    {"service": None, "setting": [], "value": 0},
])
@pytest.mark.parametrize("kind", ["root_cause", "metric_change", "config", "health", "deploy",
                                  "log_pattern", "nonsense"])
def test_explain_survives_hostile_facts(kind, facts):
    citations = ["logs:payments-api", "metrics:pool", "health:payments-api", "events:deploys"]
    record = explain(Claim("x", "t", kind, citations, facts), evidence())
    assert record["verdict"] == "rejected"
