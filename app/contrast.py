"""One root-cause claim against each incident, decided by the verifier every run uses."""
from __future__ import annotations

from typing import NamedTuple

from . import agents
from .causes import RULES
from .counterfactual import counterfactual
from .evidence import Finding, explain
from .incidents import INCIDENTS
from .telemetry import collect_all

_NOTHING_SKIPPED = {"skipped_tools": [], "initial_tools": ["all"]}


class Verdict(NamedTuple):
    incident: str
    claim: dict  # an entry of claims_shipped or claims_rejected, as in a report
    finding: Finding
    note: dict | None

    @property
    def shipped(self) -> bool:
        return "reason_code" not in self.claim


def wording(cause: str) -> str:
    return f"The root cause was: {RULES[cause].title}."


def verdict(cause: str, incident: str) -> Verdict:
    """The same claim every time. Only the evidence it cites changes."""
    outputs = collect_all(incident)
    claim = agents.Claim("claim", wording(cause), "root_cause", sorted(RULES[cause].sources), {"cause": cause})
    shipped, rejected = agents.verify_all([claim], outputs)
    entry = rejected[0] if rejected else vars(shipped[0])
    return Verdict(incident, entry, explain(entry, outputs),
                   counterfactual(entry, outputs, _NOTHING_SKIPPED) if rejected else None)


def verdicts(cause: str) -> list[Verdict]:
    return [verdict(cause, incident) for incident in INCIDENTS]
