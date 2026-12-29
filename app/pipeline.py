"""Incident pipeline: alert -> triage -> routed tool calls (routing.py) ->
draft -> verify -> verified report. Tool calls go through a retry/backoff wrapper
(Bolt B2): transient HTTP 429/500 failures are absorbed; anything that had
to be absorbed or fall back is declared in the report's degraded_mode note.
"""
from __future__ import annotations

import json
import math
import time
from concurrent.futures import Future, TimeoutError
from threading import BoundedSemaphore, Thread

from . import agents
from .counterfactual import counterfactual
from .incidents import DEFAULT_INCIDENT, INCIDENTS
from .llm import LLMError, StubLLM, Usage, get_client
from .routing import KNOWN_SERVICES, SCOPES, Router, no_telemetry, start_area
from .telemetry import TelemetryService, ToolError
from .tracing import TRACER

BASE_ALERT = {
    "service": "payments-api",
    "severity": "SEV1",
    "signal": "5xx rate on /charge above 10% for 5 minutes",
    "source": "synthetic-alertmanager",
}

_PROVIDER_SLOTS = BoundedSemaphore(2)
DEFAULT_DEADLINE_SECONDS = 20.0


def _provider_step(client, fn, deadline):
    if type(client) is StubLLM:
        return fn(client)
    remaining = min(client.timeout, deadline - time.monotonic())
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
    last_err = None
    for attempt in range(1, max_attempts + 1):
        if time.monotonic() >= deadline:
            notes.append(f"tool {name} skipped or interrupted by the incident deadline")
            return None, False
        try:
            result = fn()
            if attempt > 1:
                notes.append(f"tool {name} failed {attempt - 1}x and was "
                             f"absorbed by retry (attempt {attempt} succeeded)")
            return result, True
        except ToolError as e:
            last_err = e
            if attempt < max_attempts:
                time.sleep(min(0.05 * (2 ** attempt), max(0, deadline - time.monotonic())))
    notes.append(f"tool {name} failed after {max_attempts} attempts "
                 f"(HTTP {last_err.status}); continuing without it")
    return None, False


def _llm_step(client, fn, notes: list[str], step: str, deadline: float, usage: Usage):
    """Run an LLM step. If the provider fails, the stub takes over from that step
    on, and the degraded-mode notes say so. A failed call still counts towards
    `usage` when the provider charged for it."""
    try:
        result, spent = _provider_step(client, fn, deadline)
        usage.add(spent)
        return result, client
    except LLMError as e:
        if e.usage:
            usage.add(e.usage)
        notes.append(f"LLM provider {client.name} failed during {step} ({e}); fell back to the "
                     f"deterministic stub for {'triage and draft' if step == 'triage' else step}")
        stub = StubLLM()
        return fn(stub)[0], stub


def run_incident(alert: dict | None = None, *, client=None,
                 inject: bool = False, failure_point: str | None = None,
                 extra_claims: list | None = None, incident: str = DEFAULT_INCIDENT,
                 deadline_seconds: float = DEFAULT_DEADLINE_SECONDS) -> dict:
    """Investigate one alert. `incident` picks the telemetry to replay. It is not
    part of the alert, so nothing the agents read says which one it is."""
    started = time.monotonic()
    if not math.isfinite(deadline_seconds) or deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive and finite")
    deadline = started + deadline_seconds
    alert = dict(alert or BASE_ALERT)
    scope = alert.get("diagnostic_scope", "adaptive")
    if not isinstance(scope, str) or scope not in SCOPES:
        raise ValueError("unknown diagnostic scope")
    if incident not in INCIDENTS:
        raise ValueError(f"unknown incident; choose one of {', '.join(INCIDENTS)}")
    incident_id = INCIDENTS[incident].id
    window = alert.get("window")
    if isinstance(window, list):
        window = tuple(window)
    if "raw" in alert:  # raw log-line alert: extract the service if named
        raw = str(alert["raw"])
        alert["service"] = next((s for s in KNOWN_SERVICES if s in raw),
                                 "payments-api")
    client = client or get_client()
    usage = Usage()
    notes: list[str] = []
    telemetry = TelemetryService(inject=inject, failure_point=failure_point, incident=incident)
    stages: list[dict] = []

    def record(stage: str, stage_started: float, **counts):
        stages.append({"name": stage, "status": "done",
                       "duration_ms": round((time.perf_counter() - stage_started) * 1000, 3), **counts})

    with TRACER.start_as_current_span("incident.run") as root:
        root.set_attribute("incident.id", incident_id)
        root.set_attribute("scenario.id", incident_id)
        root.set_attribute("synthetic", True)
        root.set_attribute("diagnostic.scope", scope)
        trace_id = format(root.get_span_context().trace_id, "032x")

        service = alert.get("service", "payments-api")
        if not isinstance(service, str) or service not in KNOWN_SERVICES:
            root.set_attribute("report.claims_shipped", 0)
            routing = no_telemetry(scope)
            root.set_attribute("routing_decisions", json.dumps(routing))
            for skipped in ("triage", "collect", "draft"):
                stages.append({"name": skipped, "status": "skipped", "duration_ms": 0.0})
            tick = time.perf_counter()
            _, rejected = agents.verify_all(extra_claims or [], {})
            for r in rejected:
                r["counterfactual"] = counterfactual(r, {}, routing, window)
            record("verify", tick, accepted=0, rejected=len(rejected))
            record("report", time.perf_counter(), shipped=0)
            note = "insufficient evidence for the named service"
            return {
                "incident_id": incident_id, "synthetic": True, "outcome": "insufficient_evidence",
                "provider": client.name, "model": client.model,
                "alert": alert,
                "triage": {"severity": alert.get("severity", "SEV3"),
                           "service": service,
                           "summary": "Unknown service — no telemetry exists for it.",
                           "suspected_area": "unknown"},
                "timeline": [], "claims_shipped": [], "claims_rejected": rejected,
                "claims_injected": len(rejected), "tool_outputs": {},
                "postmortem": ("Insufficient evidence: no telemetry is "
                               "collected for the named service."),
                "degraded_mode": note, "degraded_notes": [note],
                "routing_decisions": routing,
                "trace_id": trace_id, "stages": stages,
                "usage": vars(usage),
                "wall_seconds": round(time.monotonic() - started, 3),
            }

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.triage") as span:
            triage, client = _llm_step(
                client, lambda c: agents.triage(c, alert), notes, "triage", deadline, usage)
            span.set_attribute("agent.name", "triage")
            span.set_attribute("llm.model", client.model)

        record("triage", tick)

        tool_outputs: dict = {}
        tick = time.perf_counter()
        router = Router(service, scope, *start_area(triage["suspected_area"], alert))

        def call(tool, phase: str) -> bool:
            with TRACER.start_as_current_span(f"tool.{tool.name}") as span:
                span.set_attribute("tool.name", tool.name)
                span.set_attribute("tool.target", tool.target)
                span.set_attribute("routing.phase", phase)
                fetch = {
                    "get_health": lambda: [telemetry.get_health(tool.target, window)],
                    "get_logs": lambda: [telemetry.get_logs(tool.target, window=window)],
                    "get_metrics": lambda: telemetry.get_all_metrics(window).items(),
                    "get_events": lambda: [telemetry.get_events(window)],
                }[tool.name]
                result, ok = _call_tool(str(tool), fetch, notes, deadline)
                if ok:
                    collected = dict(result)
                    tool_outputs.update(collected)
                    span.set_attribute("tool.output_ids", list(collected))
                return ok

        with TRACER.start_as_current_span("agent.diagnose") as span:
            router.run(call, tool_outputs)
            routing = router.decisions()
            span.set_attribute("routing_decisions", json.dumps(routing))

        record("collect", tick, tool_calls=len(routing["initial_tools"]) + len(routing["follow_up_tools"]),
               outputs=len(tool_outputs), skipped=len(routing["skipped_tools"]))

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.draft") as span:
            claims, client = _llm_step(
                client, lambda c: agents.draft(c, alert, triage, tool_outputs),
                notes, "draft", deadline, usage)
            if extra_claims:
                claims = [*claims, *extra_claims]
                span.set_attribute("draft.injected_claims", len(extra_claims))
            span.set_attribute("agent.name", "draft")
            span.set_attribute("llm.model", client.model)
            span.set_attribute("draft.claims_total", len(claims))

        injected = len(extra_claims) if extra_claims else 0
        record("draft", tick, drafted=len(claims) - injected, injected=injected)

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.verify") as span:
            shipped, rejected = agents.verify_all(claims, tool_outputs, {
                oid: skip["reason"] for skip in routing["skipped_tools"] for oid in skip["outputs"]})
            span.set_attribute("agent.name", "verify")
            span.set_attribute("verify.claims_total", len(claims))
            span.set_attribute("verify.claims_rejected", len(rejected))
            for r in rejected:
                r["counterfactual"] = counterfactual(r, tool_outputs, routing, window)
                span.add_event("claim.rejected", {
                    "claim_id": r["claim_id"], "reason_code": r["reason_code"],
                    "reason": r["reason"], "counterfactual": r["counterfactual"]["condition"]})

        record("verify", tick, accepted=len(shipped), rejected=len(rejected))

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.report") as span:
            timeline = agents.build_timeline(shipped)
            outcome = agents.conclude(shipped, tool_outputs, service)
            pm = agents.postmortem(shipped, outcome)
            span.set_attribute("report.claims_shipped", len(shipped))
            root.set_attribute("report.outcome", outcome)
            root.set_attribute("report.claims_shipped", len(shipped))
        record("report", tick, shipped=len(shipped))

        return {
            "incident_id": incident_id, "synthetic": True, "outcome": outcome,
            "provider": client.name, "model": client.model,
            "alert": alert, "triage": triage,
            "timeline": timeline,
            "claims_shipped": [{"id": c.id, "text": c.text, "kind": c.kind,
                                "citations": c.citations, "facts": c.facts} for c in shipped],
            "claims_rejected": rejected,
            "claims_injected": injected,
            "tool_outputs": tool_outputs,
            "postmortem": pm,
            "degraded_mode": "; ".join(notes) if notes else None, "degraded_notes": notes,
            "routing_decisions": routing,
            "trace_id": trace_id, "stages": stages,
            "usage": {"prompt_tokens": usage.prompt_tokens,
                      "completion_tokens": usage.completion_tokens,
                      "cost_usd": round(usage.cost_usd, 6)},
            "wall_seconds": round(time.monotonic() - started, 3),
        }
