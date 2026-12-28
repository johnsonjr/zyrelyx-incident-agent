"""Diagnostic routing: which telemetry to read, and why.

adaptive  Read what triage points at, then follow leads in the evidence.
          Sources that no signal points to are never read.
full      Read every source, ordered by the triage hint.
health    Read health and metrics only.

Adaptive routing fails open. If triage names no known area, or a tool stays
down, it reads everything that is left rather than guess.
"""
from __future__ import annotations

import re

from .verifier import POOL_CAPACITY, RETRY_ONSET

Call = tuple[str, str]  # (tool name, target)

DEPENDENCIES = {"payments-api": ("checkout-api",), "checkout-api": ("payments-api",)}
SCOPES = ("adaptive", "full", "health")
DEFAULT_SCOPE = "adaptive"

METRICS: Call = ("get_metrics", "all")
EVENTS: Call = ("get_events", "all")

AREAS = {
    "db_connection_pool": re.compile(r"\b(pool|connections?|db|databases?)\b"),
    "retry_policy": re.compile(r"\b(retry|retries|backoff|clients?|upstream)\b"),
    "tls_certificate": re.compile(r"\b(tls|ssl|certs?|certificates?)\b"),
    "recent_deploy": re.compile(r"\b(deploy(s|ment|ments)?|releases?|rollout|config)\b"),
}
_FULL_ORDER = {
    "db_connection_pool": ("get_health", "get_metrics", "get_logs", "get_events"),
    "retry_policy": ("get_events", "get_logs", "get_metrics", "get_health"),
}
_ERROR_RATE_LIMIT = 1.0
_UPSTREAM_SHARE_LIMIT = 40


def label(call: Call) -> str:
    return f"{call[0]}({call[1]})"


def all_calls(service: str) -> list[Call]:
    services = (service, *DEPENDENCIES[service])
    return [("get_health", s) for s in services] + [("get_logs", s) for s in services] \
        + [METRICS, EVENTS]


def matched_areas(hint: str) -> list[str]:
    """Known areas named in the free-text triage hint."""
    words = hint.lower().replace("_", " ").replace("-", " ")
    return [area for area, pattern in AREAS.items() if pattern.search(words)]


def first_round(scope: str, hint: str, service: str) -> dict[Call, str]:
    """Opening calls, each with the reason it was chosen."""
    calls = all_calls(service)
    areas = matched_areas(hint)
    if scope == "health":
        return {c: "health scope requested" for c in calls if c[0] in {"get_health", "get_metrics"}}
    if scope == "full" or not areas:
        reason = "full scope requested" if scope == "full" else "triage named no known area"
        order = _FULL_ORDER.get(areas[0] if areas else "", ())
        if order:
            calls = sorted(calls, key=lambda c: order.index(c[0]))
        return dict.fromkeys(calls, reason)
    opening = {
        "db_connection_pool": [("get_health", service), METRICS],
        "retry_policy": [METRICS, EVENTS],
        "tls_certificate": [("get_logs", service), ("get_health", service)],
        "recent_deploy": [EVENTS, METRICS],
    }
    return {call: f"triage suspects {area}" for area in areas for call in opening[area]}


def _peak(outputs: dict, source: str, metric: str) -> float:
    points = outputs.get(source, {}).get("series", {}).get(metric, [])
    return max((p["value"] for p in points), default=0)


def follow_up(outputs: dict, service: str, done: set[Call], failed: set[Call]) -> dict[Call, str]:
    """Calls the evidence so far justifies. Empty when no lead is left."""
    remaining = [c for c in all_calls(service) if c not in done]
    if failed:
        down = ", ".join(sorted(map(label, failed)))
        return dict.fromkeys(remaining, f"{down} unavailable, so read everything else")

    leads: dict[Call, str] = {}

    def lead(reason: str, *calls: Call):
        for call in calls:
            if call in remaining:
                leads.setdefault(call, reason)

    own_logs = outputs.get(f"logs:{service}", [])
    if (_peak(outputs, "metrics:http", "error_rate_5xx_pct") > _ERROR_RATE_LIMIT
            or any(s["status"] != 200 for s in outputs.get(f"health:{service}", []))
            or any(line["level"] == "ERROR" for line in own_logs)):
        lead(f"{service} is returning errors",
             ("get_logs", service), ("get_health", service), METRICS, EVENTS)
    upstream = [c for d in DEPENDENCIES[service] for c in (("get_logs", d), ("get_health", d))]
    if _peak(outputs, "metrics:clients", "retry_attempts_per_min") > RETRY_ONSET:
        lead("client retries spiked", *upstream, EVENTS)
    if _peak(outputs, "metrics:clients", "checkout_share_pct") > _UPSTREAM_SHARE_LIMIT:
        lead("one client dominates traffic", *upstream, EVENTS)
    if _peak(outputs, "metrics:pool", "pool_active") >= POOL_CAPACITY:
        lead("the connection pool is full", ("get_logs", service), EVENTS)
    return leads


def skip_reason(scope: str) -> str:
    return "outside the requested scope" if scope != "adaptive" else "no signal pointed here"
