# Stub latency benchmark

2026-12-29T17:46:08+00:00, Python 3.12.3 on Linux x86_64, 4 CPUs. In process, $0 API spend.

## Normal runs: PASS

100 of 100 runs measured, limit 500 ms each. First run, not counted below: 30.85 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 10.69 | 20.98 | 32.95 |
| triage | 0.15 | 0.18 | 0.27 |
| collect (includes retry waits) | 6.73 | 16.90 | 18.80 |
| draft | 0.78 | 1.01 | 4.18 |
| verify | 2.52 | 4.24 | 15.51 |
| report | 0.14 | 0.21 | 1.01 |
| counterfactual notes (part of verify) | 1.38 | 1.66 | 12.58 |

## Runs with injected tool failures: PASS

50 of 50 runs measured, limit 1500 ms each. First run, not counted below: 222.92 ms.

| ms | p50 | p95 | max |
|---|---|---|---|
| **total** | 214.41 | 226.19 | 244.32 |
| triage | 0.17 | 0.22 | 0.90 |
| collect (includes retry waits) | 208.66 | 220.45 | 229.79 |
| draft | 0.89 | 3.34 | 11.11 |
| verify | 2.61 | 6.85 | 9.66 |
| report | 0.15 | 0.20 | 1.92 |
| counterfactual notes (part of verify) | 1.44 | 5.50 | 8.39 |
