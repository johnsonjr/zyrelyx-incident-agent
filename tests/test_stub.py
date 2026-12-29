"""The stub drafts from the prompt it was given, and plants nothing."""
import json

import pytest

from app import agents, stub
from app.agents import FACT_FIELDS
from app.causes import RETRY_STORM, RULES
from app.demo import FALSE_CLAIMS
from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import BASE_ALERT, run_incident
from app.telemetry import collect_all

TRUE_CAUSE = {"INC-001": RETRY_STORM, "INC-002": "tls_expiry", "INC-003": "db_crash", "INC-004": "traffic_surge"}


class Recorder(StubLLM):
    """Keeps the prompts a model would have been sent."""

    def __init__(self):
        self.prompts = []

    def complete_json(self, system, user, max_tokens=1500):
        self.prompts.append(user)
        return super().complete_json(system, user, max_tokens)


def _draft(outputs, area="database_pool"):
    recorder = Recorder()
    agents.draft(recorder, BASE_ALERT, {"severity": "SEV1", "suspected_area": area}, outputs)
    return recorder.prompts[0], stub.draft(recorder.prompts[0])["claims"]


def _causes(claims):
    return [claim["facts"]["cause"] for claim in claims if claim["kind"] == "root_cause"]


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_it_drafts_the_cause_its_evidence_shows_and_every_claim_ships(incident):
    outputs = collect_all(incident)
    _, claims = _draft(outputs)
    assert _causes(claims) == [TRUE_CAUSE[incident]]
    for claim in claims:
        checked = agents.Claim("x", claim["text"], claim["kind"], claim["citations"], claim["facts"])
        assert agents.verify_claim(checked, outputs) is None, claim


def test_four_incidents_get_four_different_drafts():
    drafts = {incident: json.dumps(_draft(collect_all(incident))[1]) for incident in INCIDENTS}
    assert len(set(drafts.values())) == 4


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_a_healthy_window_gets_a_short_all_clear_and_no_cause(incident):
    outputs = collect_all(incident, ("02:00", "02:05"))
    _, claims = _draft(outputs)
    assert not _causes(claims) and len(claims) <= 8
    assert {c["facts"]["metric"] for c in claims if c["kind"] == "within_limit"} == set(agents.ALERT_LIMITS)
    report = run_incident({**BASE_ALERT, "window": ["02:00", "02:05"]}, client=StubLLM(), incident=incident)
    assert report["outcome"] == "no_incident" and not report["claims_rejected"]
    assert "No incident" in report["postmortem"]


def test_the_same_prompt_always_gets_the_same_draft():
    prompt, claims = _draft(collect_all("INC-002"))
    assert all(json.dumps(stub.draft(prompt)["claims"]) == json.dumps(claims) for _ in range(3))
    assert stub.triage(BASE_ALERT) == stub.triage(dict(BASE_ALERT))


@pytest.mark.parametrize("missing", sorted(collect_all()))
def test_it_never_cites_evidence_it_was_not_given(missing):
    for incident in INCIDENTS:
        outputs = {cid: output for cid, output in collect_all(incident).items() if cid != missing}
        for claim in _draft(outputs)[1]:
            assert set(claim["citations"]) <= set(outputs)
            assert set(claim["facts"]) == set(FACT_FIELDS[claim["kind"]])


def test_what_it_writes_follows_the_values_in_the_evidence():
    outputs = collect_all("INC-001")
    for line in outputs["logs:checkout-api"]:
        line["msg"] = line["msg"].replace("backoff_ms=0", "backoff_ms=75")
    for point in outputs["metrics:http"]["series"]["p99_ms"]:
        point["value"] *= 2
    claims = _draft(outputs)[1]
    assert {"service": "checkout-api", "setting": "backoff_ms", "value": "75"} in [c["facts"] for c in claims]
    assert {"metric": "p99_ms", "from": 360, "to": 9600} in [c["facts"] for c in claims]


def test_nothing_to_read_means_nothing_to_say():
    assert _draft({})[1] == []
    assert _draft({"logs:payments-api": [], "health:payments-api": []})[1] == []


def test_a_misleading_alert_can_make_it_blame_the_wrong_cause():
    """The stub goes by first impressions, so the verifier has something to catch."""
    outputs = collect_all("INC-001")
    claims = _draft(outputs, area="certificate")[1]
    assert _causes(claims) == ["tls_expiry"]
    cause = agents.Claim("x", "-", "root_cause", sorted(RULES["tls_expiry"].sources), {"cause": "tls_expiry"})
    assert agents.verify_claim(cause, outputs).startswith("no causal evidence of TLS expiry")


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
@pytest.mark.parametrize("window", [None, ["02:00", "02:05"], ["02:00", "02:10"], ["02:12", "02:30"]])
def test_it_plants_nothing(incident, window):
    """Whatever it is given, the only claim of its own that can be rejected is a
    cause it guessed. The planted claims come from the demo, when asked for."""
    alert = {**BASE_ALERT, **({"window": window} if window else {})}
    report = run_incident(alert, client=StubLLM(), incident=incident)
    assert report["claims_injected"] == 0
    assert {claim["kind"] for claim in report["claims_rejected"]} <= {"root_cause"}
    planted = {claim.text for claim in FALSE_CLAIMS}
    assert not planted & {claim["text"] for claim in report["claims_shipped"] + report["claims_rejected"]}


def test_a_model_is_sent_exactly_what_the_stub_is_sent():
    recorder = Recorder()
    report = run_incident(client=recorder, incident="INC-002")
    triage, draft = recorder.prompts
    assert stub.triage(json.loads(triage))["suspected_area"] == report["triage"]["suspected_area"]
    drafted = [claim["text"] for claim in stub.draft(draft)["claims"]]
    plain = run_incident(client=StubLLM(), incident="INC-002")
    assert len(drafted) == len(plain["claims_shipped"]) + len(plain["claims_rejected"])
    assert "INC-" not in triage + draft
