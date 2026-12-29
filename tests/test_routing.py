"""Adaptive diagnostic routing: the alert picks where to start, the evidence
decides whether to widen, and every choice is recorded."""
import json

import pytest
from fastapi.testclient import TestClient

from app import agents, routing, tracing
from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import run_incident
from app.scenarios import alert_for, incident_for, load_suite
from app.server import app
from app.telemetry import TelemetryService, ToolError
from app.workspace import SCENARIOS

client = TestClient(app)
METRICS, EVENTS = "get_metrics(all)", "get_events(all)"
PAY_HEALTH, SHOP_HEALTH = "get_health(payments-api)", "get_health(checkout-api)"
PAY_LOGS, SHOP_LOGS = "get_logs(payments-api)", "get_logs(checkout-api)"
ALL_TOOLS = {METRICS, EVENTS, PAY_HEALTH, SHOP_HEALTH, PAY_LOGS, SHOP_LOGS}


def _run(alert, **kwargs):
    return run_incident(alert, client=StubLLM(), **kwargs)


def _alert(signal, window=None, service="payments-api", **extra):
    return {"service": service, "signal": signal, **({"window": window} if window else {}), **extra}


def _widened(report):
    return {step["tool"]: step for step in report["routing_decisions"]["follow_up_tools"]}


def _skipped(report):
    return {skip["tool"]: skip for skip in report["routing_decisions"]["skipped_tools"]}


def _found(report):
    """What a report says, whatever order it was drafted in."""
    return {(claim["kind"], *sorted(claim["facts"].items())) for claim in report["claims_shipped"]}


def _says_healthy(finding):
    return finding[0] == "health" and ("status_summary", "healthy_throughout") in finding


# ---------------------------------------------------------------- where to start

@pytest.mark.parametrize("signal, area, initial", [
    ("DB pool exhausted, latency high", "db_connection_pool", [METRICS, PAY_HEALTH]),
    ("db_pool_used=40/40", "db_connection_pool", [METRICS, PAY_HEALTH]),
    ("TLS certificate close to expiry", "certificate", [PAY_LOGS, METRICS]),
    ("clients are retrying in a storm: retry rate high", "retry_policy", [METRICS, SHOP_LOGS]),
    ("errors since the last deployment", "deploy", [EVENTS, METRICS]),
    ("http_5xx_rate above 1%", "request_errors", [METRICS, PAY_LOGS]),
    ("health check failing", "service_health", [PAY_HEALTH, METRICS]),
    ("something looks odd", "unknown", [PAY_HEALTH, METRICS, PAY_LOGS]),
])
def test_different_alerts_start_with_different_tools(signal, area, initial):
    routed = _run(_alert(signal))["routing_decisions"]
    assert routed["mode"] == "adaptive"
    assert routed["suspected_area"] == area
    assert routed["initial_tools"] == initial


@pytest.mark.parametrize("signal", ["a certain restored download", "", "breakdowns unlikely"])
def test_words_inside_other_words_do_not_choose_an_area(signal):
    assert routing.suspected_area(signal) == ("unknown", None)


def test_the_basis_names_the_words_that_matched():
    assert "“DB pool”" in _run(_alert("the DB pool is full"))["routing_decisions"]["basis"]


def test_the_alerted_service_is_checked_first():
    routed = _run(_alert("health check failing", service="checkout-api"))["routing_decisions"]
    assert routed["initial_tools"] == [SHOP_HEALTH, METRICS]


class _Triage(StubLLM):
    def __init__(self, area):
        self.area = area

    def complete_json(self, system, user, max_tokens=1500):
        reply, usage = super().complete_json(system, user, max_tokens)
        return ({**reply, "suspected_area": self.area} if "TRIAGE" in system else reply), usage


@pytest.mark.parametrize("answer, area", [
    ("deploy", "deploy"), ("Possible TLS expiry", "certificate"),
    ("<script>gremlins</script>", "service_health")])
def test_free_text_from_a_model_becomes_a_known_area_or_falls_back_to_the_alert(answer, area):
    report = run_incident(_alert("health check failing"), client=_Triage(answer))
    assert report["routing_decisions"]["suspected_area"] == area


# ---------------------------------------------------------------- widening

def test_each_widening_records_the_evidence_that_caused_it():
    report = _run(_alert("DB pool exhausted"))
    steps = _widened(report)
    assert set(steps) == {EVENTS, PAY_LOGS, SHOP_LOGS, SHOP_HEALTH}
    assert steps[EVENTS]["source"] == "metrics:pool"
    assert steps[EVENTS]["evidence"] == "pool_wait reached 145 at 02:16, over its limit of 0"
    assert steps[PAY_LOGS]["source"] == "metrics:http"
    assert steps[SHOP_LOGS]["evidence"].startswith("retry_attempts_per_min reached 3,920")
    assert _skipped(report) == {}


class _Quiet(TelemetryService):
    """Nothing wrong anywhere, except what a test adds."""
    def __init__(self, health=None, logs=(), events=()):
        super().__init__()
        self.health, self.lines, self.events = health, list(logs), list(events)

    def get_health(self, service, window=None):
        bad = self.health == service
        return f"health:{service}", [{
            "ts": "2026-12-03T02:02:00Z", "service": service, "status": 503 if bad else 200,
            "detail": {"upstream": "timeout"} if bad else {"status": "ok"}}]

    def get_logs(self, service, window=None, **kwargs):
        return f"logs:{service}", [
            {"ts": "2026-12-03T02:02:00Z", "service": service, "level": level, "msg": msg}
            for owner, level, msg in [*self.lines, (service, "INFO", "request completed")]
            if owner == service]

    def get_all_metrics(self, window=None):
        return super().get_all_metrics(("02:00", "02:05"))

    def get_events(self, window=None):
        return "events:deploys", self.events


@pytest.mark.parametrize("signal, telemetry, source, calls, last_check", [
    ("health check failing", {"health": "payments-api"}, "health:payments-api", {PAY_LOGS}, False),
    ("TLS certificate", {"logs": [("payments-api", "WARN", "TLS certificate expired")]},
     "logs:payments-api", {PAY_HEALTH}, False),
    ("TLS certificate", {"logs": [("payments-api", "INFO", "errors since deploy v9")]},
     "logs:payments-api", {EVENTS}, True),
    ("latency", {"logs": [("payments-api", "ERROR", "upstream refused")]},
     "logs:payments-api", {PAY_HEALTH}, False),
    ("bad deploy", {"events": [{"ts": "2026-12-03T02:01:00Z", "service": "checkout-api",
                                "kind": "deploy", "msg": "deploy checkout-api v3"}]},
     "events:deploys", {SHOP_LOGS, SHOP_HEALTH}, True),
])
def test_each_kind_of_evidence_calls_its_own_tools_and_no_others(
        monkeypatch, signal, telemetry, source, calls, last_check):
    monkeypatch.setattr("app.pipeline.TelemetryService", lambda *a, **k: _Quiet(**telemetry))
    steps = _widened(_run(_alert(signal)))
    if last_check:
        assert steps.pop(PAY_HEALTH)["source"] == "alert"
    assert set(steps) == calls
    assert {step["source"] for step in steps.values()} == {source}


@pytest.mark.parametrize("service, health", [("payments-api", PAY_HEALTH), ("checkout-api", SHOP_HEALTH)])
@pytest.mark.parametrize("signal", ["db pool", "TLS", "retry", "deploy", "5xx", "health", "odd"])
def test_nothing_is_called_a_false_alarm_before_the_alerted_service_was_checked(signal, service, health):
    report = _run(_alert(signal, ["02:00", "02:05"], service))
    assert report["outcome"] == "no_incident"
    routed = report["routing_decisions"]
    assert health in routed["initial_tools"] or _widened(report)[health]["evidence"] == (
        f"the alert names {service}, and nothing collected so far looks wrong")


def test_a_tool_that_keeps_failing_widens_to_everything(monkeypatch):
    def broken(self, window=None):
        raise ToolError(500, "metrics backend down")

    monkeypatch.setattr(TelemetryService, "get_all_metrics", broken)
    report = _run(_alert("health check failing", ["02:00", "02:05"]))
    assert _skipped(report) == {}
    assert _widened(report)[EVENTS]["evidence"] == (
        "get_metrics(all) failed, so its evidence is missing")
    assert report["degraded_mode"]


def test_an_empty_window_widens_instead_of_looking_healthy():
    report = _run(_alert("health check failing", ["01:00", "01:20"]))
    assert _skipped(report) == {}
    assert "no health checks in this window" in {s["evidence"] for s in _widened(report).values()}


def test_no_tool_runs_twice(monkeypatch):
    calls = []
    for name in ("get_health", "get_logs", "get_all_metrics", "get_events"):
        real = getattr(TelemetryService, name)

        def spy(self, *args, _real=real, _name=name, **kwargs):
            calls.append((_name, args if _name in ("get_health", "get_logs") else ()))
            return _real(self, *args, **kwargs)

        monkeypatch.setattr(TelemetryService, name, spy)
    _run(_alert("DB pool exhausted"))
    assert len(calls) == len(set(map(str, calls))) == 6


# ---------------------------------------------------------------- skipping

def test_a_false_alarm_stops_after_two_tools_and_says_why():
    report = _run(alert_for(SCENARIOS["s14"])[0])
    routed = report["routing_decisions"]
    assert routed["initial_tools"] == [SHOP_HEALTH, METRICS]
    assert routed["follow_up_tools"] == []
    assert set(_skipped(report)) == {PAY_HEALTH, PAY_LOGS, SHOP_LOGS, EVENTS}
    assert _skipped(report)[SHOP_LOGS]["reason"] == (
        "every checkout-api health check passed; "
        "retry_attempts_per_min stayed within its limit of 100")
    assert routed["outcome"].startswith("Stopped early")
    assert set(report["tool_outputs"]) == {
        "health:checkout-api", "metrics:pool", "metrics:http", "metrics:clients"}
    assert report["outcome"] == "no_incident"
    assert _found(report) == {
        ("health", ("service", "checkout-api"), ("status_summary", "healthy_throughout")),
        *(("within_limit", ("metric", metric)) for metric in agents.ALERT_LIMITS)}


def test_partial_evidence_skips_the_one_source_that_adds_nothing():
    report = _run(alert_for(SCENARIOS["s10"])[0])
    assert set(_skipped(report)) == {PAY_LOGS}
    assert _found(report) == _found(_run({**alert_for(SCENARIOS["s10"])[0], "diagnostic_scope": "full"}))


@pytest.mark.parametrize("sid", [entry["scenario"]["id"] for entry in load_suite("v3")])
def test_every_scenario_finds_what_full_collection_finds(sid):
    """Full collection may add only that a service nobody asked about is healthy."""
    alert, inject, point = alert_for(SCENARIOS[sid])
    options = {"inject": inject, "failure_point": point, "incident": incident_for(SCENARIOS[sid])}
    adaptive, full = _run(alert, **options), _run({**alert, "diagnostic_scope": "full"}, **options)
    assert adaptive["outcome"] == full["outcome"]
    assert _found(adaptive) <= _found(full)
    assert all(_says_healthy(finding) for finding in _found(full) - _found(adaptive))


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
@pytest.mark.parametrize("signal", ["pool", "TLS", "retry", "deploy", "5xx", "health", "odd"])
def test_skipping_never_hides_a_symptom(incident, signal):
    """Whatever the alert says and whenever the window opens, a skipped tool never
    changes the outcome, and if anything is wrong it costs only healthy checks."""
    signal = {"pool": "db pool"}.get(signal, signal)
    for service in routing.KNOWN_SERVICES:
        for start in ("01:50", "02:00", "02:06", "02:11", "02:20"):
            for end in ("02:05", "02:07", "02:10", "02:11", "02:14", "02:30"):
                if start >= end:
                    continue
                alert = _alert(signal, [start, end], service)
                full = _run({**alert, "diagnostic_scope": "full"}, incident=incident)
                adaptive = _run(alert, incident=incident)
                case = (service, start, end)
                if full["outcome"] != "no_incident":
                    assert all(map(_says_healthy, _found(full) - _found(adaptive))), case
                if full["outcome"] != adaptive["outcome"]:
                    # Only because the extra logs talked the stub into the wrong cause.
                    assert adaptive["outcome"] == "cause_confirmed", case
                    assert [r["facts"] for r in full["claims_rejected"]] == [{"cause": "tls_expiry"}], case


def test_a_claim_about_a_skipped_source_is_not_called_made_up():
    claim = agents.Claim(id="x1", kind="health", text="payments-api was healthy",
                         citations=["health:payments-api"],
                         facts={"service": "payments-api", "status_summary": "healthy_throughout"})
    report = _run(alert_for(SCENARIOS["s14"])[0], extra_claims=[claim])
    rejected = next(r for r in report["claims_rejected"] if r["claim_id"] == "x1")
    assert rejected["reason_code"] == "unknown_evidence"
    assert "was not collected in this run" in rejected["reason"]
    assert "p99_ms stayed within its limit of 500" in rejected["reason"]
    assert "fabricated" not in rejected["reason"]


# ---------------------------------------------------------------- explicit scopes

@pytest.mark.parametrize("scope, tools", [
    ("full", ALL_TOOLS), ("health", {PAY_HEALTH, SHOP_HEALTH, METRICS})])
def test_explicit_scopes_run_exactly_their_tools(scope, tools):
    for window in (None, ["02:00", "02:05"]):
        report = _run(_alert("DB pool exhausted", window, diagnostic_scope=scope))
        routed = report["routing_decisions"]
        assert routed["mode"] == scope
        assert set(routed["initial_tools"]) == tools
        assert routed["follow_up_tools"] == []
        assert set(_skipped(report)) == ALL_TOOLS - tools


def test_unknown_scopes_are_still_refused():
    response = client.post("/run", json={"service": "payments-api", "diagnostic_scope": "everything"})
    assert response.status_code == 422
    with pytest.raises(ValueError, match="unknown diagnostic scope"):
        _run(_alert("x", diagnostic_scope="everything"))


def test_an_unknown_service_calls_no_tools():
    routed = _run(_alert("DB pool exhausted", service="search-api"))["routing_decisions"]
    assert routed["initial_tools"] == routed["follow_up_tools"] == routed["skipped_tools"] == []
    assert "none covers this service" in routed["outcome"]


# ---------------------------------------------------------------- trace and UI

def test_the_sqlite_trace_holds_the_same_decisions_as_the_report(tmp_path, monkeypatch):
    path = str(tmp_path / "traces.db")
    monkeypatch.setattr(tracing.STORE, "database", tracing._Store(path).database)
    report = client.post("/run", json=_alert("DB pool exhausted", ["02:00", "02:10"])).json()
    spans = tracing._Store(path).get(report["trace_id"])
    diagnose = next(s for s in spans if s["name"] == "agent.diagnose")
    assert json.loads(diagnose["attributes"]["routing_decisions"]) == report["routing_decisions"]
    phases = [s["attributes"]["routing.phase"] for s in sorted(spans, key=lambda s: s["start_ns"])
              if s["name"].startswith("tool.")]
    assert phases == ["initial"] * 2 + ["follow_up"] * 3


def test_the_workspace_shows_what_started_widened_and_was_skipped():
    page = client.post("/workspace/run", data={"scenario": "s10", "inject": "none"}).text
    routed = page.split("How the agent chose its tools", 1)[1].split("<details", 1)[0]
    started, rest = routed.split("Widened to", 1)
    widened, skipped = rest.split("Skipped", 1)
    assert METRICS in started and PAY_HEALTH in started
    assert "the alert mentions “DB pool”" in started
    assert "pool_wait reached 47 at 02:10, over its limit of 0" in widened
    assert 'href="#evidence-metrics:pool"' in widened
    assert PAY_LOGS in skipped and "error_rate_5xx_pct stayed within its limit of 1" in skipped
    assert "5 tool calls, 1 skipped" in page


def test_hostile_log_text_is_escaped_in_the_routing_panel(monkeypatch):
    hostile = '<img src=x onerror=alert(1)> certificate "quoted"'
    monkeypatch.setattr("app.pipeline.TelemetryService",
                        lambda *a, **k: _Quiet(logs=[("payments-api", "WARN", hostile)]))
    monkeypatch.setitem(SCENARIOS, "s03", {**SCENARIOS["s03"], "input": {
        "service": "payments-api", "summary": "TLS <script>alert(2)</script>"}})
    page = client.post("/workspace/run", data={"scenario": "s03", "inject": "none"}).text
    routed = page.split("How the agent chose its tools", 1)[1].split("<details", 1)[0]
    assert "&lt;img src=x onerror=alert(1)&gt; certificate" in routed
    assert "<img" not in page and "<script>" not in page
