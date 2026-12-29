"""HTTP surface: judge workspace, contrast page, POST /run, /traces."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import tracing
from starlette.concurrency import run_in_threadpool

from .agents import Claim
from .causes import RULES
from .demo import FIELDS, TEMPLATES, custom_claim, false_claims
from .guard import (API_DOCS_CSP, RUNS_PER_VISITOR, BodyLimit, RateLimit, RequestLimiter,
                    SecurityHeaders, visitor)
from .incidents import DEFAULT_INCIDENT, INCIDENTS
from .limits import LimitReached, database_path, run_limiters
from .llm import LLMError, get_client
from .integrations.holmes.page import router as holmes_page
from .pipeline import BASE_ALERT, run_incident
from .routing import SCOPES
from .scenarios import alert_for, incident_for
from .workspace import (INJECTIONS, SCENARIOS, TOOL_CHOICES, Selection, render_contrast, render_error,
                        render_home, render_report_page)

_LOG = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_):
    yield
    tracing.STORE.shutdown()


# The generated API pages help scanners more than judges, so they are opt-in.
_API_DOCS = os.environ.get("ENABLE_API_DOCS") == "1"
app = FastAPI(title="Verified Incident Response", lifespan=_lifespan,
              docs_url="/docs" if _API_DOCS else None, redoc_url="/redoc" if _API_DOCS else None,
              openapi_url="/openapi.json" if _API_DOCS else None)
REQUESTS = RequestLimiter()
VISITOR_RUNS = RequestLimiter(per_visitor=RUNS_PER_VISITOR)
# The last one added runs first. Docker's health check must never be refused.
app.add_middleware(BodyLimit)
app.add_middleware(RateLimit, limiter=REQUESTS, exempt=frozenset({"/health"}))
app.add_middleware(SecurityHeaders,
                   csp_by_path=dict.fromkeys(("/docs", "/redoc"), API_DOCS_CSP) if _API_DOCS else {})
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(holmes_page)

_MAX_BODY = 8192
_MAX_FORM = 16384
_MAX_DEPTH = 20
LIMITERS = run_limiters(database_path())
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def _html(page: str, status: int = 200, headers: dict | None = None) -> HTMLResponse:
    return HTMLResponse(page, status_code=status, headers=headers)


@app.get("/", response_class=HTMLResponse)
def home():
    return _html(render_home())


@app.get("/contrast", response_class=HTMLResponse)
def contrast(claim: str = "tls_expiry"):
    if claim not in RULES:
        raise HTTPException(404, f"Unknown claim. Choose one of {', '.join(RULES)}.")
    return _html(render_contrast(claim))


# Async, so it does not wait for a worker thread while heavy reads hold them all.
@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return "User-agent: *\nDisallow: /\n"


def _reject_json_constant(value: str):
    raise ValueError(f"Invalid JSON constant {value}")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Alert number is not finite")
    return result


async def _read_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise HTTPException(413, "Request body too large")
                body.extend(chunk)
    except TimeoutError as e:
        raise HTTPException(408, "Request body timed out") from e
    return bytes(body)


def _nested_deeper_than(value, limit: int) -> bool:
    level = [value]
    for _ in range(limit):
        level = [child for item in level if isinstance(item, (dict, list))
                 for child in (item.values() if isinstance(item, dict) else item)]
        if not level:
            return False
    return True


async def _read_alert(request: Request) -> dict:
    body = await _read_body(request, _MAX_BODY)
    if not body:
        return BASE_ALERT
    try:
        alert = json.loads(body, parse_constant=_reject_json_constant, parse_float=_finite_float)
    except (ValueError, RecursionError) as e:
        raise HTTPException(422, "Alert must be a JSON object") from e
    if not isinstance(alert, dict):
        raise HTTPException(422, "Alert must be a JSON object")
    if _nested_deeper_than(alert, _MAX_DEPTH):
        raise HTTPException(422, "Alert is nested too deeply")
    try:
        json.dumps(alert, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as e:  # half of a surrogate pair, which no reply could carry
        raise HTTPException(422, "Alert text is not valid Unicode") from e
    for key in ("service", "severity", "signal", "source", "raw"):
        if key in alert and (not isinstance(alert[key], str) or len(alert[key]) > 2000):
            raise HTTPException(422, f"Invalid {key}")
    scope = alert.get("diagnostic_scope", "adaptive")
    if not isinstance(scope, str) or scope not in SCOPES:
        raise HTTPException(422, "Invalid diagnostic scope")
    if "window" in alert:
        window = alert["window"]
        if (not isinstance(window, list) or len(window) != 2
                or not all(isinstance(t, str) and _HHMM.fullmatch(t) for t in window)
                or window[0] > window[1]):
            raise HTTPException(422, "Invalid alert window")
    return alert


def _check_visitor_runs(request: Request):
    """Stops one visitor from using up the runs everyone shares. Call it from the
    event loop, once the request is known to be valid."""
    wait = VISITOR_RUNS.wait(visitor(request.scope))
    if wait:
        raise HTTPException(429, f"Too many runs from your address in the last minute. Try again in {wait} seconds.",
                            headers={"Retry-After": str(wait)})


def _run_guarded(alert: dict, provider: str, **options) -> dict:
    limiter = LIMITERS["stub" if provider == "stub" else "live"]
    try:
        with limiter.slot():
            return run_incident(alert, client=get_client(provider), **options)
    except LimitReached as e:
        raise HTTPException(429, str(e), headers={"Retry-After": str(e.retry_after)}) from e
    except sqlite3.Error as e:
        _LOG.exception("Run refused: the run limit could not be checked")
        raise HTTPException(503, "The run limit could not be checked. Try again in a few seconds.",
                            headers={"Retry-After": "5"}) from e
    except LLMError as e:
        raise HTTPException(503, "Incident provider unavailable") from e


def _check_demo_token(request: Request):
    """The demo always runs the stub, so no provider auth is involved —
    but if an operator configured a run token, the demo honours it exactly
    like /run does. Provider modes keep their fail-closed behaviour on
    /run itself; nothing here weakens it."""
    token = os.environ.get("RUN_API_TOKEN")
    if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid run token required", headers={"WWW-Authenticate": "Bearer"})


def _parse_form(body: bytes) -> tuple[Selection, list[Claim]]:
    """The workspace form as a selection plus the claims to inject. Anything
    unexpected is refused; claim contents are left to the verifier."""
    try:
        pairs = parse_qsl(body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                          errors="strict", max_num_fields=60)
    except ValueError as e:
        raise HTTPException(422, "The form could not be read.") from e
    form = dict(pairs)
    if len(form) != len(pairs) or not form.keys() <= {"scenario", "inject", "claim_type", "scope"} | FIELDS:
        raise HTTPException(422, "The form has repeated or unknown fields.")
    scenario, inject = form.get("scenario"), form.get("inject")
    if scenario not in SCENARIOS or inject not in INJECTIONS:
        raise HTTPException(422, "Choose one of the listed scenarios and false-claim options.")
    scope = form.get("scope", "adaptive")
    if scope not in TOOL_CHOICES:
        raise HTTPException(422, "Choose one of the listed tool options.")
    if inject != "custom":
        planted = false_claims(incident_for(SCENARIOS[scenario])) if inject == "preset" else []
        return Selection(scenario, inject, scope=scope), planted
    kind = form.get("claim_type")
    if kind not in TEMPLATES:
        raise HTTPException(422, "Choose one of the listed kinds of claim.")
    try:
        claim = custom_claim(kind, form)
    except KeyError as e:
        raise HTTPException(422, "Some fields for this kind of claim are missing.") from e
    values = {name: form[name] for name in FIELDS & form.keys()}
    return Selection(scenario, inject, kind, values, scope), [claim]


async def _run_page(request: Request, prepare) -> HTMLResponse:
    """Run a stub incident and render it, or render why it did not run."""
    try:
        _check_demo_token(request)
        selection, alert, options = await prepare()
        claims = options.get("extra_claims") or []
        _check_visitor_runs(request)
        report = await run_in_threadpool(_run_guarded, alert, "stub", **options)
    except HTTPException as e:
        return _html(render_error(e.status_code, e.detail), e.status_code, e.headers)
    try:
        trace = await run_in_threadpool(tracing.get_trace, report["trace_id"])
    except sqlite3.Error:
        _LOG.exception("Could not read trace %s", report["trace_id"])
        trace = None
    return _html(render_report_page(report, selection, trace,
                                    {claim.id: claim.text for claim in claims}))


@app.post("/demo/run", response_class=HTMLResponse)
async def demo_run(request: Request):
    async def prepare():
        return Selection(inject="none"), BASE_ALERT, {}
    return await _run_page(request, prepare)


@app.post("/demo/inject", response_class=HTMLResponse)
async def demo_inject(request: Request):
    async def prepare():
        return Selection(inject="preset"), BASE_ALERT, {"extra_claims": false_claims()}
    return await _run_page(request, prepare)


@app.post("/workspace/run", response_class=HTMLResponse)
async def workspace_run(request: Request):
    async def prepare():
        media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type != "application/x-www-form-urlencoded":
            raise HTTPException(415, "Send the workspace form as application/x-www-form-urlencoded.")
        selection, claims = _parse_form(await _read_body(request, _MAX_FORM))
        alert, inject, failure_point = alert_for(SCENARIOS[selection.scenario])
        alert["diagnostic_scope"] = selection.scope
        return selection, alert, {"extra_claims": claims, "inject": inject, "failure_point": failure_point,
                                  "incident": incident_for(SCENARIOS[selection.scenario])}
    return await _run_page(request, prepare)


@app.get("/workspace/run")
def workspace_run_link():
    return RedirectResponse("/", status_code=303)


@app.post("/run")
async def run(request: Request, incident: str = DEFAULT_INCIDENT):
    provider = os.environ.get("LLM_PROVIDER", "stub").lower()
    token = os.environ.get("RUN_API_TOKEN")
    if provider != "stub" and not token:
        raise HTTPException(503, "Live inference requires a configured run token")
    if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid run token required", headers={"WWW-Authenticate": "Bearer"})
    if incident not in INCIDENTS:
        raise HTTPException(422, f"Unknown incident. Choose one of {', '.join(INCIDENTS)}.")
    alert = await _read_alert(request)
    _check_visitor_runs(request)
    return await run_in_threadpool(_run_guarded, alert, provider, incident=incident)


@app.exception_handler(sqlite3.Error)
def storage_unavailable(_, error: sqlite3.Error):
    _LOG.error("Trace storage could not be read", exc_info=error)
    return JSONResponse({"error": "trace storage unavailable"}, status_code=503,
                        headers={"Retry-After": "5"})


@app.get("/traces")
def traces():
    return {"traces": tracing.list_traces()}


@app.get("/traces/{trace_id}")
def one_trace(trace_id: str):
    t = tracing.get_trace(trace_id)
    if t is None:
        return JSONResponse({"error": "unknown trace"}, status_code=404)
    return t
