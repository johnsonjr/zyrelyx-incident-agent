"""The form HolmesGPT is asked to report in, and how its answer becomes claims.

The form is built from the verifier's own tables, so the two can't drift apart.
An answer is never trusted or repaired: its facts and citations reach the
verifier as Holmes wrote them.
"""
from __future__ import annotations

import json
import re
from typing import NamedTuple

from app import agents
from app.counterfactual import SPLIT
from app.evidence import CAUSES
from app.telemetry import TelemetryService

from .evidence import TOOL

# It says that something is wrong and not why, so the cause is Holmes's to find.
ALERT = {"service": "payments-api", "severity": "critical",
         "signal": "5xx rate on /charge above 10% for 5 minutes"}
QUESTION = ("What happened in this incident, and what caused it? It was reported by this alert: "
            f"{json.dumps(ALERT)}. Answer with the JSON object described in your instructions.")

UNCHECKABLE = "other"  # the kind for a finding that the verifier has no check for

_SERVICES = [oid.removeprefix("health:") for oid in TelemetryService.OUTPUT_IDS if oid.startswith("health:")]
_FORMATS = {
    "service": " or ".join(json.dumps(service) for service in _SERVICES),
    "version": '"v1.2.3"',
    "time": '"HH:MM:SS"',
    "setting": '"max_retries" or "backoff_ms"',
    "value": "digits, as text",
    "metric": "the name of a series",
    "from": f"its average before {SPLIT}, as a number",
    "to": f"its highest reading from {SPLIT} on, as a number",
    "pattern": "text copied from a log line",
    "from_time": 'the minute a line first contains the pattern, "HH:MM"',
    "status_summary": '"healthy_throughout" or "degraded"',
    "cause": "one of the causes above",
}
_CHOICES = {"service": ["<service>"], "metric": list(agents.METRIC_SOURCES), "cause": list(CAUSES)}


def _sources(kind: str) -> str:
    """The citations the verifier requires for each kind, metric and cause."""
    field = next(name for name in _CHOICES if name in agents.FACT_FIELDS[kind])
    needed = {choice: ", ".join(sorted(agents._required_sources(kind, {field: choice})))
              for choice in _CHOICES[field]}
    return needed["<service>"] if field == "service" else "; ".join(
        f"{choice} needs {ids}" for choice, ids in needed.items())


def instructions() -> str:
    """What HolmesGPT is told about reporting, on top of its own investigation prompt."""
    return "\n".join((
        "# How to report this investigation",
        "",
        f"This is a replay of a past incident. All the evidence there is comes from {TOOL}. "
        "There is no live system.",
        "",
        "A deterministic verifier checks each of your findings against the evidence it cites, and only supported "
        "findings reach the incident report. So your final answer must be one JSON object with no text around it:",
        "",
        '{"claims": [{"text": "one sentence", "kind": "...", "facts": {...}, "citations": ["evidence id"]}]}',
        "",
        "- Report what you would tell the on-call team: what changed, what failed, the impact and the cause. "
        "Give at most 12 claims.",
        "- citations: ids of evidence you opened. If nothing you opened shows a finding, leave the list empty. "
        "Never make up an id.",
        f'- facts: exactly the fields listed for the kind. If no kind fits a finding, use "{UNCHECKABLE}" and {{}}.',
        "- root_cause is for the cause you conclude, not for causes you ruled out.",
        "",
        "Each kind, its fields, and the evidence a claim must cite, no more and no less:",
        *(f"- {kind} {{{', '.join(sorted(fields))}}}: {_sources(kind)}"
          for kind, fields in agents.FACT_FIELDS.items()),
        "",
        "The fields:",
        *(f"- {name}: {form}" for name, form in _FORMATS.items()),
    ))


class Answer(NamedTuple):
    claims: list[agents.Claim]
    outside: str  # text around the JSON: kept on record, never checked and never shipped


def read_answer(answer: str) -> Answer:
    """Holmes's final answer as claims for the verifier.

    Prose has no facts to check, so each line of it becomes a claim that the
    verifier will reject on the record. Nothing is dropped silently.
    """
    entries, outside = _find_claims(answer) or (_statements(answer), "")
    claims = []
    for number, entry in enumerate(entries, 1):
        entry = entry if isinstance(entry, dict) else {"text": entry}
        claims.append(agents.Claim(id=f"h{number}", text=entry.get("text"), kind=entry.get("kind", UNCHECKABLE),
                                   citations=entry.get("citations", []), facts=entry.get("facts", {})))
    return Answer(claims, outside)


def is_garbled(answer: str) -> bool:
    """True if the answer uses the form but isn't valid JSON. Judging it line by
    line would count punctuation as wrong findings."""
    return bool(re.search(r'"(?:claims|citations)"\s*:', answer)) and _find_claims(answer) is None


def _find_claims(answer: str) -> tuple[list, str] | None:
    """The claims list, whether the JSON stands alone, in a code fence or after some prose."""
    for brace in re.finditer(r"\{", answer):
        try:
            found, end = json.JSONDecoder().raw_decode(answer, brace.start())
        except (ValueError, RecursionError):
            continue
        if isinstance(found.get("claims"), list):
            around = re.sub(r"```(?:json)?", "", answer[:brace.start()] + answer[end:])
            return found["claims"], around.strip()
    return None


def _statements(prose: str) -> list[dict]:
    """One entry per line, without headings and list markers, citing any evidence id it names."""
    lines = (re.sub(r"^(?:[\s>*+|-]|\d+[.)]\s)+", "", line).strip() for line in prose.splitlines()
             if not line.lstrip().startswith(("#", "```")))
    return [{"text": line,
             "citations": list(dict.fromkeys(re.findall(r"\b(?:events|health|logs|metrics):[\w-]+", line)))}
            for line in lines if re.search(r"\w\w", line)]
