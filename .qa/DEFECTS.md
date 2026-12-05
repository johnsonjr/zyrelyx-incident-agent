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

These results apply to the previous QA baseline. Current submission readiness requires fresh regression and independent verification evidence.
