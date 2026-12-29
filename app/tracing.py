"""OpenTelemetry tracing: one trace per incident run, spans per agent and
tool call. The built-in pages expose up to 50 recent traces. Set
TRACE_DB_PATH to persist completed incident traces in SQLite.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

from .storage import Database

_MAX_TRACES = 50
_RETRY_S = 5
_LOG = logging.getLogger(__name__)


class _Store(SpanExporter):
    """Completed incident runs. With a database, `traces` holds only the runs
    not saved yet: a failed save stays readable there and is tried again."""

    def __init__(self, path: str | None = None):
        self.database = Database(path, (
            "CREATE TABLE IF NOT EXISTS incident_traces ("
            "trace_id TEXT PRIMARY KEY, completed_ns INTEGER, spans TEXT)")) if path else None
        self.open: dict[str, list[dict]] = {}
        self.traces: dict[str, tuple[int, list[dict]]] = {}
        self.lock = threading.Lock()
        self.retry: threading.Timer | None = None

    def export(self, spans) -> SpanExportResult:
        completed = False
        with self.lock:
            for s in spans:
                tid = format(s.context.trace_id, "032x")
                self.open.setdefault(tid, []).append({
                    "name": s.name,
                    "span_id": format(s.context.span_id, "016x"),
                    "parent_id": format(s.parent.span_id, "016x") if s.parent else None,
                    "start_ns": s.start_time,
                    "end_ns": s.end_time,
                    "duration_ms": round((s.end_time - s.start_time) / 1e6, 2),
                    "attributes": dict(s.attributes or {}),
                    "events": [{"name": e.name, "attributes": dict(e.attributes or {})}
                               for e in s.events],
                })
                if s.name == "incident.run":
                    self.traces[tid] = (s.end_time, self.open.pop(tid))
                    completed = True
                elif s.parent is None or s.parent.is_remote:
                    del self.open[tid]  # the web framework's own spans, not a run
            while len(self.traces) > _MAX_TRACES:
                self.traces.pop(next(iter(self.traces)))
        saved = self.save() if completed else True
        return SpanExportResult.SUCCESS if saved else SpanExportResult.FAILURE

    def save(self) -> bool:
        """Write every unsaved run. On failure they stay in memory for a retry."""
        with self.lock:
            unsaved = dict(self.traces)
        if self.database is None or not unsaved:
            return True
        try:
            with self.database.write() as db:
                db.executemany("INSERT OR REPLACE INTO incident_traces VALUES (?, ?, ?)",
                               [(tid, ended, json.dumps(spans))
                                for tid, (ended, spans) in unsaved.items()])
                db.execute("DELETE FROM incident_traces WHERE trace_id IN ("
                           "SELECT trace_id FROM incident_traces ORDER BY completed_ns DESC, trace_id "
                           "LIMIT -1 OFFSET ?)", (_MAX_TRACES,))
        except sqlite3.Error:
            _LOG.exception("Could not save %d incident trace(s); kept in memory, retrying in %d s",
                           len(unsaved), _RETRY_S)
            self._retry_later()
            return False
        with self.lock:
            for tid, entry in unsaved.items():
                if self.traces.get(tid) is entry:
                    del self.traces[tid]
        return True

    def _retry_later(self):
        def retry():
            with self.lock:
                self.retry = None
            self.save()

        with self.lock:
            if self.retry is None:
                self.retry = threading.Timer(_RETRY_S, retry)
                self.retry.daemon = True
                self.retry.start()

    def recent(self) -> list[tuple[str, list[dict]]]:
        with self.lock:
            found = dict(self.traces)
        if self.database is not None:
            with self.database.read() as db:
                for tid, ended, spans in db.execute("SELECT * FROM incident_traces"):
                    found.setdefault(tid, (ended, json.loads(spans)))
        newest = sorted(found.items(), key=lambda item: item[1][0], reverse=True)
        return [(tid, spans) for tid, (_, spans) in newest[:_MAX_TRACES]]

    def get(self, trace_id: str) -> list[dict] | None:
        with self.lock:
            if trace_id in self.traces:
                return self.traces[trace_id][1]
        if self.database is None:
            return None
        with self.database.read() as db:
            row = db.execute("SELECT spans FROM incident_traces WHERE trace_id = ?",
                             (trace_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def shutdown(self):
        """Last chance to save before the process ends."""
        self.save()


STORE = _Store(os.environ.get("TRACE_DB_PATH"))
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(STORE))
trace.set_tracer_provider(_provider)
TRACER = trace.get_tracer("zyrelyx-incident-agent")


def list_traces() -> list[dict]:
    out = []
    for tid, spans in STORE.recent():
        root = next(s for s in spans if s["name"] == "incident.run")
        out.append({"trace_id": tid, "spans": len(spans),
                    "duration_ms": root["duration_ms"],
                    "attributes": root["attributes"]})
    return out


def get_trace(trace_id: str) -> dict | None:
    spans = STORE.get(trace_id)
    if spans is None:
        return None
    return {"trace_id": trace_id, "spans": sorted(spans, key=lambda s: s["start_ns"])}
