import pytest

from app.agents import Claim
from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import run_incident


def test_stub_run_end_to_end():
    r = run_incident(client=StubLLM())
    assert len(r["claims_shipped"]) >= 8
    assert r["claims_rejected"] == []
    assert r["outcome"] == "cause_confirmed"
    assert r["postmortem"].startswith("Supported cause: Retry storm saturating the DB pool.")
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


def test_a_restricted_window_still_rejects_tls():
    claim = Claim("x", "The payments-db certificate expired.", "root_cause", ["logs:payments-api"],
                  {"cause": "tls_expiry"})
    r = run_incident({"service": "payments-api", "window": ["01:50", "02:10"], "diagnostic_scope": "full"},
                     client=StubLLM(), extra_claims=[claim])
    rejected = next(x for x in r["claims_rejected"] if x["claim_id"] == "x")
    assert rejected["reason_code"] == "unsupported_root_cause"
    assert "expires in 29 days" in rejected["reason"]


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_a_run_replays_the_incident_it_was_given_and_tells_no_agent_which(incident):
    prompts = []

    class Listening(StubLLM):
        def complete_json(self, system, user, max_tokens=1500):
            prompts.append(system + user)
            return super().complete_json(system, user, max_tokens)

    r = run_incident(client=Listening(), incident=incident)
    assert r["incident_id"] == INCIDENTS[incident].id and r["outcome"] == "cause_confirmed"
    assert len(prompts) == 2
    for text in (*prompts, str(r["alert"]), str(r["tool_outputs"])):
        assert incident not in text and INCIDENTS[incident].id not in text and INCIDENTS[incident].title not in text


def test_an_unknown_incident_is_refused():
    with pytest.raises(ValueError, match="choose one of INC-001"):
        run_incident(client=StubLLM(), incident="INC-999")
