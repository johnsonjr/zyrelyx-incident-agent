# Remediation defect register

The findings below come from the previous independent QA baseline at `cf8c24bffc010f2d8980d3b49d2cfb3e27a7b680`. See [CHECKPOINT.md](CHECKPOINT.md) for current verification evidence.

## P0 — Critical

| ID | Finding |
| --- | --- |
| QA-001 | Claim text is not verified against structured facts. |
| QA-002 | Citation relevance is not enforced. |
| QA-003 | Final LLM-generated postmortem bypasses the verification gate. |

## P1 — High

| ID | Finding |
| --- | --- |
| QA-004 | Malformed LLM responses can bypass fallback handling. |
| QA-005 | Missing baseline telemetry can cause division by zero. |
| QA-006 | Incomplete claim schemas can pass verification. |
| QA-007 | Public inference endpoints lack application-level abuse protection. |
| QA-008 | Diagnostic tool selection is hardcoded. |
| QA-009 | Live deployment remains unverified. |

## P2 — Moderate

| ID | Finding |
| --- | --- |
| QA-010 | Evaluation measures citation presence rather than correctness. |
| QA-011 | Dependencies are not pinned. |
| QA-012 | Trace storage is volatile. |
| QA-013 | No explicit end-to-end execution deadline. |
| QA-014 | Provider defaults require documentation clarification. |
| QA-015 | Evaluation failures do not produce explicit failing exit codes. |

## Historical results

- Previous GitHub CI reported 13 of 13 tests passing. [Published-state QA report](../CODEX_QA_REPORT.md)
- The recorded live evaluation passed 9 of 10 scenarios, with p95 latency of 9.97 seconds. The original evaluation records the historical thresholds and the `s05` failure. [Live evaluation](../evidence/eval_results_live.md) · [s05 root cause](../evidence/s05_root_cause.md)
- The original breaker evaluation rejected 10 of 10 predefined false claims. [Breaker results](../evidence/breaker_results.md)

## v2 status (Dec 28, 2026)

QA-001 to QA-006 were fixed in v1 and stay enforced. All 14 v1 adversarial tests
pass unmodified.

| ID | Status |
| --- | --- |
| QA-007 | Fixed for one node. Limits are shared through SQLite and survive a restart. Several nodes still need a shared store. |
| QA-008 | Fixed. `adaptive` is the default scope and reads only what triage or the evidence points at. |
| QA-009 | Open. The v1 service is down and v2 has not been deployed. |
| QA-010 | Extended. The suite also checks decoy rejection, and an empty suite fails. |
| QA-012 | Fixed. Traces persist by default. |

Defects found and fixed during v2:

| ID | Finding |
| --- | --- |
| QA-016 | An unusable `TRACE_DB_PATH` crashed the server at import. |
| QA-017 | A lone surrogate or deeply nested JSON in an alert returned 500. |
| QA-018 | A blank `LLM_PROVIDER` disabled `/run` with a 503. |
| QA-019 | FastAPI's HTTP spans entered the trace buffer, so polling `/health` could evict the spans of a run in progress. |
| QA-020 | The eval's false-claim check searched for a phrase no draft contains, so it could not fail. Decoys are now checked by their structured cause. |
| QA-021 | `tls_expiry` was rejected unconditionally, so rejecting the decoy proved nothing about evidence. |

These results apply to the previous QA baseline. Current submission readiness requires fresh regression and independent verification evidence.
