"""Agent steps: triage -> diagnose (tool calls, in pipeline) -> draft ->
verify -> report. The verifier is deterministic evidence logic: a claim
ships only if every cited tool output exists AND the claim's stated facts
match the telemetry values. It behaves identically for stub and live LLM
drafts, which is the point of the product.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .llm import LLMClient, Usage

TRIAGE_SYSTEM = (
    "TRIAGE agent for an incident-response system. Reply with JSON only: "
    '{"severity": "SEV1|SEV2|SEV3", "service": str, "summary": str, '
    '"suspected_area": str}. No prose outside the JSON.'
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

POSTMORTEM_SYSTEM = (
    "POSTMORTEM agent. Reply with JSON only: "
    '{"postmortem": str} — a short postmortem draft (summary, root cause, '
    "impact, 3 action items) built ONLY from the verified claims given."
)


@dataclass
class Claim:
    id: str
    text: str
    kind: str
    citations: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


def triage(client: LLMClient, alert: dict) -> tuple[dict, Usage]:
    return client.complete_json(TRIAGE_SYSTEM, json.dumps(alert))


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
    claims = []
    for i, c in enumerate(raw.get("claims", []), start=1):
        claims.append(Claim(id=f"c{i}", text=str(c.get("text", "")),
                            kind=str(c.get("kind", "")),
                            citations=list(c.get("citations", [])),
                            facts=dict(c.get("facts", {}))))
    return claims, usage


# ---------------------------------------------------------------- verifier

def _series(tool_outputs: dict, metric: str) -> list[dict]:
    for oid in ("metrics:pool", "metrics:http", "metrics:clients"):
        payload = tool_outputs.get(oid) or {}
        series = payload.get("series", {})
        if metric in series:
            return series[metric]
    return []


def _avg(points: list[dict], lo: str | None = None, hi: str | None = None) -> float:
    vals = [p["value"] for p in points
            if (lo is None or p["ts"][11:16] >= lo) and (hi is None or p["ts"][11:16] < hi)]
    return sum(vals) / len(vals) if vals else 0.0


def _peak(points: list[dict]) -> float:
    return max((p["value"] for p in points), default=0.0)


def _close(actual: float, stated: float, tol: float) -> bool:
    if stated == 0:
        return abs(actual) <= max(1.0, tol)
    return abs(actual - stated) / abs(stated) <= tol


def _check_metric_change(claim: Claim, tool_outputs: dict) -> str | None:
    metric = claim.facts.get("metric", "")
    points = _series(tool_outputs, metric)
    if not points:
        return f"metric {metric!r} not present in telemetry"
    baseline = _avg(points, hi="02:08")
    peak = _peak(points)
    stated_from, stated_to = claim.facts.get("from"), claim.facts.get("to")
    if stated_from is not None and not _close(baseline, float(stated_from), 0.30):
        return (f"stated from={stated_from} but telemetry baseline for "
                f"{metric} is {baseline:.1f}")
    if stated_to is not None and not (_close(peak, float(stated_to), 0.15)
                                      or _close(_avg(points, lo="02:12"), float(stated_to), 0.15)):
        return (f"stated to={stated_to} but telemetry peak/late value for "
                f"{metric} is {peak:.1f}")
    return None


def _check_root_cause(claim: Claim, tool_outputs: dict) -> str | None:
    cause = claim.facts.get("cause", "")
    pay_logs = tool_outputs.get("logs:payments-api", [])
    if cause == "tls_expiry":
        tls_errors = [e for e in pay_logs if "TLS" in e["msg"] and "expires in" not in e["msg"]]
        if tls_errors:
            return None
        warn = next((e["msg"] for e in pay_logs if "TLS" in e["msg"]), "")
        return ("no TLS errors in any log; the only TLS line is a warning that "
                f"the cert 'expires in 29 days' ({warn!r}); expiry did not happen")
    if cause == "db_crash":
        cpu = _series(tool_outputs, "db_cpu_pct")
        events = tool_outputs.get("events:deploys", [])
        restarted = any("restart" in e.get("msg", "") for e in events)
        if restarted or (cpu and min(p["value"] for p in cpu) < 10):
            return None
        return ("no restart event exists and payments-db CPU stays flat "
                "(~35%) throughout; the DB never failed — the pool in front "
                "of it filled up")
    if cause == "traffic_surge":
        vol = _series(tool_outputs, "requests_per_min")
        growth = (_avg(vol, lo="02:12") - _avg(vol, hi="02:08")) / _avg(vol, hi="02:08")
        if growth > 0.10:
            return None
        return (f"total request volume is flat (growth {growth:+.1%}); the "
                "growth is one internal client's retries, not end-user traffic")
    if cause == "retry_storm_pool_saturation":
        events = tool_outputs.get("events:deploys", [])
        has_deploy = any("v2.14.0" in e.get("msg", "") for e in events)
        co_logs = tool_outputs.get("logs:checkout-api", [])
        has_backoff = any("backoff_ms=0" in e["msg"] for e in co_logs)
        retries = _peak(_series(tool_outputs, "retry_attempts_per_min"))
        pool = _peak(_series(tool_outputs, "pool_active"))
        if has_deploy and has_backoff and retries > 1000 and pool >= 40:
            return None
        return "retry-storm evidence chain is incomplete in the telemetry"
    return f"unknown root-cause hypothesis {cause!r} — unverifiable"


def verify_claim(claim: Claim, tool_outputs: dict) -> str | None:
    """Return None if the claim ships, else the rejection reason."""
    if not claim.citations:
        return "claim cites no tool output — uncited claims never ship"
    for cid in claim.citations:
        if cid not in tool_outputs:
            return f"cites unknown tool output id {cid!r} — fabricated citation"
    kind, facts = claim.kind, claim.facts
    if kind == "deploy":
        events = tool_outputs.get("events:deploys", [])
        ok = any(e.get("service") == facts.get("service")
                 and facts.get("version", "") in e.get("msg", "")
                 and facts.get("time", "") in e.get("ts", "") for e in events)
        return None if ok else "no matching deploy event in events:deploys"
    if kind == "config":
        logs = tool_outputs.get(f"logs:{facts.get('service')}", [])
        needle = f"{facts.get('setting')}={facts.get('value')}"
        ok = any(needle in e["msg"] for e in logs)
        return None if ok else f"no log line contains {needle!r}"
    if kind == "metric_change":
        return _check_metric_change(claim, tool_outputs)
    if kind == "log_pattern":
        logs = tool_outputs.get(f"logs:{facts.get('service')}", [])
        ok = any(facts.get("pattern", "") in e["msg"]
                 and e["ts"][11:16] >= facts.get("from_time", "00:00") for e in logs)
        return None if ok else "no matching log lines at/after the stated time"
    if kind == "health":
        entries = tool_outputs.get(f"health:{facts.get('service')}", [])
        if not entries:
            return "no health data for the service"
        if facts.get("status_summary") == "healthy_throughout":
            ok = all(e["status"] == 200 for e in entries)
            return None if ok else "service was not healthy throughout"
        if facts.get("status_summary") == "degraded":
            ok = any(e["status"] != 200 for e in entries)
            return None if ok else "no degraded health entries found"
        return f"unknown health summary {facts.get('status_summary')!r}"
    if kind == "root_cause":
        return _check_root_cause(claim, tool_outputs)
    return f"unknown claim kind {kind!r} — unverifiable"


def verify_all(claims: list[Claim], tool_outputs: dict) -> tuple[list[Claim], list[dict]]:
    shipped, rejected = [], []
    for c in claims:
        reason = verify_claim(c, tool_outputs)
        if reason is None:
            shipped.append(c)
        else:
            rejected.append({"claim_id": c.id, "text": c.text,
                             "kind": c.kind, "reason": reason})
    return shipped, rejected


def build_timeline(shipped: list[Claim], tool_outputs: dict) -> list[dict]:
    marks: list[tuple[str, str]] = []
    for c in shipped:
        t = c.facts.get("time") or c.facts.get("from_time")
        if t:
            marks.append((t, c.text))
    if not marks:  # fall back to raw evidence anchors
        for e in tool_outputs.get("events:deploys", []):
            marks.append((e["ts"][11:19], e["msg"]))
    return [{"time": t, "event": text} for t, text in sorted(set(marks))]


def postmortem(client: LLMClient, shipped: list[Claim], rejected: list[dict]) -> tuple[str, Usage]:
    user = json.dumps({
        "verified_claims": [c.text for c in shipped],
        "rejected_claims": [{"text": r["text"], "reason": r["reason"]} for r in rejected],
    })
    raw, usage = client.complete_json(POSTMORTEM_SYSTEM, user)
    return str(raw.get("postmortem", "")), usage
