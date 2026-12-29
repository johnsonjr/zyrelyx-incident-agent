"""Container defaults, and the smoke check run against a live server."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs

import pytest
import uvicorn
import yaml

import app.server as server
from scripts import smoke_check

ROOT = Path(__file__).parent.parent
SMOKE = ROOT / "scripts" / "smoke_check.py"


def _dockerfile():
    """(instruction, arguments) pairs, with continuations joined and comments dropped."""
    text = re.sub(r"(?m)^\s*#.*\n", "", (ROOT / "Dockerfile").read_text()).replace("\\\n", " ")
    return [tuple(line.split(None, 1)) for line in text.splitlines() if line.strip()]


def _arguments(name):
    return [arguments for instruction, arguments in _dockerfile() if instruction == name]


def _service():
    config = yaml.safe_load((ROOT / "compose.yaml").read_text())
    assert list(config["services"]) == ["app"]
    return config, config["services"]["app"]


def _probe():
    return json.loads(_arguments("HEALTHCHECK")[0].split("CMD", 1)[1])


# ---------------------------------------------------------------- files


def test_image_defaults_to_the_free_stub_without_a_token():
    env = dict(pair.split("=", 1) for line in _arguments("ENV") for pair in line.split())
    assert env == {"LLM_PROVIDER": "stub", "TRACE_DB_PATH": "/data/traces.db"}
    assert not _arguments("ARG")


def test_image_is_slim_portable_and_serves_on_8080():
    assert _arguments("FROM") == ["python:3.12-slim"]
    assert _arguments("EXPOSE") == ["8080"]
    assert json.loads(_arguments("CMD")[0]) == [
        "uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8080"]


def test_image_runs_as_a_user_that_owns_only_the_data_directory():
    steps = _dockerfile()
    user = steps.index(("USER", "app"))
    assert _arguments("USER") == ["app"]
    assert user > max(i for i, (name, _) in enumerate(steps) if name in ("RUN", "COPY"))
    setup = next(run for run in _arguments("RUN") if "useradd" in run)
    assert "--uid 10001" in setup and "install -d -o app -g app /data" in setup
    assert not [copy for copy in _arguments("COPY") if "--chown" in copy]


def test_build_context_lists_only_what_the_image_copies():
    rules = [line for line in (ROOT / ".dockerignore").read_text().splitlines()
             if line and not line.startswith("#")]
    assert rules[0] == "*"
    allowed = {rule[1:] for rule in rules if rule.startswith("!")}
    assert allowed == {copy.split()[0].rstrip("/") for copy in _arguments("COPY")}
    last_allowed = max(i for i, rule in enumerate(rules) if rule.startswith("!"))
    assert {"**/__pycache__", "**/.env*"} <= set(rules[last_allowed + 1:])


def test_local_env_files_stay_out_of_uploads_and_commits():
    for name in (".gcloudignore", ".gitignore"):
        assert {".env", ".env.*"} <= set((ROOT / name).read_text().splitlines()), name


def test_compose_fixes_the_stub_and_passes_nothing_from_the_host():
    _, service = _service()
    assert service["environment"] == {"LLM_PROVIDER": "stub", "TRACE_DB_PATH": "/data/traces.db"}
    assert "env_file" not in service and "secrets" not in service
    assert "$" not in (ROOT / "compose.yaml").read_text()


def test_compose_serves_locally_restarts_and_keeps_traces():
    config, service = _service()
    assert service["ports"] == ["127.0.0.1:8080:8080"]
    assert service["restart"] == "unless-stopped"
    assert service["volumes"] == ["traces:/data"] and "traces" in config["volumes"]
    assert service["read_only"] is True and service["cap_drop"] == ["ALL"]
    assert "platform" not in service
    assert Path(service["environment"]["TRACE_DB_PATH"]).parent == Path("/data")


def test_compose_caps_what_a_flood_can_use():
    _, service = _service()
    assert service["mem_limit"] == "512m" and service["cpus"] == "1.0"
    # 40 worker threads, the server's own and the health check must all fit.
    assert service["pids_limit"] == 64
    assert service["tmpfs"] == ["/tmp:size=32m,noexec,nosuid"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert "user" not in service and "privileged" not in service  # the image's UID 10001 stays


def test_compose_and_image_share_one_healthcheck():
    _, service = _service()
    assert service["healthcheck"]["test"] == ["CMD", *_probe()]


# ---------------------------------------------------------------- live server


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live():
    port = _free_port()
    running = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port,
                                            log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not running.started:
        assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    running.should_exit = True
    thread.join(10)
    assert not thread.is_alive()


@pytest.fixture(autouse=True)
def clean_server(monkeypatch):
    monkeypatch.delenv("RUN_API_TOKEN", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "stub")


def _smoke(*args):
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    return subprocess.run([sys.executable, str(SMOKE), *args], capture_output=True, text=True,
                          timeout=60, env=env)


def test_smoke_check_passes_on_a_healthy_server(live):
    result = _smoke(live + "/")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("PASS") == 5 and "All 5 checks passed" in result.stdout
    assert re.search(r"trace [0-9a-f]{32}", result.stdout)


def test_smoke_check_fails_when_judges_would_need_a_token(live, monkeypatch):
    monkeypatch.setenv("RUN_API_TOKEN", "example")
    result = _smoke(live)
    assert result.returncode == 1
    assert "FAIL  POST /run: RuntimeError: HTTP 401" in result.stdout
    assert "FAIL  False claims: RuntimeError: HTTP 401" in result.stdout


def test_smoke_check_fails_on_a_live_provider_without_running_it(live, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    asked, get_client = [], server.get_client
    monkeypatch.setattr(server, "get_client", lambda name: asked.append(name) or get_client(name))
    result = _smoke(live)
    assert result.returncode == 1 and "FAIL  POST /run: RuntimeError: HTTP 503" in result.stdout
    assert asked == ["stub"] * 3  # the workspace runs; /run was refused first


def test_smoke_check_fails_when_nothing_is_listening():
    result = _smoke(f"http://127.0.0.1:{_free_port()}")
    assert result.returncode == 1 and result.stdout.count("FAIL") == 5


@pytest.mark.parametrize("args", [["localhost:8080"], ["http://a", "http://b"], ["file:///etc"]])
def test_smoke_check_refuses_bad_arguments(args):
    assert _smoke(*args).returncode == 2


REPORT = {"provider": "stub", "claims_shipped": [1], "outcome": "cause_confirmed", "trace_id": "t"}
GOOD = {
    "/health": '{"status": "ok"}', "/": smoke_check.STUB_BADGE, "/run": json.dumps(REPORT),
    "/traces/t": '{"spans": [{"name": "incident.run"}]}', "/contrast": smoke_check.CONTRAST,
    "s01 preset": smoke_check.STUB_BADGE + smoke_check.CAUGHT,
    "s01 custom": smoke_check.STUB_BADGE + smoke_check.REJECTED,
    "s11 custom": smoke_check.STUB_BADGE + smoke_check.SHIPPED,
}


@pytest.mark.parametrize("path, body, failures", [
    (None, None, 0),
    ("/health", '{"status": "starting"}', 1),
    ("/health", "<html>Log in to continue</html>", 1),
    ("/", "<h1>Welcome</h1>", 1),
    ("/run", json.dumps({**REPORT, "provider": "openrouter"}), 1),
    ("/run", json.dumps({**REPORT, "claims_shipped": []}), 1),
    ("/run", json.dumps({**REPORT, "outcome": "cause_not_confirmed"}), 1),
    ("/run", "{}", 1),
    ("/run", "[]", 1),
    ("/traces/t", '{"spans": []}', 1),
    ("/contrast", "<h1>Welcome</h1>", 1),
    ("s01 preset", smoke_check.STUB_BADGE + "2 of 3 injected claims were rejected", 1),
    ("s01 preset", smoke_check.CAUGHT, 1),
    ("s01 custom", smoke_check.STUB_BADGE + smoke_check.SHIPPED, 1),  # shipped where it is false
    ("s11 custom", smoke_check.STUB_BADGE + smoke_check.REJECTED, 1),  # rejected where it is true
])
def test_smoke_check_fails_on_any_wrong_answer(monkeypatch, capsys, path, body, failures):
    pages = {**GOOD, **({path: body} if path else {})}

    def fetch(url, data=None):
        form = parse_qs((data or b"").decode())
        return pages[f"{form['scenario'][0]} {form['inject'][0]}" if form else url.removeprefix("http://demo")]

    monkeypatch.setattr(smoke_check, "fetch", fetch)
    assert smoke_check.main(["http://demo"]) == (1 if failures else 0)
    assert capsys.readouterr().out.count("FAIL") == failures


def test_healthcheck_command_follows_the_server(live):
    def probe(base):
        command = [part.replace("http://127.0.0.1:8080", base) for part in _probe()]
        assert command != _probe()
        return subprocess.run([sys.executable, *command[1:]], capture_output=True).returncode
    assert probe(live) == 0
    assert probe(live + "/missing") != 0
    assert probe(f"http://127.0.0.1:{_free_port()}") != 0
