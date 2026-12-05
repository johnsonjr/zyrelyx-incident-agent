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
from collections import OrderedDict
from contextlib import closing

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

_MAX_TRACES = 50
_LOG = logging.getLogger(__name__)


class _Store(SpanExporter):
    def __init__(self, path: str | None = None):
        self.path = path
        if path:
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS incident_traces ("
                           "trace_id TEXT PRIMARY KEY, completed_ns INTEGER, spans TEXT)")
        self.traces: "OrderedDict[str, list[dict]]" = OrderedDict()
        self.lock = threading.Lock()

    def export(self, spans) -> SpanExportResult:
        with self.lock:
            for s in spans:
                tid = format(s.context.trace_id, "032x")
                entry = {
                    "name": s.name,
                    "span_id": format(s.context.span_id, "016x"),
                    "parent_id": format(s.parent.span_id, "016x") if s.parent else None,
                    "start_ns": s.start_time,
                    "end_ns": s.end_time,
                    "duration_ms": round((s.end_time - s.start_time) / 1e6, 2),
                    "attributes": dict(s.attributes or {}),
                    "events": [{"name": e.name, "attributes": dict(e.attributes or {})}
                               for e in s.events],
                }
                self.traces.setdefault(tid, []).append(entry)
                self.traces.move_to_end(tid)
                if self.path and s.name == "incident.run":
                    try:
                        self._save(tid, s.end_time, self.traces[tid])
                    except sqlite3.Error:
                        _LOG.exception("Unable to persist incident trace %s", tid)
            while len(self.traces) > _MAX_TRACES:
                self.traces.popitem(last=False)
        return SpanExportResult.SUCCESS

    def _save(self, trace_id: str, completed_ns: int, spans: list[dict]):
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("INSERT OR REPLACE INTO incident_traces VALUES (?, ?, ?)",
                       (trace_id, completed_ns, json.dumps(spans)))
            db.execute("DELETE FROM incident_traces WHERE trace_id IN ("
                       "SELECT trace_id FROM incident_traces ORDER BY completed_ns DESC, trace_id "
                       "LIMIT -1 OFFSET ?)", (_MAX_TRACES,))

    def recent(self) -> list[tuple[str, list[dict]]]:
        with self.lock:
            if self.path:
                with closing(sqlite3.connect(self.path, timeout=0.25)) as db:
                    return [(tid, json.loads(spans)) for tid, spans in db.execute(
                        "SELECT trace_id, spans FROM incident_traces "
                        "ORDER BY completed_ns DESC, trace_id")]
            return [(tid, spans.copy()) for tid, spans in reversed(self.traces.items())
                    if any(span["name"] == "incident.run" for span in spans)]

    def get(self, trace_id: str) -> list[dict] | None:
        with self.lock:
            if self.path:
                with closing(sqlite3.connect(self.path, timeout=0.25)) as db:
                    row = db.execute("SELECT spans FROM incident_traces WHERE trace_id = ?",
                                     (trace_id,)).fetchone()
                return json.loads(row[0]) if row else None
            spans = self.traces.get(trace_id)
            if spans and any(span["name"] == "incident.run" for span in spans):
                return spans.copy()
            return None

    def shutdown(self):
        pass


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
