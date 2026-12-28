"""HTTP surface: the incident workspace, run endpoints and trace reads."""
from __future__ import annotations

import asyncio
import hmac
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import settings, tracing
from .limits import CapacityError, build_limiter
from .llm import LLMError, get_client, strict_loads
from .pipeline import BASE_ALERT, run_incident
from .routing import SCOPES
from .scenarios import DECOYS, catalog
from .telemetry import INCIDENTS
from .verifier import Claim, valid_claim_container

_STATIC = Path(__file__).parent / "static"
_INDEX = (_STATIC / "index.html").read_text(encoding="utf-8")
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
_MAX_BODY = 8192
_MAX_PLANTED = 12
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CLAIM_FIELDS = {"text", "kind", "citations", "facts"}

CATALOG = catalog()
LIMITER = build_limiter(tracing.STORE.path,
                        settings.positive_int("MAX_RUNS_PER_MINUTE", 15),
                        settings.positive_int("MAX_ACTIVE_RUNS", 2))

app = FastAPI(title="Verified Incident Response")
app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/", response_class=HTMLResponse)
def home():
    return HTMLResponse(_INDEX, headers={"Content-Security-Policy": _CSP})


@app.get("/health")
def health():
    return {"status": "ok", "provider": settings.provider(),
            "run_token_required": bool(settings.text("RUN_API_TOKEN")),
            "trace_store": tracing.STORE.kind, "run_limit_store": LIMITER.kind}


async def _read_json(request: Request) -> dict:
    """Read a bounded JSON object. An empty body reads as {}."""
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_BODY:
                    raise HTTPException(413, "Request body too large")
                body.extend(chunk)
    except TimeoutError as e:
        raise HTTPException(408, "Request body timed out") from e
    if not body:
        return {}
    try:
        data = strict_loads(bytes(body))
    except ValueError as e:
        raise HTTPException(422, "Body must be a JSON object") from e
    if not isinstance(data, dict):
        raise HTTPException(422, "Body must be a JSON object")
    return data


def _check_alert(alert: dict) -> dict:
    for key in ("service", "severity", "signal", "source", "raw"):
        if key in alert and (not isinstance(alert[key], str) or len(alert[key]) > 2000):
            raise HTTPException(422, f"Invalid {key}")
    for key, allowed in (("diagnostic_scope", SCOPES), ("incident", INCIDENTS)):
        if key in alert and (not isinstance(alert[key], str) or alert[key] not in allowed):
            raise HTTPException(422, f"Invalid {key}. Use one of: {', '.join(allowed)}")
    if "window" in alert:
        window = alert["window"]
        if (not isinstance(window, list) or len(window) != 2
                or not all(isinstance(t, str) and _HHMM.fullmatch(t) for t in window)
                or window[0] > window[1]):
            raise HTTPException(422, "Invalid alert window")
    return alert


def _check_planted(raw) -> list[Claim]:
    if not isinstance(raw, list) or len(raw) > _MAX_PLANTED:
        raise HTTPException(422, f"claims must be a list of at most {_MAX_PLANTED}")
    planted = []
    for i, entry in enumerate(raw, 1):
        if (not isinstance(entry, dict) or entry.keys() != _CLAIM_FIELDS
                or not valid_claim_container(**entry)):
            raise HTTPException(
                422, f"Claim {i} needs text, kind, citations (a list) and facts (an object)")
        planted.append(Claim(id=f"planted-{i}", **entry))
    return planted


def _authorize(request: Request, provider: str):
    token = settings.text("RUN_API_TOKEN")
    if provider != "stub" and not token:
        raise HTTPException(503, "Live inference requires a configured run token")
    if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid run token required", headers={"WWW-Authenticate": "Bearer"})


def _run_guarded(alert: dict, provider: str, **options) -> dict:
    try:
        with LIMITER.slot():
            return run_incident(alert, client=get_client(provider), **options)
    except CapacityError as e:
        raise HTTPException(429, "Incident run capacity reached",
                            headers={"Retry-After": str(e.retry_after)}) from e
    except LLMError as e:
        raise HTTPException(503, "Incident provider unavailable") from e


@app.post("/run")
async def run(request: Request):
    """Run an alert with the configured provider."""
    provider = settings.provider()
    _authorize(request, provider)
    alert = _check_alert(await _read_json(request)) or BASE_ALERT
    return await run_in_threadpool(_run_guarded, alert, provider)


@app.get("/demo/catalog")
def demo_catalog():
    return {"scenarios": [{"id": key, "name": entry["name"], "alert": entry["alert"]}
                          for key, entry in CATALOG.items()],
            "scopes": list(SCOPES),
            "decoys": [{"id": c.id, "text": c.text, "kind": c.kind, "citations": c.citations,
                        "facts": c.facts} for c in DECOYS]}


@app.post("/demo/run")
async def demo_run(request: Request):
    """Run a catalog scenario on the stub, optionally with planted claims.
    Always deterministic and free, whatever provider /run is set to."""
    _authorize(request, "stub")
    body = await _read_json(request)
    if unknown := body.keys() - {"scenario", "diagnostic_scope", "claims"}:
        raise HTTPException(422, f"Unknown field: {sorted(unknown)[0][:40]}")
    key = body.get("scenario", next(iter(CATALOG)))
    if not isinstance(key, str) or key not in CATALOG:
        raise HTTPException(422, "Unknown scenario")
    entry = CATALOG[key]
    alert = dict(entry["alert"])
    if "diagnostic_scope" in body:
        alert["diagnostic_scope"] = body["diagnostic_scope"]
    return await run_in_threadpool(
        _run_guarded, _check_alert(alert), "stub", inject=entry["inject"],
        failure_point=entry["failure_point"],
        extra_claims=_check_planted(body.get("claims", [])))


@app.get("/traces")
def traces():
    return {"traces": tracing.list_traces()}


@app.get("/traces/{trace_id}")
def one_trace(trace_id: str):
    t = tracing.get_trace(trace_id)
    if t is None:
        return JSONResponse({"error": "unknown trace"}, status_code=404)
    return t
