# Branch notes: the v2 rebuild

- **Branch:** `cursor/rebuild-v2-polish-09f6`, merged to `main` in
  [pull request #1](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/1).
  Later changes are in their own pull requests.
- **Starting point:** v1, commit `7329cb5`. The same commit is preserved on
  `backup/submitted-v1-2026-12-05`.
- **Window:** built within the official Dec 1–31, 2026 submission window.
- **Spend:** $0. Every run, test and measurement of the rebuild used the
  deterministic stub. The live evaluation came later and is in the
  [cost ledger](evidence/COST_LEDGER.md).

## What changed

| Bolt | Change |
|---|---|
| B01 | One-click judge demo with false-claim injection, a guard against evals that ship nothing, and the Apache-2.0 license |
| B02 | Verifier rejects malformed claims instead of raising. Reports carry the exact evidence checked. `s05` expectations versioned |
| B03 | Judge workspace: scenario picker, custom claims, claimed vs. observed values, evidence viewer |
| B04 | Non-root container, one-command Compose, smoke check, OrbStack and tunnel guide |
| B05 | Traces and run limits in SQLite (WAL mode) that survive locks and restarts |
| B06 | CI on pull requests: tests, both eval suites, breaker, container and ARM64 build |
| B07 | Adaptive tool routing with a recorded reason for every tool called or skipped |
| B08 | Counterfactual notes on every rejected claim |
| B09 | Stub latency benchmark, also run in CI |
| B14 | Documentation and license consistency |

The pull request describes each change and how it was checked.

## API changes since v1

- `POST /run` reports gain `tool_outputs`, `routing_decisions`, `stages`,
  `trace_id`, `degraded_notes` and `claims_injected`.
- Rejected claims gain `citations`, `facts`, `reason_code` and `counterfactual`.
- **Tool calls are adaptive by default**, so `tool_outputs` can hold fewer than
  eight outputs. Send `diagnostic_scope: "full"` to call every tool.
- `/` is now the judge workspace. `/health`, `/run` and `/traces` keep their paths.

## The Dec 29 upgrade

[The plan](docs/UPGRADE_PLAN_DEC29.md) has the reasons. For anyone using the API,
every change is an addition:

- `POST /run?incident=INC-002` replays another incident. `INC-001` is the default,
  and an unknown one gets a 422.
- Reports gain `outcome`. A rejected cause gains `unmet_checks`, `evidence_changes`
  and `required_citations` in its `counterfactual`.
- `GET /contrast` shows one claim judged on different evidence.
- There is a new kind of claim, `within_limit`: a metric stayed within its alert limit.

Three behaviors changed:

- A plain `POST /run` ships 12 claims and rejects none. It used to ship 9 and reject
  3, because the stub planted three false ones in every draft.
- `tls_expiry`, `db_crash` and `traffic_surge` can ship when the evidence supports
  them. They used to be rejected whatever it said.
- A cause is rejected if missing readings leave it open, for example if retries may
  have risen before the deploy. The readings on either side used to be enough.

## Eval results against v1

The original suite gives the same rates as v1 on the stub: E1 1.0, E2 1.0 and
E5 0.9, with `s05` failing as registered. No threshold or v1 scenario file was
changed. Reports are in [evidence/v2](evidence/v2/).
