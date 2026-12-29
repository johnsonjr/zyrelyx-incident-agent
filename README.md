# Verified Incident Response

**The model proposes. The evidence decides.**

**Try it live, no login: https://zyrelyx-demo.tailfd8ca3.ts.net**

An on-call copilot that drafts an incident report but can't approve it. A model may
claim anything. Deterministic code then checks each claim against the exact tool
output it cites. Claims the evidence supports ship, worded from the evidence. The
rest are rejected, with the reason and what would have to be true for them to ship.

The demo runs a deterministic stub, not a model, over made-up telemetry. The stub
drafts from the evidence it is given. False claims appear only when you add them,
and they are labeled as injected. [Three live models](#on-live-models) have been
through the same verifier too: 210 of their 212 claims shipped, and it held back a
cause that two of them named too early.

## Same claim, different evidence

The same claim, "the root cause was TLS certificate expiry", goes through the same
rule on two incidents:

| | INC-001 | INC-002 |
|---|---|---|
| Certificate, in the log it cites | expires in 29 days | expired at 02:12:00 |
| First error | connection acquire timeout | TLS handshake failed: certificate expired |
| Verdict | **Rejected** | **Shipped** |

The verifier isn't told which incident it is reading. There are four incidents and
four causes, and each cause ships on the one incident where it is true:

| Claimed cause | INC-001 | INC-002 | INC-003 | INC-004 |
|---|---|---|---|---|
| Retry storm | **shipped** | rejected | rejected | rejected |
| TLS certificate expiry | rejected | **shipped** | rejected | rejected |
| Database crash | rejected | rejected | **shipped** | rejected |
| Traffic surge | rejected | rejected | rejected | **shipped** |

Open `/contrast` in the workspace to see both verdicts side by side, with the
values and log lines that decided them. Or send all four incidents one identical
alert, with `POST /run?incident=INC-001` to `INC-004`: each report names a different
cause, the one its evidence supports.

## Architecture

```mermaid
flowchart LR
    A["Alert"] --> T["Triage"] --> E["Routed tools"]
    E -->|Summary| D["Draft claims"]
    D --> V{"Check facts and citations"}
    E -->|Full outputs| V
    V -->|Pass| S["Verified findings"]
    V -->|Fail| R["Rejection notes"]
```

Only triage and drafting can use a model. The public workspace uses the stub for
both. Follow a run through the [architecture diagrams](docs/ARCHITECTURE.md)
or explore [design decisions, tests and limits](docs/DESIGN.md).

## Links

- **Live demo:** https://zyrelyx-demo.tailfd8ca3.ts.net. It is this repository's
  container on one Mac, shared through a free tunnel, and stays up for judging
  through Jan 8, 2027. If it doesn't answer, one command below starts the same
  thing locally. See [Local hosting](docs/LOCAL_HOSTING.md).
- **Repo:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Measurements:** [v2 on the free stub](evidence/v2/),
  [v2 on three live models](evidence/v2/live/comparison.md), and
  [v1 on a live model](evidence/eval_results_live_remediated.md).
- **v1 recording, for history:** `demo/demo-video.mp4` shows the first version on
  a live model. It is not the v2 demo and does not show the workspace described
  here. The v2 video belongs on the Devpost page.
- **QA status:** see [the QA checkpoint](.qa/CHECKPOINT.md).

## How a cause is decided

Each cause has one rule in [`app/causes.py`](app/causes.py), made of typed checks.
A cause ships only if it cites exactly these sources and every check holds:

| Cause | Must cite | Checks |
|---|---|---|
| TLS certificate expiry | `logs:payments-api` | The certificate had expired by the first error, and that error is a failed handshake with it |
| Database crash | `metrics:pool` | Database readings are missing for 3 or more minutes in a row, connections drop to 0 with them, and there was no queue or full pool before |
| Traffic surge | `metrics:clients`, `metrics:http` | Requests stay at 1.5 times normal for 3 or more minutes in a row, rise by the time latency or errors pass their limits, and retries explain less than half of the rise |
| Retry storm | `events:deploys`, `logs:checkout-api`, `metrics:clients`, `metrics:pool` | A deploy, then no backoff in the client's config, then over 1,000 retries a minute, then a full pool, in that order |

A minute without a reading is unknown. It never counts toward the 3 minutes, and if
it could change the order of events, the cause is rejected and the note asks for that
reading.

The verifier, the evidence view and the counterfactual notes read the same checks,
so they can't disagree. A cause with no rule is rejected.

## What is in it

- **Judge workspace.** Pick an incident, add false claims and compare claimed
  with observed values beside the evidence that decided each one.
- **Counterfactual notes.** Every rejected claim says what would have to be true
  for it to ship. A corrected claim or changed evidence is offered only after the
  verifier has accepted it.
- **An outcome that follows from the evidence.** A report ends in a supported
  cause, no supported cause, no incident or insufficient evidence. A false alarm
  gets a short summary of what was checked, not an outage story.
- **Adaptive tool routing.** The alert picks the first tools, and the evidence
  decides which others run. Skipped tools are listed with the reason.
- **Fail-closed verifier.** Malformed claims are rejected with a reason and never
  stop a run.
- **An independent answer key.** `eval/oracle.py` tests the verifier against
  claims it labels itself, and counts wrong rejections as well as wrong approvals.
- **A live evaluation with a spending limit.** One command runs several models on
  the same scenarios under one budget. See [the results](#on-live-models) and
  [how to run it](#evaluate-live-models).
- **Versioned expectations.** Scenario files are never edited after the fact. A
  correction or a new scenario goes in its own folder and suite.
- **Durable state.** Traces and run limits are kept in SQLite (WAL mode) and
  survive restarts.
- **Free hosting.** One Compose command on ARM64 or AMD64, with no keys.

Two steps can use a model: triage and drafting. Routing, verification and the
report are ordinary code.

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
write yourself. The agent is not told which incident it got, and picks its own
tools unless you choose "Call every tool". Certificate expired, Database down and
Traffic surge send the same alert, a rise in errors. Retry storm keeps v1's alert,
which already mentions the deploy and the full pool. The results page shows:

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

## On live models

The demo needs no model. To see how the verifier handles drafts from real ones, three
models each drafted a report for seven of the made-up scenarios on Dec 29, 2026:

| | Claude Sonnet 5.6 | Gemini Helium | GPT-6.2 Sol |
|---|---|---|---|
| Scenarios that met their registered expectations | 7 of 7 | 7 of 7 | 7 of 7 |
| Claims shipped | 69 | 71 | 70 |
| Claims rejected | 1 | 1 | 0 |
| Model time per run, median | 10.9 s | 18.9 s | 11.9 s |
| Cost | $0.15 | $0.14 | $0.16 |

Both rejected claims named a cause too early. Given only the first ten minutes of the
retry storm, two models already called it the cause, before the pool was full. The full
window supports that cause. Those ten minutes don't.

What this doesn't show:

- **Which model is best, or how often one is wrong.** There is one run per scenario, so
  a claim more or less can be chance.
- **How the verifier copes with bad drafts.** These were good: 210 of 212 claims
  shipped. The breaker and the answer key, described below, test bad ones.
- **What the app would do with these models.** It gives a call 8 seconds, and 18 of the
  42 calls took longer. In 16 of the 21 runs, the stub would have finished the report.

[The comparison](evidence/v2/live/comparison.md) has the reasons and times. Anyone can
[check the verdicts again](#evaluate-live-models), offline and for free.

## Limits

- **Everything is synthetic.** There are four made-up incidents and no connector to
  a real monitoring system. Routing keywords and limits are tuned to them.
- **The rules were written against those four incidents**, by the same author. The
  checks and their limits, such as 1.5 times normal traffic, are judgment calls.
- **A supported cause is not a proven one.** It means the checks for that cause
  hold in this evidence. They don't rule out every other explanation. The JSON
  outcome is called `cause_confirmed`, which promises more than that.
- **Four causes have a rule.** Any other cause is rejected, even if it is true.
- **The live evaluation is small.** It is one run per scenario on the same made-up
  incidents. The prompt tells the model the citation rule and which four causes it can
  name. The app's default live model, `anthropic/claude-haiku-4.5`, was not in it.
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
  already accepted, the `evidence_needed`, or how to `rerun`. A rejected cause also
  lists its `unmet_checks` and the `evidence_changes` that would make it ship. The
  note tells a skipped source apart from one that does not exist. A cause the
  verifier has no rule for is `not_provable`.
- Every report has an `outcome`: `cause_confirmed`, `cause_not_confirmed`,
  `no_incident` or `insufficient_evidence`. It follows from the verdicts and the
  evidence, so a drafter can't declare it.
- `POST /run?incident=INC-002` picks the incident to replay. It is never part of
  the alert, so nothing the agent reads says which one it is.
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
.venv/bin/python -m eval.run_eval --provider stub --suite v3 --out /tmp/eval-v3
```

`v1` is the original pre-registration in `scenarios/` and the default. `s05`
fails there by one expectation, as published. `v2` uses the same scenarios, but
`scenarios/v2/s05.json` replaces the original `s05` expectation, for the reason
in `evidence/s05_root_cause.md`. `v3` adds five scenarios to `v2`: the three other
incidents, a false alarm and a misleading alert. Each report names the suite and
the version used for every scenario. In every suite the harness adds the
registered false claims to each run, and the suite fails if any of them ships or
is missing from the rejected claims.

Attack the verifier (no API calls):

```bash
.venv/bin/python -m eval.breaker --out /tmp/breaker
```

It injects ten false claims and two tool failures, changes one fact at a time in
every claim that ships (93 of 93 caught), and claims each cause on every incident.
It exits 1 if anything false gets through or a true cause is refused.

Check the verifier against an answer key it did not write (no API calls):

```bash
.venv/bin/python -m eval.oracle --out /tmp/oracle
```

The scenario evals re-check shipped claims with the verifier itself, so they can't
show that it is right. This one builds 196 seeded variants of the four
incidents, some with a broken causal chain or missing readings, and works out from
the raw records which claims are true. In the recorded run, 0 of 9,480 false claims
shipped and 0 of 2,930 true ones were rejected. Each cause is true in 13 to 15 of the
200 and false in the rest, so a verifier that accepts or rejects a cause by its name
fails. So does one that takes readings minutes apart for minutes in a row. All 2,958
true claims with one citation too many or too few were rejected, which is the cost of
the exact-citation rule. The variants and claims are generated, so this says nothing
about real telemetry. See [the full report](evidence/v2/oracle.md).

### Evaluate live models

Several models draft claims for the same scenarios through OpenRouter, one after
the other, under one shared budget. First, the estimate. It is free and needs no key:

```bash
.venv/bin/python -m eval.live_run
```

Then the run, which spends money:

```bash
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
.venv/bin/python -m eval.live_run --run
```

| | Default | Change it with |
|---|---|---|
| Models, in order | `anthropic/claude-sonnet-5.6`, `google/gemini-helium`, `openai/gpt-6.2-sol` | `--models` |
| Baseline from v1, `anthropic/claude-haiku-4.5` | off | `--baseline` |
| Budget, all models together | $1.00 | `--budget` |
| Scenarios from suite v3 | `s01` and `s10` to `s15`. The rest repeat a prompt or only reword the alert | `--scenarios`, or `--scenarios all` |

The estimate for the defaults is about $0.55, at OpenRouter's prices on Dec 29,
2026. How the limit works:

- Before each call, the most it could cost is set aside: a token for every byte of
  the prompt, at the highest price listed for one, and the longest reply allowed. If
  that doesn't fit what is left, the call isn't sent.
- Each request caps its reply, and goes only to providers that respect the cap.
- A request can also cap the price of a prompt and of a reply, but not the price of
  writing a prompt to a cache, which some providers do unasked. So it names the
  providers that may answer: those whose every price is listed, and none higher than
  what was set aside. That list is read just before a model's first call.
- A model is skipped, and the skip is recorded, if its estimate no longer fits or no
  provider's prices are known to fit.
- A call that times out or doesn't report its cost counts at its worst case.
- `ledger.jsonl` keeps the total between runs. Running the command again keeps the
  answers it has and asks only for the missing ones.
- Stay on one commit until the run is complete. Answers from other code are set
  aside and asked for again, out of the same budget.
- To repeat the published run, give it a new folder with `--out`. That starts a new
  budget, which doesn't count what was spent before.

**What this can't rule out:** a provider that raises its cache price after the list
was read, or that bills more than it lists. The harness stops that model after the
first such call, but that call is already paid. So give the OpenRouter key a credit
limit of its own. That is the outer cap, and it doesn't depend on this code.

Results go to `evidence/v2/live/`: a file per model with every rejected claim and
its reason, and a comparison of shipped and rejected counts, cost and time. If a
model fails and the stub finishes the run, that run is not counted as the model's.
A call may take 60 seconds here. The app allows 8, so with a slower model the stub
would often finish the run there. The comparison counts the calls over that limit.
The key is read only from the environment and never written. Anyone can check saved
results again, offline and without a key:

```bash
.venv/bin/python -m eval.live_run --check
```

The published run was made at commit `ef39b59`. Two things changed after it. Causes now
need readings in consecutive minutes: `--check` judges the saved claims by the current
rules, and every one still gets the same verdict. And requests now name the providers
that may answer, which has been tested only against a fake OpenRouter.

Measure stub latency (no API calls):

```bash
.venv/bin/python -m eval.bench_latency --out /tmp/latency
```

It exits 1 if any run errors, returns the wrong result or passes a generous time
limit. The recorded run, on a 4-CPU Linux x86_64 machine:

| In-process run time | Runs | p50 | p95 | max |
|---|---|---|---|---|
| Retry storm with three false claims | 100 | 10.69 ms | 20.98 ms | 32.95 ms |
| The same, with two injected tool failures | 50 | 214.41 ms | 226.19 ms | 244.32 ms |

About 200 ms of each failure run is deliberate waiting before retries. Verifying
claims takes 2.52 ms at p50, about half of it writing the counterfactual notes. HTTP
and page rendering are not included. The machine is a shared VM, and its speed varies:
earlier the same day, runs took half as long. Per-stage times are in
[the full report](evidence/v2/bench_latency.md).

Run the pipeline once (CLI):

```bash
.venv/bin/python -m app.run_once            # scripted incident, prints verified report
```

Run the server:

```bash
.venv/bin/uvicorn app.server:app --port 3000
# GET  /            judge workspace: pick an incident, add a false claim, run it
# GET  /contrast    the same claim judged on different evidence (?claim=db_crash)
# POST /workspace/run  run the workspace form in stub mode, returns a page
# POST /run         run an incident (?incident=INC-002), returns the verified report
#                   JSON (tool_outputs holds the exact evidence the verifier checked)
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
