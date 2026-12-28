"""Incident pipeline: alert -> triage -> diagnostic tool calls -> draft ->
verify -> verified report. Tool calls go through a retry/backoff wrapper
(Bolt B2): transient HTTP 429/500 failures are absorbed; anything that had
to be absorbed or fall back is declared in the report's degraded_mode note.
"""
from __future__ import annotations

import math
import time
from concurrent.futures import Future, TimeoutError
from threading import BoundedSemaphore, Thread

from . import agents
from .llm import LLMError, StubLLM, Usage, get_client
from .telemetry import SCENARIO_ID, TelemetryService, ToolError
from .tracing import TRACER

BASE_ALERT = {
    "service": "payments-api",
    "severity": "SEV1",
    "signal": "5xx rate on /charge above 10% for 5 minutes",
    "source": "synthetic-alertmanager",
}

DEPENDENCIES = {"payments-api": ("checkout-api",), "checkout-api": ("payments-api",)}
KNOWN_SERVICES = tuple(DEPENDENCIES)
DIAGNOSTIC_SCOPES = {
    "full": frozenset({"health", "logs", "metrics", "events"}),
    "health": frozenset({"health", "metrics"}),
}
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


def _diagnostic_calls(telemetry, service, window, suspected_area, scope):
    services = (service, *DEPENDENCIES[service])
    groups = {
        "health": [("get_health", svc, lambda svc=svc: telemetry.get_health(svc, window))
                   for svc in services],
        "logs": [("get_logs", svc, lambda svc=svc: telemetry.get_logs(svc, window=window))
                 for svc in services],
        "metrics": [("get_metrics", "all", lambda: telemetry.get_all_metrics(window))],
        "events": [("get_events", "all", lambda: telemetry.get_events(window))],
    }
    priorities = {
        "db_connection_pool": ("health", "metrics", "logs", "events"),
        "retry_policy": ("events", "logs", "metrics", "health"),
    }
    for group in priorities.get(suspected_area, ("health", "logs", "metrics", "events")):
        if group in DIAGNOSTIC_SCOPES[scope]:
            yield from groups[group]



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


def _llm_step(client, fn, notes: list[str], step: str, deadline: float):
    """Run an LLM step; on provider failure, fall back to the stub for that
    step and declare it in the degraded-mode notes."""
    try:
        return _provider_step(client, fn, deadline), client
    except LLMError as e:
        notes.append(f"LLM provider {client.name} failed during {step} "
                     f"({e}); fell back to the deterministic stub for {step}")
        stub = StubLLM()
        return fn(stub), stub


def run_incident(alert: dict | None = None, *, client=None,
                 inject: bool = False, failure_point: str | None = None,
                 extra_claims: list | None = None,
                 deadline_seconds: float = DEFAULT_DEADLINE_SECONDS) -> dict:
    started = time.monotonic()
    if not math.isfinite(deadline_seconds) or deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive and finite")
    deadline = started + deadline_seconds
    alert = dict(alert or BASE_ALERT)
    scope = alert.get("diagnostic_scope", "full")
    if not isinstance(scope, str) or scope not in DIAGNOSTIC_SCOPES:
        raise ValueError("unknown diagnostic scope")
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
    telemetry = TelemetryService(inject=inject, failure_point=failure_point)
    stages: list[dict] = []

    def record(stage: str, stage_started: float, **counts):
        stages.append({"name": stage, "status": "done",
                       "duration_ms": round((time.perf_counter() - stage_started) * 1000, 3), **counts})

    with TRACER.start_as_current_span("incident.run") as root:
        root.set_attribute("incident.id", SCENARIO_ID)
        root.set_attribute("scenario.id", SCENARIO_ID)
        root.set_attribute("synthetic", True)
        root.set_attribute("diagnostic.scope", scope)
        trace_id = format(root.get_span_context().trace_id, "032x")

        service = alert.get("service", "payments-api")
        if not isinstance(service, str) or service not in KNOWN_SERVICES:
            root.set_attribute("report.claims_shipped", 0)
            for skipped in ("triage", "collect", "draft"):
                stages.append({"name": skipped, "status": "skipped", "duration_ms": 0.0})
            tick = time.perf_counter()
            _, rejected = agents.verify_all(extra_claims or [], {})
            record("verify", tick, accepted=0, rejected=len(rejected))
            record("report", time.perf_counter(), shipped=0)
            note = "insufficient evidence for the named service"
            return {
                "incident_id": SCENARIO_ID, "synthetic": True,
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
                "trace_id": trace_id, "stages": stages,
                "usage": vars(usage),
                "wall_seconds": round(time.monotonic() - started, 3),
            }

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.triage") as span:
            (triage, u), client = _llm_step(
                client, lambda c: agents.triage(c, alert), notes, "triage", deadline)
            usage.add(u)
            span.set_attribute("agent.name", "triage")
            span.set_attribute("llm.model", client.model)

        record("triage", tick)

        tool_outputs: dict = {}
        tick, tool_calls = time.perf_counter(), 0
        with TRACER.start_as_current_span("agent.diagnose"):
            calls = _diagnostic_calls(telemetry, service, window, triage["suspected_area"], scope)
            for tool_name, arg, fn in calls:
                tool_calls += 1
                with TRACER.start_as_current_span(f"tool.{tool_name}") as tspan:
                    tspan.set_attribute("tool.name", tool_name)
                    result, ok = _call_tool(f"{tool_name}({arg})", fn, notes, deadline)
                    if not ok:
                        continue
                    if tool_name == "get_metrics":
                        for oid, payload in result.items():
                            tool_outputs[oid] = payload
                        tspan.set_attribute("tool.output_ids", list(result))
                    else:
                        oid, data = result
                        tool_outputs[oid] = data
                        tspan.set_attribute("tool.output_id", oid)

        record("collect", tick, tool_calls=tool_calls, outputs=len(tool_outputs))

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.draft") as span:
            (claims, u), client = _llm_step(
                client, lambda c: agents.draft(c, alert, tool_outputs),
                notes, "draft", deadline)
            usage.add(u)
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
            shipped, rejected = agents.verify_all(claims, tool_outputs)
            span.set_attribute("agent.name", "verify")
            span.set_attribute("verify.claims_total", len(claims))
            span.set_attribute("verify.claims_rejected", len(rejected))
            for r in rejected:
                span.add_event("claim.rejected", {
                    "claim_id": r["claim_id"], "reason_code": r["reason_code"],
                    "reason": r["reason"]})

        record("verify", tick, accepted=len(shipped), rejected=len(rejected))

        tick = time.perf_counter()
        with TRACER.start_as_current_span("agent.report") as span:
            timeline = agents.build_timeline(shipped)
            pm = agents.postmortem(shipped)
            span.set_attribute("report.claims_shipped", len(shipped))
            root.set_attribute("report.claims_shipped", len(shipped))
        record("report", tick, shipped=len(shipped))

        return {
            "incident_id": SCENARIO_ID, "synthetic": True,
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
            "trace_id": trace_id, "stages": stages,
            "usage": {"prompt_tokens": usage.prompt_tokens,
                      "completion_tokens": usage.completion_tokens,
                      "cost_usd": round(usage.cost_usd, 6)},
            "wall_seconds": round(time.monotonic() - started, 3),
        }
