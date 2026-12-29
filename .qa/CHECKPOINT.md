# QA checkpoint

## Current state: v2 (Dec 29, 2026)

- The v2 rebuild is on `cursor/rebuild-v2-polish-09f6`, in
  [pull request #1](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/1).
  [BRANCH_NOTES.md](../BRANCH_NOTES.md) lists its changes.
- Protections for the public tunnel were added after that: container caps,
  security headers, request and body limits, and no public API pages. See
  [Protections](../docs/LOCAL_HOSTING.md#protections).
- v1 is preserved on `backup/submitted-v1-2026-12-05`.
- Everything below ran on the deterministic stub, at $0. CI repeats it on every
  pull request update.

| Check | Result |
| --- | --- |
| `python -m pytest` | 478 passed, 0 failed |
| `python -m eval.run_eval --provider stub --suite v2` | [10 of 10 scenarios](../evidence/v2/eval_suite_v2.md) |
| `python -m eval.run_eval --provider stub --suite v1` | [9 of 10](../evidence/v2/eval_suite_v1.md), `s05` fails as registered |
| `python -m eval.breaker` | [Failures absorbed, 10 of 10 false claims caught](../evidence/v2/breaker_results.md) |
| `python -m eval.bench_latency` | [Normal runs p95 4.46 ms, tool-failure runs p95 210.10 ms](../evidence/v2/bench_latency.md) |
| Compose stack and `scripts/smoke_check.py` | Healthy, 4 of 4 checks |

## Readiness

**CONDITIONAL GO** for v2 in stub mode. Still open: hosting on the real Mac
through the public tunnel, merging to `main`, and the Devpost submission. The
last two need authorization.

## Remaining risks

- QA-007. Run starts are limited through SQLite and survive restarts. Concurrency is capped per server process, and separate instances with separate disks keep separate counts.
- QA-008. Explicit `diagnostic_scope=health` selects health and metrics. `full` selects every tool. The default is now adaptive: the alert picks the first tools and the evidence widens from there. Its limits and keywords are tuned to the fixture, and true claims about a skipped source are rejected as not collected.
- QA-009. v2 is hosted with Compose and a free tunnel. The stack is checked on AMD64 and its ARM64 image under emulation, but OrbStack on a real Mac and the public tunnel are not tested yet. v1's Cloud Run service no longer responds. See the [hosting record](../evidence/DEPLOYMENT.md).
- One visitor can use up the shared limit of 120 runs per minute, and enough runs push out older traces. Page views have a per-visitor limit; runs do not.
- v2 has not been run on a live model. The published live metrics are from v1.
- QA-012. With `TRACE_DB_PATH` set, traces are stored in SQLite and survive locks and restarts. Without it, they last only as long as the process.
- The diagnostics and verifier were validated on synthetic fixture telemetry and the supported claim types.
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
