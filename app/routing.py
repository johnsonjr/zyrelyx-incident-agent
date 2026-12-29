"""Adaptive diagnostic routing: which tools a run calls, and why.

The alert picks a small first set of tools. Each result is then checked for
signs that point elsewhere, and every sign calls the tools that would explain
it. If nothing looks wrong, the alerted service's own health is checked before
the run says so. When nothing new is called for, the rest are skipped. All of it
is deterministic, so a model can suggest where to start but cannot decide what
evidence gets left out.
"""
from __future__ import annotations

import re
from typing import Iterator, NamedTuple

DEPENDENCIES = {"payments-api": ("checkout-api",), "checkout-api": ("payments-api",)}
KNOWN_SERVICES = tuple(DEPENDENCIES)
_GROUPS = ("health", "metrics", "logs", "events")
SCOPES = {"adaptive": _GROUPS, "full": _GROUPS, "health": ("health", "metrics")}

# Most specific first: an alert naming a full pool and high latency starts at the pool.
_AREA_WORDS = {
    "db_connection_pool": r"(?:db|database|connection)[ _-]?pool|pool (?:exhausted|saturat\w*)|database",
    "certificate": r"tls|ssl|cert(?:ificate)?s?(?![a-z])",
    "retry_policy": r"retry|retries|backoff",
    "deploy": r"deploy\w*|release\w*|rollout|rollback",
    "request_errors": r"5xx|error[ _]rate|latency|p99|timeouts?|slow\w*",
    "service_health": r"health|unhealthy|unavailable|down(?![a-z])|503",
}
AREAS = {
    "db_connection_pool": "the database connection pool",
    "certificate": "a TLS certificate",
    "retry_policy": "client retries",
    "deploy": "a recent deploy",
    "request_errors": "failing or slow requests",
    "service_health": "failing health checks",
    "unknown": "no particular subsystem",
}
# Alert limits. A metric above its limit is abnormal, wherever in the incident the window starts.
LIMITS = {
    "metrics:http": {"error_rate_5xx_pct": 1, "p99_ms": 500},
    "metrics:pool": {"pool_wait": 0},
    "metrics:clients": {"retry_attempts_per_min": 100},
}


class Tool(NamedTuple):
    name: str
    target: str

    def __str__(self) -> str:
        return f"{self.name}({self.target})"

    @property
    def group(self) -> str:
        return self.name.removeprefix("get_")


METRICS, EVENTS = Tool("get_metrics", "all"), Tool("get_events", "all")


def _health(service: str) -> Tool:
    return Tool("get_health", service)


def _logs(service: str) -> Tool:
    return Tool("get_logs", service)


class Sign(NamedTuple):
    """One check of captured evidence: what it saw, and the tools it calls for
    if it found something."""
    found: bool
    source: str
    evidence: str
    calls_for: tuple[Tool, ...]
    abnormal: bool = False  # something is wrong, or the evidence to rule it out is missing


def suspected_area(text: str) -> tuple[str, str | None]:
    """The area an alert points to, and the words that say so."""
    for area, words in _AREA_WORDS.items():
        if match := re.search(rf"(?<![a-z])(?:{words})", text, re.IGNORECASE):
            return area, match.group(0)[:40]
    return "unknown", None


def alert_text(alert: dict) -> str:
    return " ".join(str(alert[key]) for key in ("signal", "raw") if key in alert)


def tools_for(service: str, scope: str = "full") -> list[Tool]:
    """Every tool in a scope, in a fixed order."""
    services = (service, *DEPENDENCIES[service])
    tools = [*map(_health, services), METRICS, *map(_logs, services), EVENTS]
    return [tool for tool in tools if tool.group in SCOPES[scope]]


def initial_tools(area: str, service: str) -> list[Tool]:
    """Metrics are in every plan: they cover both services at once, so an alert
    about the wrong thing still shows an outage that is starting."""
    upstream = DEPENDENCIES[service][0]
    return {
        "db_connection_pool": [METRICS, _health(service)],
        "certificate": [_logs(service), METRICS],
        "retry_policy": [METRICS, _logs(upstream)],
        "deploy": [EVENTS, METRICS],
        "request_errors": [METRICS, _logs(service)],
        "service_health": [_health(service), METRICS],
        "unknown": [_health(service), METRICS, _logs(service)],
    }[area]


def _metric_signs(oid: str, payload: dict) -> Iterator[Sign]:
    service = payload["service"]
    upstream = DEPENDENCIES[service][0]
    calls_for = {
        "error_rate_5xx_pct": (_health(service), _logs(service), EVENTS),
        "p99_ms": (_health(service),),
        "pool_wait": (EVENTS, _health(service)),
        "retry_attempts_per_min": (_logs(upstream), _health(upstream), EVENTS),
    }
    for metric, limit in LIMITS[oid].items():
        points = payload["series"][metric]
        if not points:
            yield Sign(True, oid, f"{metric} has no samples in this window", tools_for(service), True)
            continue
        peak = max(points, key=lambda point: point["value"])
        value, at = f"{peak['value']:,}", peak["ts"][11:16]
        found = peak["value"] > limit
        yield Sign(found, oid, f"{metric} reached {value} at {at}, over its limit of {limit}" if found
                   else f"{metric} stayed within its limit of {limit}", calls_for[metric], found)


def _health_signs(oid: str, records: list[dict]) -> Iterator[Sign]:
    service = oid.split(":", 1)[1]
    failed = next((r for r in records if r["status"] != 200), None)
    if not records:
        yield Sign(True, oid, "no health checks in this window", tools_for(service), True)
    elif failed:
        cause = ", ".join(f"{k}: {v}" for k, v in failed["detail"].items())
        yield Sign(True, oid, f"{service} returned {failed['status']} at {failed['ts'][11:16]} ({cause})",
                   (METRICS, _logs(service)), True)
    else:
        yield Sign(False, oid, f"every {service} health check passed", (METRICS, _logs(service)))


def _log_signs(oid: str, records: list[dict]) -> Iterator[Sign]:
    service = oid.split(":", 1)[1]
    checks = (
        ("errors", lambda r: r["level"] == "ERROR", (METRICS, _health(service))),
        ("deploy or retry changes", lambda r: re.search(r"deploy|retry", r["msg"], re.I), (EVENTS, METRICS)),
        ("certificate warnings", lambda r: re.search(r"certificate|tls", r["msg"], re.I), (_health(service),)),
    )
    for subject, matches, calls_for in checks:
        line = next((r for r in records if matches(r)), None)
        yield Sign(line is not None, oid,
                   f"{line['ts'][11:19]} {line['level']} {line['msg']}"[:200] if line
                   else f"{oid} shows no {subject}", calls_for, line is not None and subject == "errors")


def _event_signs(oid: str, records: list[dict]) -> Iterator[Sign]:
    deploys = [r for r in records if r["kind"] == "deploy" and r["service"] in DEPENDENCIES]
    if deploys:
        latest = max(deploys, key=lambda r: r["ts"])
        yield Sign(True, oid, f"{latest['ts'][11:19]} {latest['msg']}"[:200],
                   (_logs(latest["service"]), _health(latest["service"])))


def read_signs(tool_outputs: dict) -> list[Sign]:
    readers = {"metrics": _metric_signs, "health": _health_signs,
               "logs": _log_signs, "events": _event_signs}
    return [sign for oid, payload in tool_outputs.items() if oid.split(":")[0] in readers
            and not (oid.startswith("metrics:") and oid not in LIMITS)
            for sign in readers[oid.split(":")[0]](oid, payload)]


class Router:
    """Chooses tools one at a time and keeps the reason for each choice."""

    def __init__(self, service: str, scope: str, area: str, basis: str):
        self.scope, self.area, self.basis = scope, area, basis
        self.available = tools_for(service, scope)
        self.initial = initial_tools(area, service) if scope == "adaptive" else list(self.available)
        self.follow_ups: list[dict] = []
        self.skipped: list[dict] = []

    def run(self, call, tool_outputs: dict) -> None:
        """Call tools until the evidence asks for nothing new. `call(tool, phase)`
        adds to tool_outputs and returns whether the tool worked."""
        failed = [tool for tool in self.initial if not call(tool, "initial")]
        used = list(self.initial)
        while self.scope == "adaptive":
            wanted, signs = {}, read_signs(tool_outputs)
            for sign in signs:
                if sign.found:
                    for tool in sign.calls_for:
                        wanted.setdefault(tool, (sign.source, sign.evidence))
            for lost in failed:  # its evidence is missing, so look everywhere else
                for tool in self.available:
                    wanted.setdefault(tool, (str(lost), f"{lost} failed, so its evidence is missing"))
            if not any(sign.abnormal for sign in signs):
                alerted = self.available[0]
                wanted.setdefault(alerted, (
                    "alert", f"the alert names {alerted.target}, and nothing collected so far looks wrong"))
            tool = next((tool for tool in wanted if tool not in used), None)
            if tool is None:
                break
            source, evidence = wanted[tool]
            self.follow_ups.append({"tool": str(tool), "source": source, "evidence": evidence})
            used.append(tool)
            if not call(tool, "follow_up"):
                failed.append(tool)
        everything = tools_for(self.available[0].target)
        self.skipped = [{"tool": str(tool), "reason": self._why_skipped(tool, tool_outputs),
                         "outputs": _output_ids(tool)} for tool in everything if tool not in used]

    def _why_skipped(self, tool: Tool, tool_outputs: dict) -> str:
        if self.scope != "adaptive":
            return f"diagnostic_scope={self.scope} was requested, which leaves it out"
        clear = list(dict.fromkeys(sign.evidence for sign in read_signs(tool_outputs)
                                   if tool in sign.calls_for))
        return "; ".join(clear) if clear else "nothing collected pointed to it"

    def decisions(self) -> dict:
        outcome = ("The requested scope decided the tools." if self.scope != "adaptive" else
                   "The evidence called for every tool." if not self.skipped else
                   "Stopped early: nothing collected called for the remaining tools.")
        return {"mode": self.scope, "suspected_area": self.area, "basis": self.basis,
                "initial_tools": [str(tool) for tool in self.initial],
                "follow_up_tools": self.follow_ups, "skipped_tools": self.skipped,
                "outcome": outcome}


def _output_ids(tool: Tool) -> list[str]:
    return {"metrics": list(LIMITS), "events": ["events:deploys"]}.get(
        tool.group, [f"{tool.group}:{tool.target}"])


def no_telemetry(scope: str) -> dict:
    """Decisions for a service that no tool covers."""
    return {"mode": scope, "suspected_area": "unknown",
            "basis": "the named service has no telemetry", "initial_tools": [],
            "follow_up_tools": [], "skipped_tools": [],
            "outcome": "No tool was called, because none covers this service."}


def start_area(triage_area: str, alert: dict) -> tuple[str, str]:
    """Where to start: the triage agent's area if it names one we know,
    otherwise the area the alert's own words point to."""
    from_alert, words = suspected_area(alert_text(alert))
    area = triage_area if triage_area in AREAS else suspected_area(triage_area)[0]
    if area != "unknown" and area != from_alert:
        return area, "chosen by the triage agent"
    return from_alert, f"the alert mentions “{words}”" if words else "the alert names no symptom"
