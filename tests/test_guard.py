"""Public hosting protections: headers, API pages, robots.txt, body size and request limits."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.server as server
from app import guard
from app.guard import MAX_BODY, BodyLimit, RequestLimiter, visitor

client = TestClient(server.app)
ROOT = Path(__file__).parent.parent
FORM = {"scenario": "s01", "inject": "preset"}
HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
}


def _from(address):
    return {"x-forwarded-for": address}


def _assert_headers(response):
    for name, value in HEADERS.items():
        assert response.headers.get_list(name) == [value], name


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: now[0])
    server.REQUESTS.reset()
    server.VISITOR_RUNS.reset()
    yield now
    monkeypatch.undo()
    server.REQUESTS.reset()
    server.VISITOR_RUNS.reset()


# ---------------------------------------------------------------- headers


@pytest.mark.parametrize("method, path, data, status", [
    ("GET", "/", None, 200), ("GET", "/health", None, 200), ("GET", "/robots.txt", None, 200),
    ("GET", "/traces", None, 200), ("GET", "/traces/missing", None, 404),
    ("GET", "/static/workspace.js", None, 200), ("GET", "/static/missing", None, 404),
    ("GET", "/wp-login.php", None, 404), ("PUT", "/run", None, 405),
    ("POST", "/run", None, 200), ("POST", "/workspace/run", FORM, 200),
    ("POST", "/workspace/run", {"scenario": "x"}, 422), ("POST", "/demo/inject", None, 200),
])
def test_every_response_has_the_security_headers(method, path, data, status):
    response = client.request(method, path, data=data)
    assert response.status_code == status
    _assert_headers(response)


def test_redirects_have_the_security_headers():
    response = client.get("/workspace/run", follow_redirects=False)
    assert response.status_code == 303
    _assert_headers(response)


def test_a_crash_has_the_headers_hides_the_error_and_reaches_the_log(monkeypatch):
    def crash():
        raise RuntimeError("internal detail")
    monkeypatch.setattr(server, "render_home", crash)
    response = TestClient(server.app, raise_server_exceptions=False).get("/")
    assert response.status_code == 500 and response.text == "Internal Server Error"
    _assert_headers(response)
    with pytest.raises(RuntimeError, match="internal detail"):
        client.get("/")


# ---------------------------------------------------------------- scanners


def test_robots_txt_turns_crawlers_away():
    response = client.get("/robots.txt")
    assert response.text == "User-agent: *\nDisallow: /\n"
    assert response.headers["content-type"].startswith("text/plain")


def _served_with(setting):
    """Status and policy of the API pages in a new process with ENABLE_API_DOCS set."""
    env = {k: v for k, v in os.environ.items() if k not in ("ENABLE_API_DOCS", "TRACE_DB_PATH")}
    code = """
import json
from fastapi.testclient import TestClient
import app.server
client = TestClient(app.server.app)
print(json.dumps({path: [r.status_code, r.headers["content-security-policy"]]
                  for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/")
                  for r in [client.get(path)]}))
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60,
                          env=env if setting is None else {**env, "ENABLE_API_DOCS": setting})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("setting", [None, "", "0", "false", "true"])
def test_api_pages_are_off_unless_set_to_exactly_1(setting):
    served = _served_with(setting)
    assert served.pop("/")[0] == 200
    assert {status for status, _ in served.values()} == {404}
    assert {policy for _, policy in served.values()} == {HEADERS["content-security-policy"]}


def test_api_pages_can_be_turned_on_without_loosening_other_pages():
    served = _served_with("1")
    assert {status for status, _ in served.values()} == {200}
    for path, (_, policy) in served.items():
        if path in ("/docs", "/redoc"):  # their code comes from a CDN
            assert "https://cdn.jsdelivr.net" in policy and "frame-ancestors 'none'" in policy
        else:
            assert policy == HEADERS["content-security-policy"]


# ---------------------------------------------------------------- body size


@pytest.mark.parametrize("method, path", [
    ("POST", "/run"), ("POST", "/workspace/run"), ("POST", "/demo/run"), ("POST", "/demo/inject"),
    ("POST", "/missing"), ("GET", "/"), ("GET", "/health")])
def test_oversized_bodies_are_refused_everywhere(method, path, monkeypatch):
    monkeypatch.setattr(server, "run_incident", lambda *_, **__: pytest.fail("a run started"))
    response = client.request(method, path, content=b"x" * (MAX_BODY + 1))
    assert response.status_code == 413
    _assert_headers(response)


@pytest.mark.parametrize("path", ["/run", "/workspace/run"])
def test_streamed_oversized_bodies_are_refused(path):
    response = client.post(path, content=(b"x" * 8192 for _ in range(1000)),
                           headers={"content-type": "application/x-www-form-urlencoded"})
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


def _echo():
    app = FastAPI()
    app.add_middleware(BodyLimit)

    @app.post("/")
    async def size(request: Request):
        return len(await request.body())
    return TestClient(app)


@pytest.mark.parametrize("streamed", [True, False])
def test_the_cap_is_exactly_64_kb_for_routes_with_no_limit_of_their_own(streamed):
    assert MAX_BODY == 65536
    for size, status in ((MAX_BODY, 200), (MAX_BODY + 1, 413)):
        content = iter([b"x" * 60000, b"x" * (size - 60000)]) if streamed else b"x" * size
        response = _echo().post("/", content=content)
        assert response.status_code == status
        assert response.json() == (size if status == 200 else {"detail": "Request body too large"})


def test_an_unreadable_content_length_is_refused():
    assert _echo().post("/", content=b"x", headers={"content-length": "lots"}).status_code == 413


# ---------------------------------------------------------------- alerts the server can't echo back


@pytest.mark.parametrize("body", [
    b'{"summary": "\\ud800"}', b'{"\\udfff": 1}', b'{"a": [{"b": "x\\ud83d"}]}',
    b'{"a": ' + b"[" * 3000 + b"]" * 3000 + b"}", b'{"a": ' * 21 + b"1" + b"}" * 21,
    b"[" * 8000, b'{"a": NaN}', b'{"a": 1e999}', b'"text"', b"\xff",
])
def test_alerts_that_would_crash_a_run_are_refused_before_it_starts(body, monkeypatch):
    monkeypatch.setattr(server, "run_incident", lambda *_, **__: pytest.fail("a run started"))
    response = client.post("/run", content=body)
    assert response.status_code == 422
    _assert_headers(response)


def test_ordinary_nested_and_non_latin_alerts_still_run():
    alert = {"service": "payments-api", "summary": "\u652f\u6255\u5931\u6557 \U0001f525", "labels": {"team": ["db", {"tier": 1}]}}
    assert client.post("/run", json=alert).status_code == 200


# ---------------------------------------------------------------- request limit


def test_limits_leave_room_for_judges():
    assert (server.REQUESTS.per_visitor, server.REQUESTS.total) == (300, 1200)
    assert server.VISITOR_RUNS.per_visitor == 30


def test_a_scraper_is_refused_while_a_judge_and_the_health_check_carry_on(clock):
    bot, judge = _from("203.0.113.9"), _from("198.51.100.4")
    paths = ["/", "/traces", "/traces/missing", "/static/workspace.css", "/workspace/run", "/missing"]
    for i in range(300):
        assert client.get(paths[i % 6], headers=bot, follow_redirects=False).status_code != 429
    clock[0] += 17.5
    for path in paths:
        refused = client.get(path, headers=bot, follow_redirects=False)
        assert refused.status_code == 429 and refused.headers["retry-after"] == "43"
        assert refused.json() == {"detail": "Too many requests. Try again in 43 seconds."}
        _assert_headers(refused)
    assert client.post("/run", headers=bot).status_code == 429
    assert client.get("/health", headers=bot).status_code == 200
    assert client.get("/", headers=judge).status_code == 200
    assert client.post("/workspace/run", data=FORM, headers=judge).status_code == 200
    clock[0] += 43
    assert client.get("/", headers=bot).status_code == 200


def test_one_visitor_cannot_use_up_the_runs_everyone_shares(clock):
    bot, judge = _from("203.0.113.9"), _from("198.51.100.4")
    routes = [("/run", None), ("/demo/run", None), ("/demo/inject", None), ("/workspace/run", FORM)]
    for i in range(120):
        path, data = routes[i % 4]
        assert client.post(path, data=data, headers=bot).status_code == (200 if i < 30 else 429)
    clock[0] += 20
    for path, data in routes:
        refused = client.post(path, data=data, headers=bot)
        assert refused.status_code == 429 and refused.headers["retry-after"] == "40"
        assert "Too many runs from your address in the last minute. Try again in 40 seconds." in refused.text
        assert ("That run did not start" in refused.text) == (path != "/run")
        assert client.post(path, data=data, headers=judge).status_code == 200
    assert client.get("/traces", headers=bot).status_code == 200
    clock[0] += 40
    assert client.post("/run", headers=bot).status_code == 200


def test_refused_forms_do_not_use_up_a_visitors_runs(monkeypatch):
    monkeypatch.setattr(server.VISITOR_RUNS, "per_visitor", 1)
    for _ in range(3):
        assert client.post("/workspace/run", data={"scenario": "x"}).status_code == 422
        assert client.post("/run", content=b"[]").status_code == 422
    assert client.post("/run").status_code == 200
    assert client.post("/run").status_code == 429


def test_health_checks_are_never_limited_or_counted(monkeypatch):
    monkeypatch.setattr(server.REQUESTS, "per_visitor", 1)
    assert {client.get("/health").status_code for _ in range(20)} == {200}
    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 429


def test_many_addresses_share_the_total_and_memory_stays_bounded(clock):
    limiter = RequestLimiter()
    waits = [limiter.wait(f"10.0.{i // 256}.{i % 256}") for i in range(5000)]
    assert waits.count(0) == limiter.total and max(waits) == 60
    assert len(limiter._visitors) <= limiter.total
    clock[0] += 60
    assert limiter.wait("10.9.9.9") == 0 and len(limiter._visitors) == 1


@pytest.mark.parametrize("forwarded, peer, expected", [
    ([], "192.168.65.1", "192.168.65.1"),
    (["203.0.113.9"], "172.17.0.1", "203.0.113.9"),
    (["1.2.3.4, 203.0.113.9"], "172.17.0.1", "203.0.113.9"),  # the first hop can be made up
    (["1.2.3.4", "203.0.113.9"], "172.17.0.1", "203.0.113.9"),
    (["2001:db8:1:2:aaaa::1"], "172.17.0.1", "2001:db8:1:2::/64"),
    (["2001:db8:1:2:bbbb::2"], "172.17.0.1", "2001:db8:1:2::/64"),
    (["::ffff:203.0.113.9"], "172.17.0.1", "203.0.113.9"),
    (["x" * 5000], "172.17.0.1", "unknown"),
    ([""], "172.17.0.1", "unknown"),
])
def test_visitors_are_told_apart_by_the_address_the_proxy_wrote(forwarded, peer, expected):
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    assert visitor({"type": "http", "headers": headers, "client": (peer, 1)}) == expected


def test_a_visitor_without_an_address_is_still_limited():
    assert visitor({"type": "http", "headers": [], "client": None}) == "unknown"
