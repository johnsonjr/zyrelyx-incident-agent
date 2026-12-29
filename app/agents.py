"""Agent steps: triage -> diagnose (tool calls, in pipeline) -> draft ->
verify -> report. The verifier is deterministic evidence logic: a claim
ships only if every cited tool output exists AND the claim's stated facts
match the telemetry values. It behaves identically for stub and live LLM
drafts, which is the point of the product.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from .causes import RETRY_STORM, RULES, SPLIT
from .llm import LLMClient, LLMError, Usage
from .routing import AREAS, LIMITS, read_signs
from .telemetry import TelemetryService

METRIC_SOURCES = {
    "retry_attempts_per_min": "metrics:clients",
    "checkout_share_pct": "metrics:clients",
    "pool_active": "metrics:pool",
    "pool_wait": "metrics:pool",
    "p99_ms": "metrics:http",
    "error_rate_5xx_pct": "metrics:http",
    "requests_per_min": "metrics:http",
}
ALERT_LIMITS = {metric: limit for limits in LIMITS.values() for metric, limit in limits.items()}
ROOT_CAUSE = RETRY_STORM
ROOT_SOURCES = RULES[ROOT_CAUSE].sources
FACT_FIELDS = {
    "deploy": {"service", "version", "time"},
    "config": {"service", "setting", "value"},
    "metric_change": {"metric", "from", "to"},
    "within_limit": {"metric"},
    "log_pattern": {"service", "pattern", "from_time"},
    "health": {"service", "status_summary"},
    "root_cause": {"cause"},
}

# Output limits. Models that reason spend part of them before they answer, and
# OpenRouter gives some models at least 1,024 tokens for that.
TRIAGE_TOKENS, DRAFT_TOKENS = 1500, 4000

TRIAGE_SYSTEM = (
    "TRIAGE agent for an incident-response system. Reply with JSON only: "
    '{"severity": "SEV1|SEV2|SEV3", "service": str, "summary": str, '
    f'"suspected_area": "{"|".join(AREAS)}"}}. No prose outside the JSON.'
)


def _listed(pairs) -> str:
    return "; ".join(f"{name} cites {source}" for name, source in pairs)


# Built from the verifier's own tables, so it can't ask for what the verifier would refuse.
DRAFT_SYSTEM = "\n".join((
    "DRAFT agent for an incident-response system. You write incident-report claims from telemetry evidence. "
    "A verifier then checks each claim against the raw telemetry and rejects any that the evidence does not "
    "support, so claim only what you can see.",
    "",
    'Reply with JSON only: {"claims": [{"text": str, "kind": str, "citations": [output_id], "facts": {...}}]}.',
    "",
    "These are the allowed kinds, their facts and the output ids each has to cite. Cite exactly those ids, no "
    "more and no fewer.",
    '- deploy {service "checkout-api|payments-api", version "v1.2.3", time "HH:MM:SS"}: cites events:deploys',
    '- config {service, setting "max_retries|backoff_ms", value "digits, as text"}: cites logs:<service>',
    '- log_pattern {service, pattern, from_time "HH:MM"}: cites logs:<service>. The pattern is text copied from '
    "a log line, and from_time is when a line first contains it",
    '- health {service, status_summary "healthy_throughout|degraded"}: cites health:<service>',
    f"- metric_change {{metric, from, to}}: from is the average before {SPLIT}, to is the highest reading from "
    f"{SPLIT} on. {_listed(METRIC_SOURCES.items())}",
    "- within_limit {metric}: the metric never passed its alert limit. The limits are "
    f"{', '.join(f'{metric} {limit}' for metric, limit in ALERT_LIMITS.items())}. Cites what metric_change does",
    "- root_cause {cause}: "
    + _listed((cause, ", ".join(sorted(rule.sources))) for cause, rule in RULES.items()),
    "",
    "Give at most 12 claims, each with one short sentence as its text. Give at most one root_cause, the one the "
    "evidence supports best. If the evidence shows nothing wrong, report health and within_limit claims and no "
    "root_cause.",
))


@dataclass
class Claim:
    id: str
    text: str
    kind: str
    citations: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


def triage(client: LLMClient, alert: dict) -> tuple[dict, Usage]:
    raw, usage = client.complete_json(TRIAGE_SYSTEM, json.dumps(alert), max_tokens=TRIAGE_TOKENS)
    fields = {"severity", "service", "summary", "suspected_area"}
    if (not isinstance(raw, dict) or raw.keys() != fields
            or any(not isinstance(v, str) or not v.strip() or len(v) > 500
                   for v in raw.values())
            or raw["severity"] not in {"SEV1", "SEV2", "SEV3"}):
        raise LLMError("invalid triage schema", usage)
    return raw, usage


_SHORT_LOG = 10


def summarize_evidence(tool_outputs: dict) -> str:
    """Compact evidence pack for the drafting prompt. The verifier does not use
    it: claims are checked against the full outputs."""
    pack: dict = {}
    for oid, data in tool_outputs.items():
        if oid.startswith("logs:"):
            short = len(data) <= _SHORT_LOG
            pack[oid] = {"total_lines": len(data),
                         "shown": "all" if short else "the first warnings and errors",
                         "lines": data if short else [e for e in data if e["level"] in ("WARN", "ERROR")][:6]}
        elif oid.startswith("metrics:"):
            pack[oid] = {"service": data["service"], "series": {
                metric: {p["ts"][11:16]: p["value"] for p in points} for metric, points in data["series"].items()}}
        elif oid.startswith("health:"):
            failures = [sample["detail"] for sample in data if sample["status"] != 200]
            pack[oid] = {"status": {sample["ts"][11:16]: sample["status"] for sample in data},
                         "failures": [detail for i, detail in enumerate(failures) if detail not in failures[:i]]}
        else:
            pack[oid] = data
    return json.dumps(pack)


def draft(client: LLMClient, alert: dict, triaged: dict, tool_outputs: dict) -> tuple[list[Claim], Usage]:
    user = "\n\n".join((
        f"ALERT:\n{json.dumps(alert)}",
        f"TRIAGE (a first guess, made before any evidence was collected):\n{json.dumps(triaged)}",
        f"EVIDENCE (tool outputs, cite these ids):\n{summarize_evidence(tool_outputs)}"))
    raw, usage = client.complete_json(DRAFT_SYSTEM, user, max_tokens=DRAFT_TOKENS)
    if (not isinstance(raw, dict) or raw.keys() != {"claims"}
            or not isinstance(raw["claims"], list) or len(raw["claims"]) > 50):
        raise LLMError("invalid draft envelope", usage)
    claims = []
    for i, entry in enumerate(raw["claims"], 1):
        # Only the envelope is checked here. Bad field values, including absent
        # citations, go to the verifier so each one is rejected on the record.
        if (not isinstance(entry, dict)
                or entry.keys() | {"citations"} != {"text", "kind", "citations", "facts"}):
            raise LLMError("invalid draft claim envelope", usage)
        claims.append(Claim(id=f"c{i}", text=entry["text"], kind=entry["kind"],
                            citations=entry.get("citations"), facts=entry["facts"]))
    return claims, usage


REJECTION_CODES = frozenset({
    "invalid_claim", "missing_citations", "malformed_citations", "duplicate_citation",
    "unknown_evidence", "invalid_facts", "citation_mismatch", "unusable_evidence",
    "insufficient_evidence", "unsupported_facts", "unsupported_root_cause",
})
_MAX_TEXT, _MAX_CITATIONS, _MAX_CITATION_LENGTH = 1000, 8, 80
_MAX_FACTS = 8
START_TOLERANCE, PEAK_TOLERANCE = 0.25, 0.13


class Rejection(NamedTuple):
    code: str
    reason: str


def _citation_problem(citations, tool_outputs: dict, skipped: dict) -> Rejection | None:
    if citations is None or citations == []:
        return Rejection("missing_citations", "claim cites no tool output")
    if not isinstance(citations, list):
        return Rejection("malformed_citations", "citations must be a list of tool-output ids, "
                                                f"got {type(citations).__name__}")
    if len(citations) > _MAX_CITATIONS:
        return Rejection("malformed_citations",
                         f"claim has {len(citations)} citations; the limit is {_MAX_CITATIONS}")
    for position, cid in enumerate(citations, 1):
        if not isinstance(cid, str) or not cid.strip() or len(cid) > _MAX_CITATION_LENGTH:
            return Rejection("malformed_citations",
                             f"citation {position} is not a valid tool-output id")
    if len(set(citations)) != len(citations):
        return Rejection("duplicate_citation", "duplicate citation")
    for cid in citations:
        if cid in skipped:
            return Rejection("unknown_evidence", f"cited output {cid!r} was not collected in this "
                                                 f"run, so nothing backs the claim: {skipped[cid]}")
        if cid not in tool_outputs and cid in TelemetryService.OUTPUT_IDS:
            return Rejection("unknown_evidence", f"cited output {cid!r} is a real source, but "
                                                 "it was not captured in this run")
        if cid not in tool_outputs:
            return Rejection("unknown_evidence", f"fabricated citation {cid!r}: "
                                                 "no such tool output was captured in this run")
    return None


def _valid_facts(kind: str, facts: dict) -> bool:
    if kind not in FACT_FIELDS or facts.keys() != FACT_FIELDS[kind]:
        return False
    if kind == "metric_change":
        return (isinstance(facts["metric"], str) and facts["metric"] in METRIC_SOURCES
                and all(type(facts[key]) in (int, float) and 0 <= facts[key] <= 1e12
                        and math.isfinite(facts[key]) for key in ("from", "to")))
    if kind == "within_limit":
        return isinstance(facts["metric"], str) and facts["metric"] in ALERT_LIMITS
    if not all(isinstance(value, str) and value.strip() and len(value) <= 160
               for value in facts.values()):
        return False
    if "service" in facts and facts["service"] not in {"checkout-api", "payments-api"}:
        return False
    if kind == "deploy":
        return bool(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", facts["version"])
                    and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", facts["time"]))
    if kind == "config":
        return (facts["setting"] in {"max_retries", "backoff_ms"}
                and bool(re.fullmatch(r"[0-9]{1,8}", facts["value"])))
    if kind == "log_pattern":
        return bool(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", facts["from_time"])
                    and facts["pattern"] == facts["pattern"].strip())
    if kind == "health":
        return facts["status_summary"] in {"healthy_throughout", "degraded"}
    return True


def _deploy_matches(event: dict, service: str, version: str) -> bool:
    return (event["service"] == service and event["kind"] == "deploy"
            and event["msg"].split()[:3] == ["deploy", service, version])


def _metric_values(points: list[dict]) -> tuple[float, float] | None:
    baseline = [p["value"] for p in points if p["ts"][11:16] < SPLIT]
    later = [p["value"] for p in points if p["ts"][11:16] >= SPLIT]
    if not baseline or not later:
        return None
    return sum(baseline) / len(baseline), max(later)


def metric_agreement(facts: dict, baseline: float, peak: float) -> tuple[bool, bool, bool]:
    """Whether the claimed start, end and direction agree with the telemetry."""
    return (math.isclose(baseline, facts["from"], rel_tol=START_TOLERANCE),
            math.isclose(peak, facts["to"], rel_tol=PEAK_TOLERANCE),
            (peak > baseline) == (facts["to"] > facts["from"])
            and (peak < baseline) == (facts["to"] < facts["from"]))


def _required_sources(kind: str, facts: dict) -> set[str]:
    if kind == "deploy":
        return {"events:deploys"}
    if kind in {"metric_change", "within_limit"}:
        return {METRIC_SOURCES[facts["metric"]]}
    if kind == "health":
        return {f"health:{facts['service']}"}
    if kind in {"config", "log_pattern"}:
        return {f"logs:{facts['service']}"}
    return set(RULES[facts["cause"]].sources) if facts["cause"] in RULES else set()


def _root_cause(cause: str, cited: dict) -> tuple[str | None, Rejection | None]:
    rule = RULES[cause](cited)
    failed = [check for check in rule.checks() if not check.ok]
    if not failed:
        return rule.finding(), None
    seen = "; ".join(f"{check.label.lower()}: {check.observed}" for check in failed)
    return None, Rejection("unsupported_root_cause", f"{rule.refusal} ({seen})")


def _verified_text(claim: Claim, tool_outputs: dict, skipped: dict) -> tuple[str | None, Rejection | None]:
    kind, facts = claim.kind, claim.facts
    if (not isinstance(claim.text, str) or not claim.text.strip() or len(claim.text) > _MAX_TEXT
            or not isinstance(kind, str) or not isinstance(facts, dict)):
        return None, Rejection("invalid_claim", "invalid claim field types")
    problem = _citation_problem(claim.citations, tool_outputs, skipped)
    if problem:
        return None, problem
    if not _valid_facts(kind, facts):
        return None, Rejection("invalid_facts", "invalid or incomplete facts for claim kind")
    if set(claim.citations) != _required_sources(kind, facts):
        return None, Rejection("citation_mismatch", "citations do not exactly match the evidence "
                                                    "required for this claim")
    cited = {cid: tool_outputs[cid] for cid in claim.citations}
    try:
        return _match_evidence(kind, facts, cited)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
        return None, Rejection("unusable_evidence",
                               f"cited tool output is malformed ({type(e).__name__})")


def _match_evidence(kind: str, facts: dict, cited: dict) -> tuple[str | None, Rejection | None]:
    if kind == "root_cause":
        return _root_cause(facts["cause"], cited)

    evidence = next(iter(cited.values()))
    service = facts.get("service")
    if kind == "deploy":
        version, when = facts["version"], facts["time"]
        if any(_deploy_matches(e, service, version) and e["ts"][11:19] == when
               for e in evidence):
            return f"{service} {version} deployed at {when} UTC.", None
    elif kind == "config":
        setting = f"{facts['setting']}={facts['value']}"
        if any(e["service"] == service and setting in e["msg"].split() for e in evidence):
            return f"{service} logs recorded {setting}.", None
    elif kind == "metric_change":
        metric = facts["metric"]
        values = _metric_values(evidence["series"].get(metric, []))
        if values is None:
            return None, Rejection("insufficient_evidence",
                                   "metric requires both baseline and incident samples")
        baseline, peak = values
        if all(metric_agreement(facts, baseline, peak)):
            return (f"{evidence['service']} {metric}: baseline average {baseline:.4g}, "
                    f"incident peak {peak:.4g}."), None
    elif kind == "within_limit":
        metric, limit = facts["metric"], ALERT_LIMITS[facts["metric"]]
        points = evidence["series"].get(metric, [])
        if not points:
            return None, Rejection("insufficient_evidence", "the cited output has no samples of this metric")
        highest = max(p["value"] for p in points)
        if highest <= limit:
            return (f"{evidence['service']} {metric} stayed within its alert limit of {limit}: at most {highest:.4g} "
                    f"in {len(points)} samples, {points[0]['ts'][11:16]} to {points[-1]['ts'][11:16]}."), None
    elif kind == "log_pattern":
        pattern = facts["pattern"]
        matches = sorted((e for e in evidence if e["service"] == service
                          and pattern in e["msg"]), key=lambda e: e["ts"])
        if matches and matches[0]["ts"][11:16] == facts["from_time"]:
            first = matches[0]
            return f"{service} logged {first['msg']!r} at {first['ts'][11:19]} UTC.", None
    elif kind == "health":
        samples = [e for e in evidence if e["service"] == service]
        if samples:
            unhealthy = [e for e in samples if e["status"] != 200]
            if not unhealthy and facts["status_summary"] == "healthy_throughout":
                return f"{service} returned HTTP 200 in all {len(samples)} cited samples.", None
            if unhealthy and facts["status_summary"] == "degraded":
                return f"{service} returned non-200 status in {len(unhealthy)} of {len(samples)} cited health samples.", None
    return None, Rejection("unsupported_facts", "cited telemetry does not support the stated facts")


def verify_claim(claim: Claim, tool_outputs: dict) -> str | None:
    """Check whether the structured claim has support in its citations."""
    rejection = _verified_text(claim, tool_outputs, {})[1]
    return rejection.reason if rejection else None


def _clean(value, limit: int) -> str:
    return value[:limit].encode("utf-8", "replace").decode() if isinstance(value, str) else ""


def _clean_facts(facts) -> dict:
    """Facts reduced to a few short strings and ordinary numbers. Anything else
    is replaced by a description of what it was."""
    if not isinstance(facts, dict):
        return {}
    cleaned = {}
    for key, value in list(facts.items())[:_MAX_FACTS]:
        if isinstance(value, str):
            value = _clean(value, 160)
        elif type(value) in (int, float):
            if not abs(value) <= 1e15:  # also true for NaN
                value = "(number out of range)"
        elif value is not None and type(value) is not bool:
            value = f"({type(value).__name__})"
        cleaned[_clean(key, 80) or f"({type(key).__name__})"] = value
    return cleaned


def _rejected_record(claim: Claim, rejection: Rejection) -> dict:
    """Bounded, JSON-safe record of a rejected claim. Its fields are untrusted
    and may have any type; the reason says what was wrong with them."""
    citations = claim.citations if isinstance(claim.citations, list) else []
    return {"claim_id": claim.id, "text": _clean(claim.text, _MAX_TEXT),
            "kind": _clean(claim.kind, 80), "facts": _clean_facts(claim.facts),
            "reason_code": rejection.code, "reason": rejection.reason,
            "citations": [_clean(cid, _MAX_CITATION_LENGTH)
                          for cid in citations[:_MAX_CITATIONS] if isinstance(cid, str)]}


def verify_all(claims: list[Claim], tool_outputs: dict,
               skipped: dict[str, str] | None = None) -> tuple[list[Claim], list[dict]]:
    """Split claims into shipped and rejected. `skipped` maps outputs the run
    chose not to collect to the reason, so they are not called made up."""
    shipped, rejected = [], []
    for claim in claims:
        text, rejection = _verified_text(claim, tool_outputs, skipped or {})
        if rejection is None:
            shipped.append(replace(claim, text=text))
        else:
            rejected.append(_rejected_record(claim, rejection))
    return shipped, rejected


def build_timeline(shipped: list[Claim]) -> list[dict]:
    return [{"time": when, "event": claim.text, "citations": claim.citations}
            for when, claim in sorted(
                ((c.facts.get("time") or c.facts.get("from_time"), c)
                 for c in shipped if "time" in c.facts or "from_time" in c.facts),
                key=lambda mark: (mark[0], mark[1].id))]


def conclude(shipped: list[Claim], tool_outputs: dict, service: str) -> str:
    """What the run settled. It follows from the verdicts and the evidence, so
    the drafter cannot declare that a cause was found or that nothing is wrong."""
    if not shipped:
        return "insufficient_evidence"
    if any(claim.kind == "root_cause" for claim in shipped):
        return "cause_confirmed"
    looked = {*LIMITS, f"health:{service}"} <= tool_outputs.keys()
    return ("no_incident" if looked and not any(sign.abnormal for sign in read_signs(tool_outputs))
            else "cause_not_confirmed")


_FOLLOW_UP = {
    "no_incident": ("No incident found: in the evidence collected, metrics stayed within their alert limits and "
                    "nothing failed.",
                    ("Check the rule or probe that raised this alert.",)),
    "cause_not_confirmed": ("No supported cause: no root-cause claim passed its checks. The findings below did.",
                            ("Treat the cause as open. The notes on rejected claims say what is missing.",)),
}


def postmortem(shipped: list[Claim], outcome: str) -> str:
    if not shipped:
        return "Insufficient evidence: no supported claims were verified."
    causes = list(dict.fromkeys(RULES[claim.facts["cause"]] for claim in shipped if claim.kind == "root_cause"))
    headline, actions = _FOLLOW_UP.get(outcome, (
        f"Supported cause: {'; '.join(cause.title for cause in causes)}.",
        dict.fromkeys(action for cause in causes for action in cause.actions)))
    return "\n".join([headline, "", "Verified findings",
                      *(f"- {claim.text} [{', '.join(claim.citations)}]" for claim in shipped),
                      "", "Suggested actions", *(f"- {action}" for action in actions)])
