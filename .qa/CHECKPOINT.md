# QA checkpoint

## Current state: v2 (Dec 29, 2026)

- The v2 rebuild was merged to `main` in
  [pull request #1](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/1).
  [BRANCH_NOTES.md](../BRANCH_NOTES.md) lists its changes.
- Protections for the public tunnel were merged in
  [pull request #3](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/3):
  container caps, security headers, request and body limits, and no public API
  pages. See [Protections](../docs/LOCAL_HOSTING.md#protections).
- Evidence-based causes, three more incidents, a stub that reads its evidence and
  a live evaluation followed. [The upgrade plan](../docs/UPGRADE_PLAN_DEC29.md)
  gives the reasons and what changed on the way.
- It is live at https://zyrelyx-demo.tailfd8ca3.ts.net, from a Mac through
  Tailscale Funnel. The site shows whatever was last built there.
- v1 is preserved on `backup/submitted-v1-2026-12-05`.
- Everything below ran on the deterministic stub, at $0, except the live evaluation,
  which cost at most $0.45 and is not repeated. CI repeats the rest on every pull
  request update and judges the saved live claims again, offline.

| Check | Result |
| --- | --- |
| `python -m pytest` | 1,184 passed, 0 failed, 0 skipped |
| `python -m eval.run_eval --provider stub --suite v3` | [15 of 15 scenarios](../evidence/v2/eval_suite_v3.md) |
| `python -m eval.run_eval --provider stub --suite v2` | [10 of 10 scenarios](../evidence/v2/eval_suite_v2.md) |
| `python -m eval.run_eval --provider stub --suite v1` | [9 of 10](../evidence/v2/eval_suite_v1.md), `s05` fails as registered |
| `python -m eval.breaker` | [Failures absorbed, 10 of 10 false claims and 93 of 93 altered facts caught, 16 of 16 causes judged right](../evidence/v2/breaker_results.md) |
| `python -m eval.oracle` | [0 of 9,480 false claims shipped, 0 of 2,930 true claims rejected](../evidence/v2/oracle.md) |
| `python -m eval.live_run --check` | [Three live models](../evidence/v2/live/comparison.md) each passed 7 of 7 scenarios, and 210 of their 212 claims shipped. Every saved claim still gets the same verdict |
| `python -m eval.bench_latency` | [Normal runs p95 20.98 ms, tool-failure runs p95 226.19 ms](../evidence/v2/bench_latency.md) |
| Compose stack and `scripts/smoke_check.py` | Healthy, 5 of 5 checks |

## Readiness

**CONDITIONAL GO** for v2 in stub mode. Still open: the v2 video, confirming
eligibility, and the Devpost submission. All three need JJ.

## Remaining risks

- QA-007. Run starts are limited through SQLite and survive restarts. Concurrency is capped per server process, and separate instances with separate disks keep separate counts.
- QA-008. Explicit `diagnostic_scope=health` selects health and metrics. `full` selects every tool. The default is now adaptive: the alert picks the first tools and the evidence widens from there. Its limits and keywords are tuned to the four incidents, and true claims about a skipped source are rejected as not collected.
- QA-009. v2 is hosted with Compose and a free tunnel. It passed its checks on the Mac and through the public address on Dec 28, 2026, but one Mac is the only host and has not been tested for a week of uptime. v1's Cloud Run service no longer responds. See the [hosting record](../evidence/DEPLOYMENT.md).
- Each visitor can start 30 runs per minute, but four or more addresses together can use up the shared 120. Enough runs push out older traces.
- The live evaluation is one run per scenario on synthetic incidents. The app's default live model, `anthropic/claude-haiku-4.5`, was not in it, and 18 of the 42 calls took longer than the 8 seconds the app allows.
- Since that run, live requests name the providers that may answer, so that every price is known before sending. This was checked against OpenRouter's public price lists, but no such request has been sent yet. A provider that charges more than it lists can still pass the limit once, so the key needs a credit limit of its own.
- QA-012. With `TRACE_DB_PATH` set, traces are stored in SQLite and survive locks and restarts. Without it, they last only as long as the process.
- The diagnostics and verifier were validated on synthetic fixture telemetry and the supported claim types. Four causes have a rule. The rules, the incidents and the answer key have the same author, and any other cause is rejected.
- The exact-citation rule rejects true claims that cite one source too many or too few: 2,958 of 2,958 in the answer-key run. The three live models never did, with the rule spelled out in the prompt.
- `--suite v1` keeps the historical `s05` mismatch. `--suite v2` corrects that one expectation. The thresholds are the original ones in both.

## v1 remediation log (Dec 5, 2026)

A historical record of the work on the previous independent QA baseline,
`cf8c24bffc010f2d8980d3b49d2cfb3e27a7b680`. Its findings are in
[DEFECTS.md](DEFECTS.md).

| Batch | Result |
| --- | --- |
| Checkout isolated | Initial clean `main` at `ceec916`. The previous QA baseline is an ancestor. The only intervening commit adds the QA report. |
| Existing regression suite | Technical lead ran the original suite and recorded 13 of 13 passes. |
| Adversarial baseline reproduction | Independent QA ran `tests/test_remediation_adversarial.py` against an archive of `cf8c24b` with deterministic stub inference. The initial eight assertions failed as expected, covering QA-001 through QA-006. The expanded baseline pass reproduced 13 failures. |
| Verification boundary | Technical lead implemented strict facts and citation checks, canonical claim text, and deterministic report generation. The first local suite passed 24 of 24 tests. |
| Reliability and submission updates | Technical lead implemented provider parsing and fallback, HTTP protections, an execution deadline, pinned direct dependencies, optional SQLite trace storage, and documentation updates. |
| Stub evaluation and breaker | Technical lead ran the deterministic stub suite against the original thresholds. The aggregate passed, with 9 of 10 scenarios passing, p95 of 0.10 seconds, and all claim citations present and supported on canonical replay. The existing `s05` mismatch remains. Breaker rejected 10 of 10 planted claims and the E3 retry check passed. |
| Diagnostic selection and evaluator exit status | The health scope trace contained health and metrics calls and omitted logs and events. Forced evaluation and breaker failures produced nonzero exits. |
| Local regression and integration | The technical lead and independent QA each passed the full v1 suite as it stood then, including new adversarial and reliability tests. `pip check` was clean. Three independent local ASGI checks passed for verified reports and trace access, fail-closed provider authorization, and body validation and rate gating. A loopback Uvicorn run confirmed `/health`, `/run`, and `/traces`, including retention of the same trace after a SQLite-backed restart. |
| Historical artifacts and submission documentation | The historical evidence, scenarios, and demo artifacts match `cf8c24b`. The v1 README, deployment runbook, demo script, Devpost story, and readiness checklist were updated to match. |
| Independent review | Independent QA confirmed QA-001, QA-002, and QA-003 are resolved by baseline/current comparison and code review. Independent stub evaluation and breaker results matched the technical lead's run. |
