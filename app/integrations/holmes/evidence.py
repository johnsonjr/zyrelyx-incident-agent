"""What HolmesGPT may read: the incident's captured telemetry and nothing else.

These are the outputs the verifier checks claims against. Holmes gets them in a
shorter form. The verifier always uses the originals.
"""
from __future__ import annotations

import hashlib
import itertools
import json

from app.telemetry import TelemetryService

INCIDENT = "INC-001-payments-pool"
TOOL = "read_incident_evidence"


def captured() -> dict:
    """Every output of the incident, by the id that claims cite."""
    tools = TelemetryService()
    services = [oid.removeprefix("health:") for oid in tools.OUTPUT_IDS if oid.startswith("health:")]
    outputs = {**tools.get_all_metrics(), **dict([tools.get_events()]),
               **dict(tools.get_health(service) for service in services),
               **dict(tools.get_logs(service) for service in services)}
    return {oid: outputs[oid] for oid in tools.OUTPUT_IDS}


def digest(outputs: dict) -> str:
    """Ties a recording to the exact evidence Holmes was given."""
    return hashlib.sha256(json.dumps(outputs, sort_keys=True).encode()).hexdigest()


def shorten(output: dict | list) -> dict | list:
    """The same readings in fewer tokens. A series maps each minute to its value.
    Records that differ only in time are given once, with a count."""
    if isinstance(output, dict):
        return {"service": output["service"], "series": {
            name: {point["ts"][11:16]: point["value"] for point in points}
            for name, points in output["series"].items()}}
    runs = []
    for record, group in itertools.groupby(
            output, key=lambda r: {name: value for name, value in r.items() if name != "ts"}):
        times = [r["ts"] for r in group]
        repeats = {"last_ts": times[-1], "count": len(times)} if len(times) > 1 else {}
        runs.append({"ts": times[0], **repeats, **record})
    return runs


def describe(outputs: dict) -> str:
    """The tool's description for the model: which ids there are and how to read them."""
    names = [f"{oid} ({', '.join(output['series'])})" if isinstance(output, dict) else oid
             for oid, output in outputs.items()]
    return ("Read one captured output of this incident. The ids are " + ", ".join(names) + ". Times are UTC. "
            "A series maps each minute to its reading. Records that repeat are listed once, with a count and "
            "the time of the last one.")


class Reader:
    """Serves the outputs one at a time and remembers which were opened."""

    def __init__(self):
        self.outputs = captured()
        self.opened: dict[str, None] = {}  # an ordered set

    def read(self, evidence_id) -> str:
        if not isinstance(evidence_id, str) or evidence_id not in self.outputs:
            raise LookupError(f"There is no evidence {evidence_id!r}. The ids are {', '.join(self.outputs)}.")
        self.opened[evidence_id] = None
        return json.dumps({"evidence_id": evidence_id, "data": shorten(self.outputs[evidence_id])})
