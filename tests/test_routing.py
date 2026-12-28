"""Adaptive routing reads what the evidence points at, and says why."""
import pytest

from app import routing
from app.llm import StubLLM, Usage
from app.pipeline import run_incident
from app.telemetry import TWIN_ID, TelemetryService, ToolError


def calls(report):
    return {c["call"] for r in report["routing"]["rounds"] for c in r["calls"]}


class Triage(StubLLM):
    def __init__(self, area):
        self.area = area

    def complete_json(self, system, user, max_tokens=1500):
        data, usage = super().complete_json(system, user, max_tokens)
        return ({**data, "suspected_area": self.area}, Usage()) if "TRIAGE" in system \
            else (data, usage)


def test_adaptive_is_the_default_and_expands_on_evidence():
    report = run_incident(client=StubLLM())
    rounds = report["routing"]["rounds"]
    assert report["routing"]["scope"] == "adaptive"
    assert {c["call"] for c in rounds[0]["calls"]} == {
        "get_health(payments-api)", "get_metrics(all)"}
    assert len(rounds) > 1
    assert any(c["reason"] == "client retries spiked" for c in rounds[1]["calls"])


def test_adaptive_skips_the_upstream_service_without_a_signal():
    report = run_incident({"service": "payments-api", "incident": TWIN_ID}, client=StubLLM())
    assert {s["call"] for s in report["routing"]["skipped"]} == {
        "get_health(checkout-api)", "get_logs(checkout-api)"}
    assert report["routing"]["calls_made"] == 4


def test_quiet_window_stops_after_the_first_round():
    report = run_incident({"service": "payments-api", "window": ["02:00", "02:05"]},
                          client=StubLLM())
    assert report["routing"]["calls_made"] == 2


def test_adaptive_and_full_publish_the_same_claims_for_the_base_incident():
    adaptive = run_incident(client=StubLLM())
    full = run_incident({"service": "payments-api", "diagnostic_scope": "full"}, client=StubLLM())
    assert adaptive["claims_shipped"] == full["claims_shipped"]


def test_full_scope_reads_everything_in_one_round():
    report = run_incident({"service": "payments-api", "incident": TWIN_ID,
                           "diagnostic_scope": "full"}, client=StubLLM())
    assert report["routing"]["calls_made"] == report["routing"]["calls_available"] == 6
    assert len(report["routing"]["rounds"]) == 1


def test_health_scope_never_reads_logs_or_events():
    report = run_incident({"service": "payments-api", "diagnostic_scope": "health"},
                          client=StubLLM())
    assert calls(report) == {"get_health(payments-api)", "get_health(checkout-api)",
                             "get_metrics(all)"}


@pytest.mark.parametrize("hint, areas", [
    ("db_connection_pool", ["db_connection_pool"]),
    ("Database connection pool saturation", ["db_connection_pool"]),
    ("expired TLS certificate", ["tls_certificate"]),
    ("bad deployment", ["recent_deploy"]),
    ("elevated latency", []),
    ("feedback loop in debt service", []),
])
def test_free_text_hints_map_to_known_areas(hint, areas):
    assert routing.matched_areas(hint) == areas


def test_unknown_hint_fails_open_to_everything():
    report = run_incident(client=Triage("something odd"))
    assert report["routing"]["calls_made"] == 6
    assert report["routing"]["rounds"][0]["calls"][0]["reason"] == "triage named no known area"


@pytest.mark.parametrize("area", ["retry_policy", "tls_certificate", "recent_deploy"])
def test_wrong_hint_still_reaches_the_root_cause(area):
    report = run_incident(client=Triage(area))
    assert "retry_storm_pool_saturation" in [
        c["facts"].get("cause") for c in report["claims_shipped"]]


def test_tool_outage_widens_the_search(monkeypatch):
    def down(self, window=None):
        raise ToolError(500, "down")

    monkeypatch.setattr(TelemetryService, "get_all_metrics", down)
    report = run_incident({"service": "payments-api", "incident": TWIN_ID}, client=StubLLM())
    assert report["routing"]["calls_made"] == 6
    assert "continuing without it" in report["degraded_mode"]
    assert "tls_expiry" in [c["facts"].get("cause") for c in report["claims_shipped"]]
