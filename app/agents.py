"""Model-backed agent steps (triage and draft) and the report renderers.

Diagnostic routing lives in routing.py and the deterministic verification
gate in verifier.py. The report renderers accept verified claims only.
"""
from __future__ import annotations

import json

from .llm import LLMClient, LLMError, Usage
from .routing import AREAS
from .verifier import (ROOT_CAUSE, TLS_CAUSE, Claim, valid_claim_container,
                       verify_all, verify_claim)

__all__ = ["Claim", "verify_all", "verify_claim", "triage", "draft",
           "build_timeline", "postmortem"]

TRIAGE_SYSTEM = (
    "TRIAGE agent for an incident-response system. Reply with JSON only: "
    '{"severity": "SEV1|SEV2|SEV3", "service": str, "summary": str, '
    '"suspected_area": str}. suspected_area picks which telemetry is read '
    f"first. Use one of {', '.join(AREAS)}, or unknown. No prose outside the JSON."
)

DRAFT_SYSTEM = (
    "DRAFT agent for an incident-response system. You write incident-report "
    "claims from telemetry evidence. Reply with JSON only: "
    '{"claims": [{"text": str, "kind": str, "citations": [output_id], '
    '"facts": {...}}]}. Allowed kinds and facts schemas: '
    'deploy {service, version, time "HH:MM:SS"}; '
    'config {service, setting, value}; '
    'metric_change {metric, from, to} with metric one of '
    'retry_attempts_per_min, pool_active, pool_wait, p99_ms, '
    'error_rate_5xx_pct, checkout_share_pct, requests_per_min; '
    'log_pattern {service, pattern, from_time "HH:MM"}; '
    'health {service, status_summary: healthy_throughout|degraded}; '
    'root_cause {cause} with cause one of tls_expiry, db_crash, '
    'traffic_surge, retry_storm_pool_saturation. '
    "Cite only output ids present in the evidence. State numbers as the "
    "evidence shows them; unsupported claims will be rejected by a verifier."
)

def triage(client: LLMClient, alert: dict) -> tuple[dict, Usage]:
    raw, usage = client.complete_json(TRIAGE_SYSTEM, json.dumps(alert))
    fields = {"severity", "service", "summary", "suspected_area"}
    if (not isinstance(raw, dict) or raw.keys() != fields
            or any(not isinstance(v, str) or not v.strip() or len(v) > 500
                   for v in raw.values())
            or raw["severity"] not in {"SEV1", "SEV2", "SEV3"}):
        raise LLMError("invalid triage schema")
    return raw, usage


def summarize_evidence(tool_outputs: dict) -> str:
    """Compact evidence pack for the drafting prompt."""
    pack: dict = {}
    for oid, data in tool_outputs.items():
        if oid.startswith("logs:"):
            warns = [e for e in data if e["level"] in ("WARN", "ERROR")]
            pack[oid] = {"total_lines": len(data),
                         "warn_error_sample": warns[:6]}
        elif oid.startswith("metrics:"):
            pack[oid] = data  # series are small (31 points each)
        else:
            pack[oid] = data
    return json.dumps(pack)


def draft(client: LLMClient, alert: dict, tool_outputs: dict) -> tuple[list[Claim], Usage]:
    user = ("ALERT:\n" + json.dumps(alert) + "\n\nEVIDENCE (tool outputs, "
            "cite these ids):\n" + summarize_evidence(tool_outputs))
    raw, usage = client.complete_json(DRAFT_SYSTEM, user, max_tokens=2500)
    if (not isinstance(raw, dict) or raw.keys() != {"claims"}
            or not isinstance(raw["claims"], list) or len(raw["claims"]) > 50
            or not raw["claims"]):
        raise LLMError("invalid draft envelope")
    claims = []
    for i, entry in enumerate(raw["claims"], 1):
        if not isinstance(entry, dict) or entry.keys() != {"text", "kind", "citations", "facts"}:
            raise LLMError("invalid draft claim envelope")
        if not valid_claim_container(entry["text"], entry["kind"], entry["citations"], entry["facts"]):
            raise LLMError("invalid draft claim field types")
        claims.append(Claim(id=f"c{i}", **entry))
    return claims, usage


def build_timeline(shipped: list[Claim]) -> list[dict]:
    return [{"time": when, "event": claim.text, "citations": claim.citations}
            for when, claim in sorted(
                ((c.facts.get("time") or c.facts.get("from_time"), c)
                 for c in shipped if "time" in c.facts or "from_time" in c.facts),
                key=lambda mark: (mark[0], mark[1].id))]


def postmortem(shipped: list[Claim]) -> str:
    if not shipped:
        return "Insufficient evidence: no supported claims were verified."
    lines = ["Verified findings"]
    lines += [f"- {c.text} [{', '.join(c.citations)}]" for c in shipped]
    if any(c.kind == "root_cause" and c.facts["cause"] == ROOT_CAUSE for c in shipped):
        lines += ["", "Suggested actions", "- Restore retry backoff.",
                  "- Alert on connection pool saturation.",
                  "- Review retry-policy changes before deployment."]
    if any(c.kind == "root_cause" and c.facts["cause"] == TLS_CAUSE for c in shipped):
        lines += ["", "Suggested actions", "- Renew the expired certificate.",
                  "- Alert well before certificate expiry."]
    return "\n".join(lines)
