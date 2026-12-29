# Cost ledger: what the "$0.90 of $25" line in the story is based on

The money cap for model calls is **US$25**. It was set in the project plan before
the build and covers every row below.

| Date | What | Counted |
|---|---|---|
| Dec 5, 2026 | v1, all live runs | $0.3955 |
| Dec 29, 2026 | v2, live evaluation of three models | $0.4543 |
| Dec 29, 2026 | v2, one live run of HolmesGPT | $0.0465 |
| | **Total** | **$0.8963** |

Everything else in v2 ran on the free stub.

The HolmesGPT run belongs to an optional mode in
[PR #6](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/6), which has its
files. It made 2 model calls. The money is spent whether or not that mode is merged, so
it counts here.

## v2, Dec 29, 2026

The live evaluation also had a limit of its own, $1.00 for all three models. Its
[ledger](v2/live/ledger.jsonl) has two lines for every call: the most it could cost,
written before it was sent, and what it did cost.

| What | Calls | Amount | Basis |
|---|---|---|---|
| Answered calls | 43 | $0.3925 | The charge OpenRouter reported with each reply |
| One call that failed in transit (GPT-6.2 Sol, `s12`) | 1 | $0.0618 | Its worst case, because the real charge is not known |
| **Total** | **44** | **$0.4543** | At or above the real cost |

By model, that is $0.1515 for Claude Sonnet 5.6, $0.1382 for Gemini Helium and
$0.1646 for GPT-6.2 Sol, which includes the failed call.

## v1, Dec 5, 2026

All spend was logged through the project harness as it happened. Its total at the
end of the day is **$0.3955**.

| When (Dec 5, 2026) | What | Amount | Basis |
|---|---|---|---|
| Build (B1–B6) | Live eval + breaker runs on the OpenRouter route | $0.18 | Harness metric log at B1 completion |
| Finishing pass | Live runs for the demo recording + story verification | $0.12 | Harness metric log (cumulative $0.30) |
| Re-measurement | Full live suite + breaker against the remediated build | $0.0955 | OpenRouter `/auth/key` usage delta across the run: 3.2076 → 3.3031 |
| **Total** | | **$0.3955** | Harness cumulative `money_spent_usd` |

### An honest discrepancy, stated rather than smoothed over

The per-run JSON files in this evidence folder carry cost fields that sum
to roughly $0.042 — lower than the ledger total. That is because the eval
runner does not emit per-scenario API cost; its cost fields undercount.
The authoritative figures are the ones above: the harness metric log
(recorded at the time of each run) and, for the re-measurement, the
provider-side key-usage delta, which is measured by OpenRouter, not by us.

The story rounds $0.3955 to $0.40, $0.4543 to $0.45, $0.0465 to $0.05 and the total to
$0.90. The cap, the logs and this note are the audit trail for that line.
