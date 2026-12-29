# Stub latency benchmark

2026-12-29T01:08:42+00:00, Python 3.12.3 on Linux x86_64, 4 CPUs. In process, $0 API spend.

## Normal runs: PASS

100 of 100 runs measured, limit 500 ms each. First run, not counted below: 6.63 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 4.29 | 4.46 | 12.61 |
| triage | 0.08 | 0.09 | 0.12 |
| collect (includes retry waits) | 3.13 | 3.27 | 4.75 |
| draft | 0.21 | 0.23 | 0.28 |
| verify | 0.68 | 0.73 | 8.98 |
| report | 0.06 | 0.07 | 0.10 |
| counterfactual notes (part of verify) | 0.34 | 0.38 | 8.61 |

## Runs with injected tool failures: PASS

50 of 50 runs measured, limit 1500 ms each. First run, not counted below: 205.95 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 206.71 | 210.10 | 210.67 |
| triage | 0.11 | 0.17 | 0.18 |
| collect (includes retry waits) | 204.97 | 207.51 | 208.07 |
| draft | 0.43 | 0.73 | 0.76 |
| verify | 0.85 | 1.29 | 1.31 |
| report | 0.07 | 0.12 | 0.12 |
| counterfactual notes (part of verify) | 0.38 | 0.57 | 0.61 |
