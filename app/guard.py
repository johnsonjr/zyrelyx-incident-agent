"""Protections around every request: headers, a body size cap and a request limit.

They are plain ASGI wrappers, so refusals and crashes carry the headers too.
"""
from __future__ import annotations

import math
import time
from collections import Counter
from ipaddress import IPv6Address, IPv6Network, ip_address

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 64 * 1024
WINDOW_S = 60
# A page view is about four requests. The total is higher than one visitor's
# share, so a single bot is refused long before it can use up everyone's.
PER_VISITOR = 300
TOTAL = 1200
# All visitors share 120 stub runs a minute (see limits.py), so one gets a quarter.
RUNS_PER_VISITOR = 30

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # No inline script or style is used, so none is allowed to run.
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                                "frame-ancestors 'none'; form-action 'self'"),
}
# FastAPI's API pages load their code from a CDN and start it inline. Used only
# for those pages, and only when they are turned on.
API_DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
                "font-src https://fonts.gstatic.com; worker-src blob:; "
                "img-src 'self' data: https://fastapi.tiangolo.com https://cdn.redoc.ly; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class SecurityHeaders:
    """Outermost, and answers crashes itself: Starlette's own 500 page is sent
    from outside all added middleware and would have no headers."""

    def __init__(self, app: ASGIApp, csp_by_path: dict[str, str] | None = None):
        self.app, self.csp_by_path = app, csp_by_path or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                if scope["path"] in self.csp_by_path:
                    headers["Content-Security-Policy"] = self.csp_by_path[scope["path"]]
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            if not started:
                await PlainTextResponse("Internal Server Error", 500)(scope, receive, send_with_headers)
            raise  # the server logs it


def visitor(scope: Scope) -> str:
    """Who to count a request against. The last X-Forwarded-For entry is the one
    written by the nearest proxy; Tailscale Funnel replaces the whole header, so
    a visitor cannot choose it. Without a proxy it is the connecting address."""
    forwarded = Headers(scope=scope).getlist("x-forwarded-for")
    address = (forwarded[-1].rpartition(",")[2].strip() if forwarded
               else (scope.get("client") or ("",))[0])
    try:
        ip = ip_address(address)
    except ValueError:
        return "unknown"
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        # One connection usually owns a whole /64 and can use any address in it.
        return str(IPv6Network((int(ip), 64), strict=False))
    return str(ip)


class RequestLimiter:
    """Requests per fixed minute, per visitor and in total. Refused requests are
    not counted, so TOTAL also bounds how many visitors are remembered. Kept in
    memory and used only from the event loop, so it needs no lock."""

    def __init__(self, per_visitor: int = PER_VISITOR, total: int = TOTAL):
        self.per_visitor, self.total = per_visitor, total
        self.reset()

    def reset(self) -> None:
        self._started, self._count, self._visitors = time.monotonic(), 0, Counter()

    def wait(self, who: str) -> int:
        """Count one request. Returns 0, or the seconds until it would be allowed."""
        if time.monotonic() - self._started >= WINDOW_S:
            self.reset()
        if self._count >= self.total or self._visitors[who] >= self.per_visitor:
            return max(1, math.ceil(self._started + WINDOW_S - time.monotonic()))
        self._count += 1
        self._visitors[who] += 1
        return 0


class RateLimit:
    def __init__(self, app: ASGIApp, limiter: RequestLimiter, exempt: frozenset[str] = frozenset()):
        self.app, self.limiter, self.exempt = app, limiter, exempt

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in self.exempt:
            wait = self.limiter.wait(visitor(scope))
            if wait:
                refusal = JSONResponse({"detail": f"Too many requests. Try again in {wait} seconds."},
                                       429, {"Retry-After": str(wait)})
                return await refusal(scope, receive, send)
        await self.app(scope, receive, send)


class BodyLimit:
    """Refuses a declared oversized body unread, and stops reading one that
    turns out to be oversized. Routes may set lower limits of their own."""

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY):
        self.app, self.limit = app, limit

    def _declared_too_large(self, scope: Scope) -> bool:
        try:
            return int(Headers(scope=scope).get("content-length", "0")) > self.limit
        except ValueError:
            return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if self._declared_too_large(scope):
            refusal = JSONResponse({"detail": "Request body too large"}, 413)
            return await refusal(scope, receive, send)
        read = 0

        async def limited_receive() -> Message:
            nonlocal read
            message = await receive()
            read += len(message.get("body", b""))
            if read > self.limit:
                raise HTTPException(413, "Request body too large")
            return message

        await self.app(scope, limited_receive, send)
