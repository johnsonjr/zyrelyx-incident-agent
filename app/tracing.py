"""OpenTelemetry tracing: one trace per incident run, spans per agent and
tool call. Finished spans land in an in-memory store (last 50 traces) that
backs the built-in /traces pages — no external collector needed for the
demo, and every eval run can dump its trace as JSON evidence.
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

_MAX_TRACES = 50


class _Store(SpanExporter):
    def __init__(self):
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
            while len(self.traces) > _MAX_TRACES:
                self.traces.popitem(last=False)
        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass


STORE = _Store()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(STORE))
trace.set_tracer_provider(_provider)
TRACER = trace.get_tracer("zyrelyx-incident-agent")


def list_traces() -> list[dict]:
    with STORE.lock:
        out = []
        for tid, spans in reversed(list(STORE.traces.items())):
            root = next((s for s in spans if s["name"] == "incident.run"), spans[0])
            out.append({"trace_id": tid, "spans": len(spans),
                        "duration_ms": root["duration_ms"],
                        "attributes": root["attributes"]})
        return out


def get_trace(trace_id: str) -> dict | None:
    with STORE.lock:
        spans = STORE.traces.get(trace_id)
        if spans is None:
            return None
        return {"trace_id": trace_id,
                "spans": sorted(spans, key=lambda s: s["start_ns"])}
