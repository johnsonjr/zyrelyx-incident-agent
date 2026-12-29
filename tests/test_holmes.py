"""Verified Holmes without HolmesGPT: saved answers through the adapter, the verifier and the page."""
import copy
import io
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.server as server
from app import agents
from app.demo import FALSE_CLAIMS
from app.integrations.holmes import claims, evidence, recording
from scripts import run_holmes_verified as runner

ROOT = Path(__file__).parent.parent
OUTPUTS = evidence.captured()
POOL = {"text": "The pool filled up.", "kind": "metric_change",
        "facts": {"metric": "pool_active", "from": 12, "to": 40}, "citations": ["metrics:pool"]}
RUN = {"holmes_version": "0.50.0", "model": "openrouter/some/model", "recorded_at": "2026-12-30T18:00:00Z",
       "model_calls": 3, "cost_usd": 0.0712, "finish_reason": "stop"}
LIVE_RUN = ROOT / "evidence" / "holmes" / "2026-12-29T17-09-34Z-claude-sonnet-5.6"


def _check(answer, opened=tuple(OUTPUTS), run=None):
    answer = answer if isinstance(answer, str) else json.dumps({"claims": answer})
    return recording.check(recording.new(answer, list(opened), run))


def _codes(verdicts):
    return {claim["claim_id"]: claim["reason_code"] for claim in verdicts["rejected"]}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A recordings folder that holds the sample, and that a test can add to."""
    (tmp_path / recording.SAMPLE.name).write_text(recording.SAMPLE.read_text())
    monkeypatch.setattr(recording, "SAMPLE", tmp_path / recording.SAMPLE.name)
    monkeypatch.setattr(recording, "FOLDER", tmp_path)
    return tmp_path


# ---------------------------------------------------------------- what Holmes can read

def test_holmes_gets_every_reading_the_verifier_checks():
    reader = evidence.Reader()
    for oid, output in OUTPUTS.items():
        given = json.loads(reader.read(oid))["data"]
        if isinstance(output, dict):
            assert given["series"] == {name: {p["ts"][11:16]: p["value"] for p in points}
                                       for name, points in output["series"].items()}
            assert all(len(given["series"][name]) == len(points) for name, points in output["series"].items())
        else:
            assert sum(record.get("count", 1) for record in given) == len(output)
            assert {r["msg"] for r in given if "msg" in r} == {r["msg"] for r in output if "msg" in r}
    assert list(reader.opened) == list(OUTPUTS)


@pytest.mark.parametrize("oid", ["metrics:database", "../../etc/passwd", "", None, ["metrics:pool"]])
def test_holmes_can_read_nothing_else(oid):
    reader = evidence.Reader()
    with pytest.raises(LookupError, match="The ids are health:payments-api"):
        reader.read(oid)
    assert not reader.opened


def test_the_instructions_explain_every_field_the_verifier_knows():
    assert set().union(*agents.FACT_FIELDS.values()) <= claims._FORMATS.keys()
    for kind in agents.FACT_FIELDS:
        assert f"\n- {kind} {{" in claims.instructions()


# ---------------------------------------------------------------- the adapter

@pytest.mark.parametrize("answer, outside", [
    ("%s", ""),
    ("```json\n%s\n```", ""),
    ("I checked {everything}.\n\n%s\n\nRoll back.", "I checked {everything}.\n\n\n\nRoll back."),
])
def test_claims_are_found_wherever_the_answer_puts_them(answer, outside):
    read = claims.read_answer(answer % json.dumps({"claims": [POOL]}))
    assert read.claims == [agents.Claim(id="h1", **POOL)]
    assert read.outside == outside


def test_a_prose_answer_is_rejected_line_by_line():
    verdicts = _check("# Root cause\n\n- The **retry storm** filled the pool.\n1. See metrics:pool and logs:checkout-api."
                      "\n---\n```\n```\n")
    assert not verdicts["shipped"]
    assert [(claim["text"], claim["reason_code"], claim["citations"]) for claim in verdicts["rejected"]] == [
        ("The **retry storm** filled the pool.", "missing_citations", []),
        ("See metrics:pool and logs:checkout-api.", "invalid_facts", ["metrics:pool", "logs:checkout-api"])]


@pytest.mark.parametrize("entry", [
    None, 7, "a sentence", [], {}, {"claims": []}, {**POOL, "text": None}, {**POOL, "facts": "pool 12 to 40"},
    {**POOL, "facts": {**POOL["facts"], "to": "forty"}}, {**POOL, "kind": ["metric_change"]},
    {**POOL, "citations": "metrics:pool"}, {**POOL, "citations": [["metrics:pool"]]}, {**POOL, "citations": [None]},
])
def test_a_malformed_claim_is_rejected_and_never_repaired(entry):
    verdicts = _check([entry, POOL])
    assert [claim["claim_id"] for claim in verdicts["shipped"]] == ["h2"]
    assert list(_codes(verdicts)) == ["h1"]
    json.dumps(verdicts), recording.as_markdown(verdicts)


def test_a_true_claim_without_a_citation_is_rejected_and_told_what_to_cite():
    [claim] = _check([{**POOL, "citations": []}])["rejected"]
    assert claim["reason_code"] == "missing_citations"
    assert claim["counterfactual"]["corrected_claim"]["citations"] == POOL["citations"]
    assert "With that one change it would ship." in claim["counterfactual"]["condition"]


def test_evidence_holmes_never_opened_cannot_support_a_claim():
    assert _check([POOL])["shipped"]
    verdicts = _check([POOL], opened=[oid for oid in OUTPUTS if oid != "metrics:pool"])
    [claim] = verdicts["rejected"]
    assert not verdicts["shipped"] and verdicts["evidence_not_opened"] == ["metrics:pool"]
    assert claim["reason_code"] == "unknown_evidence" and "Holmes never opened it" in claim["reason"]
    assert "Rerun Holmes and have it open metrics:pool" in claim["counterfactual"]["condition"]
    assert "diagnostic_scope" not in json.dumps(verdicts)  # a setting of this app's own runs


# ---------------------------------------------------------------- recordings

def test_the_sample_is_labeled_and_takes_every_path_through_the_verifier():
    sample = recording.load(recording.SAMPLE)
    assert sample["label"] == "synthetic fixture, not a live Holmes run" and sample["run"] is None
    verdicts = recording.check(sample)
    assert [claim["claim_id"] for claim in verdicts["shipped"]] == ["h1", "h2", "h3", "h4", "h5", "h6", "h7"]
    assert verdicts["shipped"][-1]["facts"] == {"cause": agents.ROOT_CAUSE}
    assert _codes(verdicts) == {
        "h8": "unsupported_facts", "h9": "unsupported_root_cause", "h10": "unknown_evidence",
        "h11": "unknown_evidence", "h12": "missing_citations"}
    assert verdicts["not_checked"] == "I read seven of the eight outputs. My findings are below."
    assert "diagnostic_scope" not in json.dumps(verdicts)


def test_the_live_run_is_unchanged_and_its_verdicts_still_hold():
    assert (recording.FOLDER / f"{LIVE_RUN.name}.json").read_bytes() == (LIVE_RUN / "recording.json").read_bytes()
    saved = json.loads((LIVE_RUN / "verdicts.json").read_text())
    now = recording.check(recording.load(LIVE_RUN / "recording.json"))
    assert not saved["rejected"] and not now["rejected"] and not now["not_checked"]
    # Not the report text, which the verifier may come to word differently.
    assert [[claim[key] for key in ("claim_id", "claimed_text", "facts", "citations")] for claim in now["shipped"]] == [
        [claim[key] for key in ("claim_id", "claimed_text", "facts", "citations")] for claim in saved["shipped"]]


def test_the_docs_quote_the_live_run():
    run = recording.load(LIVE_RUN / "recording.json")["run"]
    assert (run["model_calls"], f"{run['cost_usd']:.4f}", f"{0.4543 + run['cost_usd']:.4f}") == (2, "0.0465", "0.5008")
    docs = {name: " ".join((ROOT / name).read_text().split()) for name in ("README.md", "docs/HOLMES.md")}
    assert "2 calls, $0.0465" in docs["docs/HOLMES.md"] and "$0.5008 of a shared $1 limit" in docs["docs/HOLMES.md"]
    assert "Claude Sonnet 5.6, $0.0465), all 12 of Holmes's claims matched the evidence" in docs["README.md"]


def test_every_live_claim_would_be_rejected_with_one_fact_or_citation_wrong():
    live = recording.load(LIVE_RUN / "recording.json")
    claimed = json.loads(live["answer"])["claims"]
    pairs = [("checkout-api", "payments-api"), ("max_retries", "backoff_ms"), ("degraded", "healthy_throughout"),
             ("error_rate_5xx_pct", "p99_ms"), ("pool_wait", "pool_active")]
    swap = {**dict(pairs), **{b: a for a, b in pairs}, "retry_attempts_per_min": "pool_active"}
    wrong = {"version": "v2.13.0", "time": "02:20:00", "value": "7", "from": 5000, "to": 9999,
             "pattern": "OutOfMemory", "from_time": "02:20", "cause": "tls_expiry"}
    changed = [{**claim, "facts": {**claim["facts"], name: swap.get(value) or wrong[name]}}
               for claim in claimed for name, value in claim["facts"].items()]
    changed += [{**claim, "citations": [oid for oid in claim["citations"] if oid != left_out]}
                for claim in claimed for left_out in claim["citations"]]
    verdicts = recording.check({**live, "answer": json.dumps({"claims": changed})})
    assert len(claimed) == 12 and len(changed) == len(verdicts["rejected"]) == 47 and not verdicts["shipped"]


def test_planted_claims_are_checked_with_holmess_and_do_not_change_its_verdicts():
    live = recording.load(LIVE_RUN / "recording.json")
    alone, together = recording.check(live), recording.check(live, FALSE_CLAIMS)
    assert together["shipped"] == alone["shipped"]
    assert _codes(together) == {"demo-tls": "unsupported_root_cause", "demo-fabcite": "unknown_evidence",
                                "demo-wrongnum": "unsupported_facts"}


@pytest.mark.parametrize("change, problem", [
    ({"label": recording.LIVE}, "the label"),
    ({"run": RUN}, "the label"),
    ({"label": recording.LIVE, "run": {"model": "m"}}, "details of the run are missing"),
    ({"label": recording.LIVE, "run": {**RUN, "finish_reason": "length"}}, "incomplete"),
    ({"evidence_sha256": "0" * 64}, "different evidence"),
    ({"evidence_opened": ["metrics:database"]}, "captured outputs"),
    ({"evidence_opened": [["metrics:pool"]]}, "captured outputs"),
    ({"answer": " "}, "no answer"),
    ({"answer": '{"claims": [{"text": "a", "citations": [],}]}'}, "not valid JSON"),
    ({"answer": '[{"text": "a", "citations": []}]'}, "not valid JSON"),
])
def test_a_recording_that_cannot_be_trusted_is_refused(tmp_path, change, problem):
    path = tmp_path / "recording.json"
    path.write_text(json.dumps({**json.loads(recording.SAMPLE.read_text()), **change}))
    with pytest.raises(recording.RecordingError, match=problem):
        recording.load(path)


@pytest.mark.parametrize("text", ["", "[]", "{", "[" * 100_000])
def test_a_file_that_is_not_a_recording_is_refused(tmp_path, text):
    path = tmp_path / "recording.json"
    path.write_text(text)
    with pytest.raises(recording.RecordingError):
        recording.load(path)


def test_model_text_cannot_add_links_html_or_table_cells_to_the_markdown():
    report = recording.as_markdown(_check([{**POOL, "text": "a | b\n[x](http://evil.example) <b>`c`</b> _d_ e_f"}]))
    assert r"a \| b \[x\]\(http://evil.example) \<b\>\`c\`\</b\> \_d\_ e_f" in report


# ---------------------------------------------------------------- the runner

def test_the_runner_checks_the_sample_offline(tmp_path, monkeypatch, capsys):
    def refuse(*_):
        raise AssertionError("a replay must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    assert runner.main(["--out", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    assert recording.SYNTHETIC in printed and "7 shipped, 5 rejected" in printed
    results = tmp_path / "synthetic_sample"
    assert json.loads((results / "verdicts.json").read_text())["label"] == recording.SYNTHETIC
    assert f"**{recording.SYNTHETIC}**" in (results / "verdicts.md").read_text()[:200]


def test_a_saved_live_run_is_checked_again_in_place(tmp_path):
    saved = tmp_path / "2026-12-29T18-00-00Z-model" / "recording.json"
    saved.parent.mkdir()
    saved.write_text(json.dumps(recording.new(json.dumps({"claims": [POOL]}), list(OUTPUTS), RUN)))
    assert runner.main([str(saved), "--out", str(tmp_path)]) == 0
    assert "HolmesGPT 0.50.0 with openrouter/some/model" in (saved.parent / "verdicts.md").read_text()


def test_a_live_run_without_holmes_says_how_to_install_it(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "litellm", None)
    assert runner.main(["--live"]) == 1
    assert "pip install -r requirements-holmes.txt" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [
    ["--live", "--max-cost-usd", "nan"], ["--live", "--max-cost-usd", "30"], ["--live", "--max-cost-usd", "0"],
    ["--live", "--max-output-tokens", "-1"], ["--live", "--max-steps", "0"], ["--live", "saved.json"], ["--dry-run"]])
def test_the_runner_refuses_arguments_that_would_weaken_the_limit(arguments):
    with pytest.raises(SystemExit):
        runner.options(arguments)


def test_the_key_is_hidden_from_everything_printed():
    stream = io.StringIO()
    print("401 for key offline-test-value", file=runner.Redacted(stream, "offline-test-value"))
    print("no key set", file=runner.Redacted(stream, ""))
    assert stream.getvalue() == "401 for key [redacted]\nno key set\n"


def test_holmes_stays_optional():
    loaded = subprocess.run([sys.executable, "-c", "import sys, app.server, scripts.run_holmes_verified; "
                             "print([name for name in ('holmes', 'litellm') if name in sys.modules])"],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert loaded.strip() == "[]"
    for name in ("requirements.txt", "requirements-dev.txt", "Dockerfile", ".github/workflows/ci.yml"):
        assert not re.search("holmes|litellm", (ROOT / name).read_text(), re.I), name
    assert re.search(r"^holmesgpt==\d", (ROOT / "requirements-holmes.txt").read_text(), re.M)


# ---------------------------------------------------------------- the page

def _page(url):
    page = TestClient(server.app).get(url).text
    ids = re.findall(r'id="([^"]+)"', page)
    assert len(ids) == len(set(ids)) and set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)
    return page


def test_the_page_opens_with_the_live_run_and_offers_the_sample():
    assert 'href="/holmes"' in _page("/")
    page = _page("/holmes")
    assert ("Shown here: live HolmesGPT 0.50.0 run, Dec 29, 2026, claude-sonnet-5.6 via OpenRouter, $0.0465<" in page
            and f"Also recorded: {recording.SYNTHETIC}<" in page)
    assert page.count(">Holmes</span>") == page.count(">Shipped</span>") == 12
    assert "None of Holmes" in page and ">Rejected</span>" not in page and ">Synthetic</span>" not in page


def test_the_page_can_plant_false_claims_beside_holmess():
    page = _page("/holmes?planted=1")
    assert page.count(">Holmes</span>") == page.count(">Shipped</span>") == 12
    assert page.count(">Planted, not from Holmes</span>") == page.count(">Rejected</span>") == 3
    assert "<dt>Rejected</dt><dd>0</dd>" in page and "<dt>Planted claims rejected</dt><dd>3 of 3</dd>" in page
    assert "Planted" not in _page("/holmes")


def test_the_sample_is_never_shown_as_holmess_work():
    page = _page("/holmes?recording=synthetic_sample")
    assert f"Shown here: {recording.SYNTHETIC}<" in page and "No agent or model was involved." in page
    assert page.count(">Shipped</span>") == 7 and page.count(">Rejected</span>") == 5
    assert page.count(">Synthetic</span>") == 12 and ">Holmes</span>" not in page and "Holmes wrote" not in page
    assert page == _page("/holmes?recording=synthetic_sample&planted=1")


@pytest.mark.parametrize("name", [path.stem for path in sorted(recording.FOLDER.glob("*.json"))])
def test_every_committed_recording_can_be_shown(name):
    assert TestClient(server.app).get("/holmes", params={"recording": name}).status_code == 200


def test_a_live_recording_is_shown_first_and_the_sample_stays_selectable(folder):
    hostile = {**POOL, "text": "<script>alert(1)</script>", "citations": ["<img src=x>"]}
    (folder / "2026-12-30T18-00-00Z-model.json").write_text(
        json.dumps(recording.new(json.dumps({"claims": [POOL, hostile]}), list(OUTPUTS), RUN)))
    client = TestClient(server.app)
    page = client.get("/holmes").text
    assert "Shown here: live HolmesGPT 0.50.0 run, Dec 30, 2026, model via OpenRouter, $0.0712<" in page
    assert "<script>alert" not in page and "<img" not in page and "&lt;script&gt;alert" in page
    assert 'href="/holmes?recording=synthetic_sample"' in page
    assert recording.SYNTHETIC in client.get("/holmes?recording=synthetic_sample").text


@pytest.mark.parametrize("name", ["missing", "../recordings/synthetic_sample", "synthetic_sample.json"])
def test_only_listed_recordings_can_be_opened(name):
    assert TestClient(server.app).get("/holmes", params={"recording": name}).status_code == 404


def test_checking_a_recording_does_not_change_it():
    sample = recording.load(recording.SAMPLE)
    before = copy.deepcopy(sample)
    recording.check(sample)
    assert sample == before
