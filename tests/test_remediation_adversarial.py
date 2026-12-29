"""Adversarial regression coverage for the evidence-to-report boundary."""

from app.agents import Claim, verify_all, verify_claim
from app.llm import StubLLM, Usage
from app.pipeline import run_incident
from app.telemetry import TelemetryService


def incident_evidence(window=None):
    telemetry = TelemetryService()
    outputs = telemetry.get_all_metrics(window)
    for tool in (telemetry.get_health, telemetry.get_logs):
        for service in ("payments-api", "checkout-api"):
            output_id, payload = tool(service, window=window)
            outputs[output_id] = payload
    output_id, payload = telemetry.get_events(window)
    outputs[output_id] = payload
    return outputs


def test_replaces_forged_prose_even_when_structured_facts_are_valid():
    claim = Claim(
        "adversarial",
        "The TLS certificate expired and the database lost all records.",
        "deploy",
        ["events:deploys"],
        {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"},
    )

    shipped, rejected = verify_all([claim], incident_evidence())

    assert not rejected
    assert len(shipped) == 1
    assert "checkout-api" in shipped[0].text
    assert "v2.14.0" in shipped[0].text
    assert "02:07:41" in shipped[0].text
    assert "expired" not in shipped[0].text and "lost all records" not in shipped[0].text


def test_rejects_real_but_irrelevant_citation_for_valid_metric_values():
    claim = Claim(
        "adversarial",
        "Active connections rose from 12 to 40.",
        "metric_change",
        ["health:checkout-api"],
        {"metric": "pool_active", "from": 12, "to": 40},
    )

    assert verify_claim(claim, incident_evidence()) is not None


def test_rejects_irrelevant_extra_citation_even_with_relevant_source():
    claim = Claim(
        "adversarial",
        "Active connections rose from 12 to 40.",
        "metric_change",
        ["metrics:pool", "health:checkout-api"],
        {"metric": "pool_active", "from": 12, "to": 40},
    )

    assert verify_claim(claim, incident_evidence()) is not None


def test_rejects_root_cause_that_cites_only_part_of_evidence_chain():
    claim = Claim(
        "adversarial",
        "Retries saturated the pool.",
        "root_cause",
        ["events:deploys", "logs:checkout-api", "metrics:clients"],
        {"cause": "retry_storm_pool_saturation"},
    )

    assert verify_claim(claim, incident_evidence()) is not None


def test_postmortem_cannot_publish_an_unverified_model_statement():
    injected = "The TLS certificate expired and the database lost all records."

    class UntrustedWriter(StubLLM):
        def complete_json(self, system, user, max_tokens=1500):
            if "POSTMORTEM" in system:
                return {"postmortem": injected}, Usage()
            return super().complete_json(system, user, max_tokens)

    result = run_incident(client=UntrustedWriter())

    assert result["claims_shipped"]
    assert injected not in result["postmortem"]
    assert "v2.14.0" in result["postmortem"]
    assert "TLS certificate expiring" not in result["postmortem"]


def test_incomplete_claim_facts_cannot_pass_verification():
    claim = Claim(
        "incomplete",
        "Checkout deployed.",
        "deploy",
        ["events:deploys"],
        {"service": "checkout-api"},
    )

    assert verify_claim(claim, incident_evidence()) is not None


def test_traffic_hypothesis_with_missing_baseline_is_rejected_without_raising():
    claim = Claim(
        "missing-baseline",
        "End-user traffic caused the outage.",
        "root_cause",
        ["metrics:clients", "metrics:http"],
        {"cause": "traffic_surge"},
    )

    reason = verify_claim(claim, incident_evidence(("02:12", "02:18")))
    assert reason.startswith("no causal evidence of a traffic surge (request volume: no reading before 02:08;")


def test_malformed_draft_shape_falls_back_to_the_stub():
    class MalformedDraft(StubLLM):
        def complete_json(self, system, user, max_tokens=1500):
            if "DRAFT" in system:
                return {"claims": 42}, Usage()
            return super().complete_json(system, user, max_tokens)

    result = run_incident(client=MalformedDraft())

    assert result["claims_shipped"]
    assert "fell back" in result["degraded_mode"]


def test_deploy_version_must_match_exactly():
    claim = Claim(
        "version-prefix",
        "Checkout deployed.",
        "deploy",
        ["events:deploys"],
        {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"},
    )
    outputs = incident_evidence()
    outputs["events:deploys"][1]["msg"] = "deploy checkout-api v2.14.01"

    assert verify_claim(claim, outputs) is not None


def test_configuration_value_must_match_exactly():
    claim = Claim(
        "config-prefix",
        "The retry count was configured at 5.",
        "config",
        ["logs:checkout-api"],
        {"service": "checkout-api", "setting": "max_retries", "value": "5"},
    )
    outputs = incident_evidence()
    outputs["logs:checkout-api"][1]["msg"] = "retry_policy max_retries=50 backoff_ms=0"

    assert verify_claim(claim, outputs) is not None


def test_boolean_is_not_a_numeric_measurement():
    claim = Claim(
        "boolean-baseline",
        "The pool wait queue rose.",
        "metric_change",
        ["metrics:pool"],
        {"metric": "pool_wait", "from": False, "to": 145},
    )

    assert verify_claim(claim, incident_evidence()) is not None


def test_root_cause_requires_chronological_evidence():
    claim = Claim(
        "reversed-chain",
        "Retries saturated the pool.",
        "root_cause",
        ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
        {"cause": "retry_storm_pool_saturation"},
    )
    outputs = incident_evidence()
    points = outputs["metrics:pool"]["series"]["pool_active"]
    points[8] = {**points[8], "value": 40}

    assert verify_claim(claim, outputs) is not None


def test_unknown_service_label_does_not_become_report_prose():
    result = run_incident(
        {"service": "unrecognized fixture", "severity": "SEV2"}, client=StubLLM()
    )

    assert result["claims_shipped"] == []
    assert "Insufficient evidence" in result["postmortem"]
    assert "unrecognized fixture" not in result["postmortem"]


def test_postmortem_replays_each_verified_finding_with_its_own_sources():
    result = run_incident(client=StubLLM())

    assert result["claims_shipped"]
    for claim in result["claims_shipped"]:
        cited_sources = ", ".join(claim["citations"])
        assert f"{claim['text']} [{cited_sources}]" in result["postmortem"]
