"""Incident pipeline: alert -> triage -> routed diagnostics -> draft ->
verify -> verified report. Tool calls go through a retry/backoff wrapper:
transient HTTP 429/500 failures are absorbed, and anything that was absorbed
or fell back is declared in the report's degraded_mode note.
"""
from __future__ import annotations

import math
import time
from concurrent.futures import Future, TimeoutError
from threading import BoundedSemaphore, Thread

from opentelemetry import trace
from opentelemetry.context import Context

from . import agents, routing
from .llm import LLMError, StubLLM, Usage, get_client
from .telemetry import INCIDENTS, SCENARIO_ID, TelemetryService, ToolError
from .tracing import ROOT_SPAN, TRACER
from .verifier import Claim, explain

BASE_ALERT = {
    "service": "payments-api",
    "severity": "SEV1",
    "signal": "5xx rate on /charge above 10% for 5 minutes",
    "source": "synthetic-alertmanager",
}

KNOWN_SERVICES = tuple(routing.DEPENDENCIES)
_PROVIDER_SLOTS = BoundedSemaphore(2)
DEFAULT_DEADLINE_SECONDS = 20.0


def _provider_step(client, fn, deadline):
    if type(client) is StubLLM:
        return fn(client)
    remaining = min(8.0, deadline - time.monotonic())
    if remaining <= 0 or not _PROVIDER_SLOTS.acquire(blocking=False):
        raise LLMError("provider capacity or deadline exhausted")
    result = Future()

    def invoke():
        try:
            result.set_result(fn(client))
        except Exception as e:
            result.set_exception(e)
        finally:
            _PROVIDER_SLOTS.release()

    try:
        Thread(target=invoke, daemon=True).start()
    except RuntimeError:
        _PROVIDER_SLOTS.release()
        raise
    try:
        return result.result(timeout=max(0, min(remaining, deadline - time.monotonic())))
    except TimeoutError as e:
        raise LLMError("provider step exceeded its time budget") from e


def _call_tool(name: str, fn, notes: list[str], deadline: float, max_attempts: int = 3):
    """Run a tool call with retry + backoff. Returns (result, ok)."""
    span = trace.get_current_span()
    last_err = None
    for attempt in range(1, max_attempts + 1):
        if time.monotonic() >= deadline:
            notes.append(f"tool {name} skipped or interrupted by the incident deadline")
            return None, False
        span.set_attribute("tool.attempts", attempt)
        try:
            result = fn()
            if attempt > 1:
                notes.append(f"tool {name} failed {attempt - 1}x and was "
                             f"absorbed by retry (attempt {attempt} succeeded)")
            return result, True
        except ToolError as e:
            last_err = e
            span.add_event("tool.failed", {"attempt": attempt, "http.status_code": e.status})
            if attempt < max_attempts:
                time.sleep(min(0.05 * (2 ** attempt), max(0, deadline - time.monotonic())))
    notes.append(f"tool {name} failed after {max_attempts} attempts "
                 f"(HTTP {last_err.status}); continuing without it")
    return None, False


def _invoke(telemetry: TelemetryService, call: routing.Call, window) -> dict:
    """Run one tool and return its outputs keyed by output id."""
    tool, target = call
    if tool == "get_metrics":
        return telemetry.get_all_metrics(window)
    if tool == "get_events":
        return dict([telemetry.get_events(window)])
    if tool == "get_health":
        return dict([telemetry.get_health(target, window)])
    return dict([telemetry.get_logs(target, window=window)])


def _diagnose(telemetry, service, window, hint, scope, notes, deadline) -> tuple[dict, dict]:
    """Collect evidence in rounds. Returns (tool outputs, routing record)."""
    outputs: dict = {}
    rounds: list[dict] = []
    done: set[routing.Call] = set()
    failed: set[routing.Call] = set()
    pending = routing.first_round(scope, hint, service)
    while pending:
        made = []
        for call, reason in pending.items():
            name = routing.label(call)
            with TRACER.start_as_current_span(f"tool.{call[0]}") as span:
                span.set_attribute("tool.name", call[0])
                span.set_attribute("tool.target", call[1])
                span.set_attribute("routing.round", len(rounds) + 1)
                span.set_attribute("routing.reason", reason)
                result, ok = _call_tool(
                    name, lambda call=call: _invoke(telemetry, call, window), notes, deadline)
                span.set_attribute("tool.ok", ok)
                if ok:
                    outputs.update(result)
                    span.set_attribute("tool.output_ids", list(result))
                else:
                    failed.add(call)
            done.add(call)
            made.append({"call": name, "reason": reason, "ok": ok})
        rounds.append({"round": len(rounds) + 1, "calls": made})
        pending = (routing.follow_up(outputs, service, done, failed)
                   if scope == "adaptive" else {})
    available = routing.all_calls(service)
    return outputs, {
        "scope": scope, "triage_areas": routing.matched_areas(hint), "rounds": rounds,
        "skipped": [{"call": routing.label(c), "reason": routing.skip_reason(scope)}
                    for c in available if c not in done],
        "calls_made": len(done), "calls_available": len(available),
    }


def _llm_step(client, fn, notes: list[str], step: str, deadline: float):
    """Run an LLM step; on provider failure, fall back to the stub for that
    step and declare it in the degraded-mode notes."""
    try:
        return _provider_step(client, fn, deadline), client
    except LLMError as e:
        notes.append(f"LLM provider {client.name} failed during {step} "
                     f"({e}); fell back to the deterministic stub from {step} onward")
        stub = StubLLM()
        return fn(stub), stub


def run_incident(alert: dict | None = None, *, client=None,
                 inject: bool = False, failure_point: str | None = None,
                 extra_claims: list[Claim] | None = None,
                 deadline_seconds: float = DEFAULT_DEADLINE_SECONDS) -> dict:
    """Run one incident. `extra_claims` are added to the draft before
    verification, so planted claims pass through the same gate."""
    started = time.monotonic()
    if not math.isfinite(deadline_seconds) or deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive and finite")
    deadline = started + deadline_seconds
    alert = dict(alert or BASE_ALERT)
    scope = alert.get("diagnostic_scope", routing.DEFAULT_SCOPE)
    if not isinstance(scope, str) or scope not in routing.SCOPES:
        raise ValueError("unknown diagnostic scope")
    incident = alert.get("incident", SCENARIO_ID)
    if not isinstance(incident, str) or incident not in INCIDENTS:
        raise ValueError("unknown incident fixture")
    window = alert.get("window")
    if isinstance(window, list):
        window = tuple(window)
    if "raw" in alert:  # raw log-line alert: extract the service if named
        raw = str(alert["raw"])
        alert["service"] = next((s for s in KNOWN_SERVICES if s in raw), "payments-api")
    client = client or get_client()
    planted = list(extra_claims or [])
    usage = Usage()
    notes: list[str] = []

    # An empty context makes each incident its own trace, not a child of the request.
    with TRACER.start_as_current_span(ROOT_SPAN, context=Context()) as root:
        root.set_attribute("incident.id", incident)
        root.set_attribute("scenario.id", incident)
        root.set_attribute("synthetic", True)
        root.set_attribute("diagnostic.scope", scope)

        service = alert.get("service", "payments-api")
        tool_outputs: dict = {}
        claims: list[Claim] = []
        if not isinstance(service, str) or service not in KNOWN_SERVICES:
            triage = {"severity": alert.get("severity", "SEV3"), "service": service,
                      "summary": "Unknown service. No telemetry exists for it.",
                      "suspected_area": "unknown"}
            route = {"scope": scope, "triage_areas": [], "rounds": [], "skipped": [],
                     "calls_made": 0, "calls_available": 0}
            planted = []
            notes.append("insufficient evidence for the named service")
        else:
            with TRACER.start_as_current_span("agent.triage") as span:
                (triage, u), client = _llm_step(
                    client, lambda c: agents.triage(c, alert), notes, "triage", deadline)
                usage.add(u)
                span.set_attribute("agent.name", "triage")
                span.set_attribute("llm.model", client.model)

            with TRACER.start_as_current_span("agent.diagnose") as span:
                telemetry = TelemetryService(inject=inject, failure_point=failure_point,
                                             incident=incident)
                tool_outputs, route = _diagnose(
                    telemetry, service, window, triage["suspected_area"], scope, notes, deadline)
                span.set_attribute("agent.name", "diagnose")
                span.set_attribute("routing.rounds", len(route["rounds"]))
                span.set_attribute("routing.calls_made", route["calls_made"])
                span.set_attribute("routing.calls_available", route["calls_available"])

            with TRACER.start_as_current_span("agent.draft") as span:
                (claims, u), client = _llm_step(
                    client, lambda c: agents.draft(c, alert, tool_outputs),
                    notes, "draft", deadline)
                usage.add(u)
                claims = claims + planted
                span.set_attribute("agent.name", "draft")
                span.set_attribute("llm.model", client.model)
                span.set_attribute("draft.claims_total", len(claims))
                span.set_attribute("draft.claims_planted", len(planted))

        with TRACER.start_as_current_span("agent.verify") as span:
            shipped, rejected = agents.verify_all(claims, tool_outputs)
            planted_ids = {c.id for c in planted}
            verification = [{**explain(c, tool_outputs), "planted": c.id in planted_ids}
                            for c in claims]
            span.set_attribute("agent.name", "verify")
            span.set_attribute("verify.claims_total", len(claims))
            span.set_attribute("verify.claims_rejected", len(rejected))
            for r in rejected:
                span.add_event("claim.rejected", {
                    "claim_id": r["claim_id"], "code": r["code"], "reason": r["reason"]})

        with TRACER.start_as_current_span("agent.report") as span:
            timeline = agents.build_timeline(shipped)
            if claims:
                postmortem = agents.postmortem(shipped)
            else:
                postmortem = ("Insufficient evidence: no telemetry is "
                              "collected for the named service.")
            span.set_attribute("agent.name", "report")
            span.set_attribute("report.claims_shipped", len(shipped))

        root.set_attribute("llm.provider", client.name)
        root.set_attribute("report.claims_shipped", len(shipped))
        root.set_attribute("report.claims_rejected", len(rejected))
        root.set_attribute("run.degraded", bool(notes))
        if notes:
            root.set_attribute("run.degraded_notes", notes)

        return {
            "incident_id": incident, "synthetic": True,
            "trace_id": format(root.get_span_context().trace_id, "032x"),
            "provider": client.name, "model": client.model,
            "alert": alert, "triage": triage, "routing": route,
            "timeline": timeline,
            "claims_shipped": [{"id": c.id, "text": c.text, "kind": c.kind,
                                "citations": c.citations, "facts": c.facts} for c in shipped],
            "claims_rejected": rejected,
            "claims_planted": len(planted),
            "verification": verification,
            "postmortem": postmortem,
            "degraded_mode": "; ".join(notes) if notes else None,
            "usage": {"prompt_tokens": usage.prompt_tokens,
                      "completion_tokens": usage.completion_tokens,
                      "cost_usd": round(usage.cost_usd, 6)},
            "wall_seconds": round(time.monotonic() - started, 3),
        }
