# Verified Incident Response — a verification-first multi-agent on-call copilot

The agent triages an alert and collects synthetic health, metric, log and
deploy evidence. A model proposes structured claims and citations. A
deterministic verifier checks each claim against the specific outputs it cites.
The report renders factual text from those checked facts and observations.
The timeline and postmortem use the verified claims. Suggested remediation is
labeled separately, and triage is a preliminary model assessment.

**Try it live, no login: https://zyrelyx-demo.tailfd8ca3.ts.net**

The demo fixture models a retry storm that saturates the payments API's
connection pool. It includes a certificate warning as a decoy. The demo runs a
deterministic stub, not a model: it always drafts the same twelve claims, three
of them false on purpose, so a rejection is visible in every run.

## Links

- **Live demo:** https://zyrelyx-demo.tailfd8ca3.ts.net. It is this repository's
  container on one Mac, shared through a free tunnel, and stays up for judging
  through Jan 8, 2027. If it doesn't answer, one command below starts the same
  thing locally. See [Local hosting](docs/LOCAL_HOSTING.md).
- **Repo:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Measurements:** [v2 on the free stub](evidence/v2/), and
  [v1 on a live model](evidence/eval_results_live_remediated.md).
- **v1 recording, for history:** `demo/demo-video.mp4` shows the first version on
  a live model. It is not the v2 demo and does not show the workspace described
  here. The v2 video belongs on the Devpost page.
- **Another agent, same verifier:** [Verified Holmes](docs/HOLMES.md) is an
  optional mode that checks findings from HolmesGPT, an open-source SRE agent. In
  its one live run (Dec 29, 2026, Claude Sonnet 5.6, $0.0465), all 12 of Holmes's
  claims matched the evidence and shipped. Planted false claims and a synthetic
  sample show what gets rejected.
- **QA status:** see [the QA checkpoint](.qa/CHECKPOINT.md).

## What v2 adds

- **Judge workspace.** Pick an incident, add false claims and compare claimed
  with observed values beside the evidence that decided each one.
- **Counterfactual notes.** Every rejected claim says what would have to be true
  for it to ship, or that the verifier has no check that could confirm it.
- **Adaptive tool routing.** The alert picks the first tools, and the evidence
  decides which others run. Skipped tools are listed with the reason.
- **Fail-closed verifier.** Malformed claims are rejected with a reason and never
  stop a run.
- **An independent answer key.** `eval/oracle.py` tests the verifier against
  claims it labels itself, and counts wrong rejections as well as wrong approvals.
- **Versioned expectations.** `--suite v2` corrects the one wrong `s05`
  expectation. The original files are unchanged and still run as `--suite v1`.
- **Durable state.** Traces and run limits are kept in SQLite (WAL mode) and
  survive restarts.
- **Free hosting.** One Compose command on ARM64 or AMD64, with no keys.

## Run it in a container

```bash
docker compose up --build           # http://127.0.0.1:8080, free stub mode
python3 scripts/smoke_check.py      # in another terminal; exits 0 if it is ready
```

The image runs as a non-root user on ARM64 and AMD64. With Compose, traces survive
restarts. See [Local hosting](docs/LOCAL_HOSTING.md) for OrbStack and sharing
the workspace through a free tunnel.

## Judge workspace

Open `/`, choose an incident, and add false claims: three built in, or one you
write yourself. The agent picks its own tools unless you choose "Call every
tool". The results page shows:

- each claim's claimed values beside the observed ones, with the reason for
  every rejection
- what would have to be true for each rejected claim to ship, such as the
  number, log line or deploy the evidence would need, if anything would
- the exact lines of captured evidence that decided it
- each pipeline stage, with its timing and counts from that run

Workspace and `/demo/*` runs always use the deterministic stub, whatever
`LLM_PROVIDER` is set to, so they make no paid API calls. A claim you inject is
treated like any other: if the evidence supports its values, it ships, in wording
taken from the evidence. The verifier compares values and never reads the
sentence, so your own wording is not checked and never reaches the report.

## Limits

- **Everything is synthetic.** There is one incident fixture and no connector to a
  real monitoring system. Routing keywords and limits are tuned to it.
- **v2 has not run on a live model.** The live numbers are from v1, on Dec 5, 2026.
- **The verifier can confirm one root cause**, the retry storm. TLS expiry, a
  database crash and a traffic surge are always rejected, whatever the evidence.
- **Strictness costs true claims.** A claim must cite exactly the sources its kind
  needs. A true claim that cites one source too many is rejected.
- **Numbers have a tolerance.** A peak can be up to 13% low or 15% high, and a start
  up to 25% low or 33% high. The report text prints the observed number, while
  `facts` in the JSON keeps the claimed one.
- **One Mac hosts the demo.** Run limits are counted per server, and `/traces` shows
  every visitor's recent runs.

## Status

- Built within the official Zyrelyx Global AI Hackathon submission window,
  **Dec 1–31, 2026**. No code from any pre-window project. The first version, v1,
  is preserved on the branch `backup/submitted-v1-2026-12-05`. v2 was rebuilt
  and polished from it, starting Dec 28.
- `LLM_PROVIDER=stub` is the application and deployment default. It makes
  no external inference calls. `openrouter` defaults to
  `anthropic/claude-haiku-4.5`. `anthropic` defaults to `claude-haiku-5-5`.
  Set `LLM_MODEL` to override a live provider's default.
- Tool calls are routed. The alert picks two or three tools to start with, and
  the evidence they return decides which others run: retries above their limit
  call for the client's logs, for example, and a failed tool calls for all the
  rest. When nothing collected points anywhere new, the run stops. The report's
  `routing_decisions` lists what ran, why it widened and why the rest were
  skipped, and the same record is saved on the `agent.diagnose` span. A claim
  that cites a skipped source is rejected as not collected.
- Every entry in `claims_rejected` has a `counterfactual`: a plain `condition`,
  the kind of `fix`, and, where they apply, a `corrected_claim` the verifier has
  already accepted, the `evidence_needed`, or how to `rerun`. It tells a skipped
  source apart from one that does not exist. Some causes are `not_provable`: the
  verifier has no check that can confirm them.
- Set `diagnostic_scope` in a JSON alert to override the routing: `full` calls
  every tool, and `health` calls only health and metrics.
- Provider calls have an eight-second step budget. The pipeline defaults to a
  20-second incident budget for provider waits and tool retries, followed by
  local verification and rendering. Provider failures and tool retries appear in
  `degraded_mode`.
- Stub runs are limited to 120 starts per minute and 4 at once, shared by all
  visitors, and each visitor can start 30 of them. Live runs have their own limit of 15 and 2. Over the limit, the
  server returns 429 with `Retry-After`. Starts are counted in SQLite, at
  `RATE_LIMIT_DB_PATH` or `rate_limits.db` beside the trace database, so
  restarts don't reset them. The limit on runs at once is per process. If the
  count can't be checked, no run starts.
- Every response carries a strict Content Security Policy and related headers.
  Request bodies over 64 KB get a 413. Each visitor can make 300 requests a
  minute, and all visitors together 1,200, before getting a 429; `/health` is
  exempt. See [Protections](docs/LOCAL_HOSTING.md#protections).
- `/docs`, `/redoc` and `/openapi.json` are off. Set `ENABLE_API_DOCS=1` to turn
  them on for local development.
- Live inference requires a configured `RUN_API_TOKEN` and an
  `Authorization: Bearer <token>` header. Stub runs stay public by default.
- Trace retention is limited to 50 recent traces. Set `TRACE_DB_PATH` to a
  writable SQLite path on persistent storage to retain completed traces across
  restarts. If the database is locked, the trace stays in memory and is saved
  once the lock clears. Without these paths, traces and limits last only as long
  as the process.

## Setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp hooks/pre-commit .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
```

Run the tests:

```bash
.venv/bin/pytest
```

Run the scenario eval offline (no API calls):

```bash
.venv/bin/python -m eval.run_eval --provider stub --suite v1 --out /tmp/eval-v1
.venv/bin/python -m eval.run_eval --provider stub --suite v2 --out /tmp/eval-v2
```

`v1` is the original pre-registration in `scenarios/` and the default. `s05`
fails there by one expectation, as published. `v2` uses the same scenarios, but
`scenarios/v2/s05.json` replaces the original `s05` expectation, for the reason
in `evidence/s05_root_cause.md`. Each report names the suite and the version
used for every scenario. In both suites the harness adds the registered false
claims to every run, and the suite fails if any of them ships or is missing
from the rejected claims.

Check the verifier against an answer key it did not write (no API calls):

```bash
.venv/bin/python -m eval.oracle --out /tmp/oracle
```

The scenario evals re-check shipped claims with the verifier itself, so they can't
show that it is right. This one builds 99 seeded variants of the incident, some
with a broken causal chain, and works out from the raw records which claims are
true. In the recorded run, 0 of 4,780 false claims shipped and 0 of 1,520 true ones
were rejected. All 1,540 true claims with one citation too many or too few were
rejected too, which is the cost of the exact-citation rule. The variants and claims
are generated, so this says nothing about real telemetry. See
[the full report](evidence/v2/oracle.md).

Measure stub latency (no API calls):

```bash
.venv/bin/python -m eval.bench_latency --out /tmp/latency
```

It exits 1 if any run errors, returns the wrong result or passes a generous time
limit. The recorded run, on a 4-CPU Linux x86_64 machine:

| In-process run time | Runs | p50 | p95 | max |
|---|---|---|---|---|
| Core outage with three false claims | 100 | 4.29 ms | 4.46 ms | 12.61 ms |
| The same, with two injected tool failures | 50 | 206.71 ms | 210.10 ms | 210.67 ms |

About 200 ms of each failure run is deliberate waiting before retries. Verifying
claims takes 0.68 ms at p50, half of it writing the counterfactual notes. HTTP
and page rendering are not included. Per-stage times are in
[the full report](evidence/v2/bench_latency.md).

Run the pipeline once (CLI):

```bash
.venv/bin/python -m app.run_once            # scripted incident, prints verified report
```

Run the server:

```bash
.venv/bin/uvicorn app.server:app --port 3000
# GET  /            judge workspace: pick a scenario, add a false claim, run it
# POST /workspace/run  run the workspace form in stub mode, returns a page
# POST /run         run the scripted incident, returns the verified report JSON
#                   (tool_outputs holds the exact evidence the verifier checked)
# POST /demo/run    stub run rendered as a page (shipped beside rejected claims)
# POST /demo/inject same run with three false claims added to the draft
# GET  /traces      list recent incident traces
# GET  /traces/<id> one trace waterfall (JSON)
# GET  /health      liveness check
# GET  /robots.txt  asks crawlers to stay away
```

## Secrets

API keys only via environment variables (`OPENROUTER_API_KEY`,
`ANTHROPIC_API_KEY`), never committed. The pre-commit hook in
`hooks/pre-commit` greps staged files for key patterns and blocks the commit
if it finds one.

## License

Licensed under the Apache License 2.0 (Apache-2.0). See [LICENSE](LICENSE).
Third-party components are credited in [THIRD_PARTY.md](THIRD_PARTY.md).
