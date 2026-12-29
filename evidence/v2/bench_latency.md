# Stub latency benchmark

2026-12-29T15:59:01+00:00, Python 3.12.3 on Linux x86_64, 4 CPUs. In process, $0 API spend.

## Normal runs: PASS

100 of 100 runs measured, limit 500 ms each. First run, not counted below: 7.60 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 5.11 | 5.96 | 12.15 |
| triage | 0.08 | 0.11 | 0.12 |
| collect (includes retry waits) | 3.18 | 3.66 | 4.62 |
| draft | 0.38 | 0.55 | 0.67 |
| verify | 1.25 | 1.73 | 8.39 |
| report | 0.07 | 0.10 | 0.14 |
| counterfactual notes (part of verify) | 0.68 | 0.87 | 1.13 |

## Runs with injected tool failures: PASS

50 of 50 runs measured, limit 1500 ms each. First run, not counted below: 206.06 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 206.99 | 210.78 | 211.44 |
| triage | 0.10 | 0.16 | 0.20 |
| collect (includes retry waits) | 204.70 | 207.20 | 207.77 |
| draft | 0.48 | 0.79 | 0.80 |
| verify | 1.37 | 2.32 | 2.34 |
| report | 0.09 | 0.15 | 0.18 |
| counterfactual notes (part of verify) | 0.74 | 1.27 | 1.30 |
