"""The docs must match the build: dates, license, links and measured numbers."""
import json
import re
from pathlib import Path

import pytest

from app.causes import RULES
from app.contrast import verdicts
from app.demo import false_claims
from app.llm import LLMClient
from app.pipeline import run_incident
from app.scenarios import alert_for

ROOT = Path(__file__).parent.parent
DOCS = sorted(p for p in ROOT.rglob("*.md")
              if not {".venv", ".pytest_cache", "node_modules"} & set(p.relative_to(ROOT).parts))
# Records of v1, kept as written under a note that says so.
HISTORICAL = {"CODEX_QA_REPORT.md", "RECORDING_NOTES.md"}
STALE = re.compile(
    r"Dec(?:ember)? 1\s*[–-]\s*7\b|sprint window|feature/judge-demo|qa/remediation-sprint"
    r"|run\.app|johnons-macbook|silicon-bivouac|My First Project|has NOT been run yet|pending an authorized"
    r"|\b30 of 30\b|\b30 current tests\b")


def _text(name):
    return (ROOT / name).read_text()


def test_the_docs_are_found():
    assert {"README.md", "DEVPOST_STORY.md", "THIRD_PARTY.md", "CHECKPOINT.md"} <= {p.name for p in DOCS}


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_stale_wording_or_broken_links(path):
    text = path.read_text()
    assert not STALE.findall(text)
    for target in re.findall(r"\]\((?!https?:|#|mailto:)([^)#\s]+)", text):
        assert (path.parent / target).exists(), target


def test_historical_records_say_so():
    for path in DOCS:
        if path.name in HISTORICAL:
            assert "**Historical record.**" in path.read_text()[:400]


@pytest.mark.parametrize("name", ["README.md", "DEVPOST_STORY.md", "THIRD_PARTY.md"])
def test_window_backup_and_license_agree(name):
    text = " ".join(_text(name).split())
    assert "Dec 1–31, 2026" in text and "backup/submitted-v1-2026-12-05" in text
    assert "Apache License 2.0 (Apache-2.0)" in text and "LICENSE" in text
    assert "Apache License" in _text("LICENSE")[:200]


def test_judges_can_find_the_live_demo():
    for name in ("README.md", "DEVPOST_STORY.md"):
        assert "https://zyrelyx-demo.tailfd8ca3.ts.net" in _text(name)[:900], name
    for name in ("DEVPOST_READINESS.md", "DEMO_SCRIPT.md", "docs/LOCAL_HOSTING.md", "evidence/DEPLOYMENT.md"):
        assert "https://zyrelyx-demo.tailfd8ca3.ts.net" in _text(name), name


def test_the_docs_say_what_is_planted_and_what_the_old_video_shows():
    story, readme = (" ".join(_text(name).split()) for name in ("DEVPOST_STORY.md", "README.md"))
    assert "deterministic stub, not a live model" in story.split("## The problem")[0]
    assert "deterministic stub, not a model" in readme.split("## Links")[0]
    for text in (story, readme):
        for mention in re.finditer(r"demo/demo-video\.mp4", text):
            assert "v1 recording" in text[mention.start() - 60:mention.start()]


def test_every_pinned_package_is_credited():
    pinned = {re.split(r"\[|==", line)[0] for name in ("requirements.txt", "requirements-dev.txt")
              for line in _text(name).splitlines() if "==" in line}
    credited = set(re.findall(r"^\| ([A-Za-z0-9_.-]+) \|", _text("THIRD_PARTY.md"), re.M))
    assert pinned and pinned <= credited


def test_quoted_latency_is_the_recorded_run():
    data = json.loads(_text("evidence/v2/bench_latency.json"))
    assert data["passed"]
    for group in data["groups"].values():
        total = [f"{group['latency_ms']['total'][k]:.2f}" for k in ("p50", "p95", "max")]
        assert f"| {group['runs']} | {total[0]} ms | {total[1]} ms | {total[2]} ms |" in _text("README.md")
        assert all(value in _text("DEVPOST_STORY.md") for value in total)
        assert f"p95 {total[1]} ms" in _text(".qa/CHECKPOINT.md")
    assert f"{data['groups']['normal']['latency_ms']['verify']['p50']:.2f} ms" in _text("README.md")


def test_the_readme_table_shows_what_the_verifier_decides():
    rows = re.findall(r"^\| ([\w ]+) \| (\**\w+\**) \| (\**\w+\**) \| (\**\w+\**) \| (\**\w+\**) \|$",
                      _text("README.md"), re.M)
    shown = {name.lower(): [cell == "**shipped**" for cell in cells] for name, *cells in rows}
    assert len(shown) == len(RULES)
    for cause, rule in RULES.items():
        row = next(cells for name, cells in shown.items() if name in rule.title.lower())
        assert row == [verdict.shipped for verdict in verdicts(cause)], cause


def test_the_demo_script_quotes_the_runs_it_shows():
    script = _text("DEMO_SCRIPT.md")
    attacked = run_incident(extra_claims=false_claims())
    assert f"| {len(attacked['claims_shipped'])} shipped, {len(attacked['claims_rejected'])} rejected |" in script
    alert, *_ = alert_for(json.loads(_text("scenarios/v3/s14.json")))
    quiet = run_incident(alert)
    routing = quiet["routing_decisions"]
    called = len(routing["initial_tools"] + routing["follow_up_tools"])
    assert quiet["outcome"] == "no_incident"
    assert f"| {called} tool calls, {len(routing['skipped_tools'])} skipped | False alarm |" in script


def _live():
    return json.loads(_text("evidence/v2/live/comparison.json"))


def test_quoted_live_results_are_the_recorded_ones():
    models = _live()["models"]
    table = {
        "Scenarios that met their registered expectations": [f"{m['passed']} of {m['scenarios']}" for m in models],
        "Claims shipped": [str(m["claims_shipped"]) for m in models],
        "Claims rejected": [str(m["claims_rejected"]) for m in models],
        "Model time per run, median": [f"{m['median_seconds']} s" for m in models],
        "Cost": [f"${m['cost_usd']:.2f}" for m in models],
    }
    for name in ("README.md", "DEVPOST_STORY.md"):
        for label, cells in table.items():
            assert f"| {label} | {' | '.join(cells)} |" in _text(name), (name, label)

    runs = [run for m in models for run in
            json.loads(_text(f"evidence/v2/live/{m['model'].replace('/', '-')}.json"))["scenarios"]]
    slow = [sum(call["seconds"] > LLMClient.timeout for call in run["calls"]) for run in runs]
    rejected = sum(m["claims_rejected"] for m in models)
    drafted = rejected + sum(m["claims_shipped"] for m in models)
    claims = r"\b(\d+) of (?:their )?(\d+) claims", drafted - rejected, drafted
    slow_calls = r"\b(\d+) of the (\d+) calls", sum(slow), sum(m["calls"] for m in models)
    slow_runs = r"\b(\d+) of the (\d+) runs", sum(map(bool, slow)), len(runs)
    quotes = {"README.md": (claims, slow_calls, slow_runs), "DEVPOST_STORY.md": (claims, slow_calls, slow_runs),
              ".qa/CHECKPOINT.md": (claims, slow_calls)}
    for name, expected in quotes.items():
        text = " ".join(_text(name).split())
        for pattern, *numbers in expected:
            assert set(re.findall(pattern, text)) == {tuple(map(str, numbers))}, (name, pattern)
    script = _text("DEMO_SCRIPT.md")
    assert f"| {drafted - rejected} of {drafted} |" in script and f"rejected {rejected} of {drafted} claims" in script


def test_the_spending_total_is_every_live_run_added_up():
    ledger, story = _text("evidence/COST_LEDGER.md"), _text("DEVPOST_STORY.md")
    spent = {what: float(usd) for what, usd in re.findall(r"^\| Dec \d+, 2026 \| (.+) \| \$([\d.]+) \|$", ledger, re.M)}
    v1, live, holmes = spent.values()
    assert spent["v2, live evaluation of three models"] == live == round(_live()["counted_usd"], 4)
    assert f"| **Total** | **${sum(spent.values()):.4f}** |" in ledger
    assert f"**${sum(spent.values()):.2f} of the pre-registered $25 cap**" in story
    assert f"v1 took ${v1:.2f}. v2's live evaluation took ${live:.2f}," in story
    assert f"HolmesGPT, an open-source SRE agent, took ${holmes:.2f}." in story


def test_the_docs_say_whether_v2_has_run_on_a_live_model():
    published = (ROOT / "evidence/v2/live/comparison.json").exists()
    for name in ("README.md", "DEVPOST_STORY.md", ".qa/CHECKPOINT.md"):
        says_not = bool(re.search(r"v2 has not\s+been run on a live model", _text(name)))
        assert says_not is not published, name
