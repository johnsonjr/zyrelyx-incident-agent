# Remediation checkpoint

> This is the v1 checkpoint from Dec 5, 2026, kept as a record. For v2, see the
> status section in [DEFECTS.md](DEFECTS.md) and the results in
> [evidence/v2](../evidence/v2).

## Working state

- Isolated branch is `qa/remediation-sprint`.
- Target repository is `johnsonjr/zyrelyx-incident-agent`.
- Previous independent QA baseline is `cf8c24bffc010f2d8980d3b49d2cfb3e27a7b680`.
- Findings and historical evidence are recorded in [DEFECTS.md](DEFECTS.md).

## Execution log

| Batch | Result |
| --- | --- |
| Checkout isolated | Initial clean `main` at `ceec916`. The previous QA baseline is an ancestor. The only intervening commit adds the QA report. |
| Existing regression suite | Technical lead ran the original suite and recorded 13 of 13 passes. |
| Adversarial baseline reproduction | Independent QA ran `tests/test_remediation_adversarial.py` against an archive of `cf8c24b` with deterministic stub inference. The initial eight assertions failed as expected, covering QA-001 through QA-006. The expanded baseline pass reproduced 13 failures. |
| Verification boundary | Technical lead implemented strict facts and citation checks, canonical claim text, and deterministic report generation. The first local suite passed 24 of 24 tests. |
| Reliability and submission updates | Technical lead implemented provider parsing and fallback, HTTP protections, an execution deadline, pinned direct dependencies, optional SQLite trace storage, and documentation updates. |
| Stub evaluation and breaker | Technical lead ran the current deterministic stub suite against the original thresholds. The aggregate passed, with 9 of 10 scenarios passing, p95 of 0.10 seconds, and all claim citations present and supported on canonical replay. The existing `s05` mismatch remains. Breaker rejected 10 of 10 planted claims and the E3 retry check passed. |
| Diagnostic selection and evaluator exit status | The health scope trace contained health and metrics calls and omitted logs and events. Forced evaluation and breaker failures produced nonzero exits. |
| Local regression and integration | Technical lead reported 30 of 30 current tests passing and a clean `pip check`. Independent QA also passed 30 of 30 tests, including 13 existing, 14 adversarial, and 3 reliability tests. Three independent local ASGI checks passed for verified reports and trace access, fail-closed provider authorization, and body validation and rate gating. A loopback Uvicorn run confirmed `/health`, `/run`, and `/traces`, including retention of the same trace after a SQLite-backed restart. |
| Historical artifacts and submission documentation | The historical evidence, scenarios, and demo artifacts match `cf8c24b`. The current README, deployment runbook, demo script, Devpost story, and readiness checklist document the remediated behavior and deployment status. |
| Independent review | Independent QA confirmed QA-001, QA-002, and QA-003 are resolved by baseline/current comparison and code review. Independent stub evaluation and breaker results matched the technical lead's run. |

## Readiness

**CONDITIONAL GO** for the locally verified deterministic stub package. Independent QA verified all three P0 fixes, and all 30 current tests passed. The live provider and external deployment still need verification. Devpost submission awaits authorization.

## Remaining risks

- QA-007. Application rate and concurrency limits apply per server process. Distributed enforcement remains a deployment concern.
- QA-008. Explicit `diagnostic_scope=health` selects health and metrics. Triage sets call priorities within that scope. The default scope still collects the full fixture evidence.
- QA-009. External deployment is unverified. The historical live metrics apply to the baseline.
- QA-012. The default trace store remains process-local. SQLite durability depends on setting `TRACE_DB_PATH` and choosing a suitable persistent volume.
- The diagnostics and verifier were validated on synthetic fixture telemetry and the supported claim types.
- The evaluator retains the historical `s05` mismatch and its original thresholds.

## Resume

Use the isolated remediation checkout. Verify its HEAD and working tree before taking over, then rerun the local acceptance checks for any subsequent changes. Update this log with current-provider and deployment evidence after those checks are authorized and complete.
