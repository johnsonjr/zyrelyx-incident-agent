"""Synthetic telemetry service: the tools an incident run can call.

Every tool returns a stable output id that incident reports cite as evidence.
The data comes from one of the incidents in incidents.py. The caller picks which
one; nothing a tool returns names it.
"""
from __future__ import annotations

import copy

from .incidents import DEFAULT_INCIDENT, INCIDENTS


class ToolError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _in_window(ts: str, window) -> bool:
    if not window:
        return True
    start, end = window  # "HH:MM" strings, scenario day
    hhmm = ts[11:16]
    return start <= hhmm <= end


class TelemetryService:
    """Tool surface used by the diagnostic agents.

    inject=True makes the first get_metrics call fail with HTTP 429 and the
    first get_logs call fail with HTTP 500 (Bolt B2 failure injection).
    failure_point restricts injection to one tool ('metrics' or 'logs').
    """

    OUTPUT_IDS = ["health:payments-api", "health:checkout-api", "metrics:pool",
                  "metrics:http", "metrics:clients", "logs:payments-api",
                  "logs:checkout-api", "events:deploys"]

    def __init__(self, inject: bool = False, failure_point: str | None = None,
                 incident: str = DEFAULT_INCIDENT):
        self.inject = inject
        self.failure_point = failure_point
        self.incident = INCIDENTS[incident]
        self._failed: set[str] = set()

    def _maybe_fail(self, tool: str, status: int):
        if not self.inject or tool in self._failed:
            return
        if self.failure_point and self.failure_point != tool:
            return
        self._failed.add(tool)
        raise ToolError(status, f"injected failure: {tool} returned HTTP {status}")

    def get_health(self, service: str, window=None) -> tuple[str, list]:
        oid = f"health:{service}"
        data = [e for e in self.incident.health.get(service, []) if _in_window(e["ts"], window)]
        return oid, copy.deepcopy(data)

    def get_all_metrics(self, window=None) -> dict:
        self._maybe_fail("metrics", 429)
        out = {}
        for oid, payload in self.incident.metrics.items():
            series = {name: [p for p in points if _in_window(p["ts"], window)]
                      for name, points in payload["series"].items()}
            out[oid] = {"service": payload["service"], "series": series}
        return copy.deepcopy(out)

    def get_logs(self, service: str, level: str | None = None, window=None) -> tuple[str, list]:
        self._maybe_fail("logs", 500)
        oid = f"logs:{service}"
        data = [e for e in self.incident.logs.get(service, [])
                if _in_window(e["ts"], window) and (level is None or e["level"] == level)]
        return oid, copy.deepcopy(data)

    def get_events(self, window=None) -> tuple[str, list]:
        data = [e for e in self.incident.events if _in_window(e["ts"], window)]
        return "events:deploys", copy.deepcopy(data)


def collect_all(incident: str = DEFAULT_INCIDENT, window=None) -> dict:
    """Every output of one incident, for checks that do not go through a run."""
    tools = TelemetryService(incident=incident)
    services = tuple(tools.incident.health)
    return {**dict(tools.get_health(service, window) for service in services), **tools.get_all_metrics(window),
            **dict(tools.get_logs(service, window=window) for service in services),
            **dict([tools.get_events(window)])}
