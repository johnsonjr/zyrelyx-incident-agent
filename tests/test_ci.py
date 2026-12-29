"""CI must gate pull requests, stay on the stub and never hide a failure."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
TEXT = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
CI = yaml.safe_load(TEXT)


def _commands(job):
    return "\n".join(step.get("run", "") for step in CI["jobs"][job]["steps"])


def test_ci_runs_for_main_and_its_pull_requests():
    triggers = CI[True]  # YAML 1.1 reads the key "on" as a boolean
    assert triggers == {"push": {"branches": ["main"]}, "pull_request": {"branches": ["main"]}}


def test_ci_is_stub_only_and_uses_no_secrets():
    assert CI["env"] == {"LLM_PROVIDER": "stub"}
    assert CI["permissions"] == {"contents": "read"}
    assert not re.search(r"\$\{\{[^}]*\bsecrets\b", TEXT) and "API_KEY" not in TEXT


def test_ci_never_hides_a_failure():
    assert "||" not in TEXT and "continue-on-error" not in TEXT and "set +e" not in TEXT
    assert CI["defaults"]["run"]["shell"] == "bash"  # turns on pipefail
    conditions = {step["name"]: step["if"] for job in CI["jobs"].values()
                  for step in job["steps"] if "if" in step}
    assert conditions == {"Container logs": "failure()", "Clean up": "always()"}


def test_every_gate_is_present():
    for command in ("python -m pytest", "eval.run_eval --provider stub --suite v3",
                    "eval.run_eval --provider stub --suite v2", "eval.run_eval --provider stub --suite v1",
                    "eval.breaker", "eval.oracle", "eval.live_run --check", "eval.bench_latency"):
        assert command in _commands("test")
    for command in ("docker compose up --build --detach --wait", "scripts/smoke_check.py",
                    "/traces/$trace_id", "docker compose down --volumes", "--platform linux/arm64"):
        assert command in _commands("container")


def test_image_installs_no_test_tools():
    def names(file):
        return {line.split("==")[0].lower() for line in (ROOT / file).read_text().splitlines()
                if "==" in line}
    runtime, dev = names("requirements.txt"), names("requirements-dev.txt")
    assert {"pytest", "httpx"} <= dev and not runtime & dev
    assert "-r requirements.txt" in (ROOT / "requirements-dev.txt").read_text().splitlines()
    assert "requirements-dev" not in (ROOT / "Dockerfile").read_text()
