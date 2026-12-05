"""HTTP surface: status page, POST /run, /traces pages."""
from __future__ import annotations

import asyncio
import hmac
import json
import math
import os
import re
import time
from collections import deque
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from . import tracing
from starlette.concurrency import run_in_threadpool

from .demo import FALSE_CLAIMS, render_demo_page
from .llm import LLMError, get_client
from .pipeline import BASE_ALERT, DIAGNOSTIC_SCOPES, run_incident

app = FastAPI(title="Verified Incident Response")

_MAX_BODY = 8192
_MAX_RUNS_PER_MINUTE = 15
_MAX_ACTIVE = 2
_RUN_LOCK = Lock()
_RUN_STARTS: deque[float] = deque()
_active_runs = 0
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


_HOME = """<!doctype html>
<html><head><title>Verified Incident Response</title></head>
<body>
<h1>Verified Incident Response</h1>
<p>A verification-first multi-agent on-call copilot. Every claim in its
incident reports cites a tool-output id, and a verifier agent rejects any
claim the evidence does not support.</p>
<p>Demo scenario (synthetic telemetry): <b>INC-001-payments-pool</b> —
"Retry storm drowns the payments DB pool". The demo below runs the
deterministic stub pipeline over synthetic telemetry — no live LLM
inference — and renders the verified report as a page.</p>
<ul>
<li><form method="post" action="/demo/run"><button type="submit">Run the incident</button></form>
— the scripted incident, end to end: shipped claims beside any the verifier rejected.</li>
<li><form method="post" action="/demo/inject"><button type="submit">Run the incident — inject a false claim</button></form>
— the same run with three plausible but false claims added to the draft:
a wrong root cause, a fabricated citation, and a wrong number. Watch the verifier reject them, with reasons.</li>
<li><form method="post" action="/run"><button type="submit">POST /run (JSON)</button></form>
— the machine-readable report for the same scripted incident.</li>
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


def _reject_json_constant(value: str):
    raise ValueError(f"Invalid JSON constant {value}")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Alert number is not finite")
    return result


async def _read_alert(request: Request) -> dict:
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_BODY:
                    raise HTTPException(413, "Alert body too large")
                body.extend(chunk)
    except TimeoutError as e:
        raise HTTPException(408, "Alert body timed out") from e
    if not body:
        return BASE_ALERT
    try:
        alert = json.loads(body, parse_constant=_reject_json_constant, parse_float=_finite_float)
    except (ValueError, RecursionError) as e:
        raise HTTPException(422, "Alert must be a JSON object") from e
    if not isinstance(alert, dict):
        raise HTTPException(422, "Alert must be a JSON object")
    for key in ("service", "severity", "signal", "source", "raw"):
        if key in alert and (not isinstance(alert[key], str) or len(alert[key]) > 2000):
            raise HTTPException(422, f"Invalid {key}")
    scope = alert.get("diagnostic_scope", "full")
    if not isinstance(scope, str) or scope not in DIAGNOSTIC_SCOPES:
        raise HTTPException(422, "Invalid diagnostic scope")
    if "window" in alert:
        window = alert["window"]
        if (not isinstance(window, list) or len(window) != 2
                or not all(isinstance(t, str) and _HHMM.fullmatch(t) for t in window)
                or window[0] > window[1]):
            raise HTTPException(422, "Invalid alert window")
    return alert


def _run_guarded(alert: dict, provider: str, extra_claims=None) -> dict:
    global _active_runs
    with _RUN_LOCK:
        now = time.monotonic()
        while _RUN_STARTS and _RUN_STARTS[0] <= now - 60:
            _RUN_STARTS.popleft()
        if _active_runs >= _MAX_ACTIVE or len(_RUN_STARTS) >= _MAX_RUNS_PER_MINUTE:
            raise HTTPException(429, "Incident run capacity reached", headers={"Retry-After": "60"})
        _RUN_STARTS.append(now)
        _active_runs += 1
    try:
        return run_incident(alert, client=get_client(provider),
                            extra_claims=extra_claims)
    except LLMError as e:
        raise HTTPException(503, "Incident provider unavailable") from e
    finally:
        with _RUN_LOCK:
            _active_runs -= 1


def _check_demo_token(request: Request):
    """The demo always runs the stub, so no provider auth is involved —
    but if an operator configured a run token, the demo honours it exactly
    like /run does. Provider modes keep their fail-closed behaviour on
    /run itself; nothing here weakens it."""
    token = os.environ.get("RUN_API_TOKEN")
    if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid run token required", headers={"WWW-Authenticate": "Bearer"})


@app.post("/demo/run", response_class=HTMLResponse)
async def demo_run(request: Request):
    _check_demo_token(request)
    report = await run_in_threadpool(_run_guarded, BASE_ALERT, "stub")
    return render_demo_page(report, injected=False)


@app.post("/demo/inject", response_class=HTMLResponse)
async def demo_inject(request: Request):
    _check_demo_token(request)
    report = await run_in_threadpool(_run_guarded, BASE_ALERT, "stub", FALSE_CLAIMS)
    return render_demo_page(report, injected=True)


@app.post("/run")
async def run(request: Request):
    provider = os.environ.get("LLM_PROVIDER", "stub").lower()
    token = os.environ.get("RUN_API_TOKEN")
    if provider != "stub" and not token:
        raise HTTPException(503, "Live inference requires a configured run token")
    if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid run token required", headers={"WWW-Authenticate": "Bearer"})
    alert = await _read_alert(request)
    return await run_in_threadpool(_run_guarded, alert, provider)


@app.get("/traces")
def traces():
    return {"traces": tracing.list_traces()}


@app.get("/traces/{trace_id}")
def one_trace(trace_id: str):
    t = tracing.get_trace(trace_id)
    if t is None:
        return JSONResponse({"error": "unknown trace"}, status_code=404)
    return t
