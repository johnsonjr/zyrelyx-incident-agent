"""OpenTelemetry tracing: one trace per incident run, one span per agent step
and tool call. The 50 most recent completed traces are kept in SQLite at
TRACE_DB_PATH. If that path is unusable the store stays in memory, so tracing
can never stop the server from starting or a run from finishing.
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

from . import settings

TRACER_NAME = "zyrelyx-incident-agent"
ROOT_SPAN = "incident.run"
_MAX_TRACES = 50
_LOG = logging.getLogger(__name__)


def _completed(spans: list[dict]) -> bool:
    return any(span["name"] == ROOT_SPAN for span in spans)


class TraceStore(SpanExporter):
    def __init__(self, path: str | None = None):
        self.path = path
        self.traces: "OrderedDict[str, list[dict]]" = OrderedDict()
        self.lock = threading.Lock()
        if path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
                with closing(self._connect()) as db, db:
                    db.execute("CREATE TABLE IF NOT EXISTS incident_traces ("
                               "trace_id TEXT PRIMARY KEY, completed_ns INTEGER, spans TEXT)")
                    # A read-only database passes the line above once the table exists.
                    db.execute("DELETE FROM incident_traces WHERE trace_id = ''")
            except (OSError, sqlite3.Error) as e:
                _LOG.warning("Trace database unavailable (%s), keeping traces in memory", e)
                self.path = None

    @property
    def kind(self) -> str:
        return "sqlite" if self.path else "memory"

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=2)

    def export(self, spans) -> SpanExportResult:
        with self.lock:
            for s in spans:
                # FastAPI emits a span per HTTP request through the same
                # provider. Storing those would push incident spans out.
                if s.instrumentation_scope.name != TRACER_NAME:
                    continue
                tid = format(s.context.trace_id, "032x")
                self.traces.setdefault(tid, []).append({
                    "name": s.name,
                    "span_id": format(s.context.span_id, "016x"),
                    "parent_id": format(s.parent.span_id, "016x") if s.parent else None,
                    "start_ns": s.start_time,
                    "end_ns": s.end_time,
                    "duration_ms": round((s.end_time - s.start_time) / 1e6, 2),
                    "attributes": dict(s.attributes or {}),
                    "events": [{"name": e.name, "ts_ns": e.timestamp,
                                "attributes": dict(e.attributes or {})} for e in s.events],
                })
                self.traces.move_to_end(tid)
                if self.path and s.name == ROOT_SPAN:
                    try:
                        self._save(tid, s.end_time, self.traces[tid])
                        del self.traces[tid]
                    except sqlite3.Error:
                        _LOG.exception("Trace %s was not persisted and stays in memory", tid)
            while len(self.traces) > _MAX_TRACES:
                self.traces.popitem(last=False)
        return SpanExportResult.SUCCESS

    def _save(self, trace_id: str, completed_ns: int, spans: list[dict]):
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO incident_traces VALUES (?, ?, ?)",
                       (trace_id, completed_ns, json.dumps(spans)))
            db.execute("DELETE FROM incident_traces WHERE trace_id IN ("
                       "SELECT trace_id FROM incident_traces ORDER BY completed_ns DESC, trace_id "
                       "LIMIT -1 OFFSET ?)", (_MAX_TRACES,))

    def _query(self, sql: str, args=()) -> list[tuple]:
        if not self.path:
            return []
        try:
            with closing(self._connect()) as db:
                return db.execute(sql, args).fetchall()
        except sqlite3.Error:
            _LOG.exception("Trace database could not be read")
            return []

    def recent(self) -> list[tuple[str, list[dict]]]:
        with self.lock:
            held = [(tid, spans.copy()) for tid, spans in reversed(self.traces.items())
                    if _completed(spans)]
        stored = [(tid, json.loads(spans)) for tid, spans in self._query(
            "SELECT trace_id, spans FROM incident_traces ORDER BY completed_ns DESC, trace_id")]
        return (held + stored)[:_MAX_TRACES]

    def get(self, trace_id: str) -> list[dict] | None:
        with self.lock:
            spans = self.traces.get(trace_id)
            if spans and _completed(spans):
                return spans.copy()
        rows = self._query("SELECT spans FROM incident_traces WHERE trace_id = ?", (trace_id,))
        return json.loads(rows[0][0]) if rows else None

    def shutdown(self):
        pass


STORE = TraceStore(settings.trace_db_path())
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(STORE))
trace.set_tracer_provider(_provider)
TRACER = trace.get_tracer(TRACER_NAME)


def list_traces() -> list[dict]:
    out = []
    for tid, spans in STORE.recent():
        root = next(s for s in spans if s["name"] == ROOT_SPAN)
        out.append({"trace_id": tid, "spans": len(spans),
                    "started_ns": root["start_ns"], "duration_ms": root["duration_ms"],
                    "attributes": root["attributes"]})
    return out


def get_trace(trace_id: str) -> dict | None:
    spans = STORE.get(trace_id)
    if spans is None:
        return None
    return {"trace_id": trace_id, "spans": sorted(spans, key=lambda s: s["start_ns"])}
