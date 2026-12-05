# Cost ledger — what the "$0.40 of $25" line in the story is based on

The pre-registered money cap for this run was **US$25** (set in the project
plan before the build). All spend was logged through the project harness as
it happened; the harness total at the end of Dec 5, 2026 is **$0.3955**.

## Components

| When (Dec 5, 2026) | What | Amount | Basis |
|---|---|---|---|
| Build (B1–B6) | Live eval + breaker runs on the OpenRouter route | $0.18 | Harness metric log at B1 completion |
| Finishing pass | Live runs for the demo recording + story verification | $0.12 | Harness metric log (cumulative $0.30) |
| Re-measurement | Full live suite + breaker against the remediated build | $0.0955 | OpenRouter `/auth/key` usage delta across the run: 3.2076 → 3.3031 |
| **Total** | | **$0.3955** | Harness cumulative `money_spent_usd` |

## An honest discrepancy, stated rather than smoothed over

The per-run JSON files in this evidence folder carry cost fields that sum
to roughly $0.042 — lower than the ledger total. That is because the eval
runner does not emit per-scenario API cost; its cost fields undercount.
The authoritative figures are the ones above: the harness metric log
(recorded at the time of each run) and, for the re-measurement, the
provider-side key-usage delta, which is measured by OpenRouter, not by us.

The story rounds $0.3955 to $0.40. The cap, the log, and this note are the
audit trail for that line.
