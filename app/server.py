"""HTTP surface: status page, POST /run, /traces pages."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

from . import tracing
from .llm import get_client
from .pipeline import BASE_ALERT, run_incident

app = FastAPI(title="Verified Incident Response")

_HOME = """<!doctype html>
<html><head><title>Verified Incident Response</title></head>
<body>
<h1>Verified Incident Response</h1>
<p>A verification-first multi-agent on-call copilot. Every claim in its
incident reports cites a tool-output id, and a verifier agent rejects any
claim the evidence does not support.</p>
<p>Demo scenario (synthetic telemetry): <b>INC-001-payments-pool</b> —
"Retry storm drowns the payments DB pool".</p>
<ul>
<li><form method="post" action="/run"><button type="submit">Run the scripted incident</button></form></li>
<li><a href="/traces">/traces</a> — recent incident traces</li>
<li><a href="/health">/health</a></li>
</ul>
</body></html>"""


@app.get("/", response_class=HTMLResponse)
def home():
    return _HOME


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/run")
def run(alert: dict | None = None):
    report = run_incident(alert or BASE_ALERT, client=get_client())
    return JSONResponse(report)


@app.get("/traces")
def traces():
    return {"traces": tracing.list_traces()}


@app.get("/traces/{trace_id}")
def one_trace(trace_id: str):
    t = tracing.get_trace(trace_id)
    if t is None:
        return JSONResponse({"error": "unknown trace"}, status_code=404)
    return t
