# Verified Holmes

Holmes proposes, the evidence decides.

[HolmesGPT](https://github.com/HolmesGPT/holmesgpt) is an open-source SRE agent
(Apache-2.0, a CNCF Sandbox project). In this optional mode it investigates our
incident and proposes findings. Then the same verifier that checks this app's own
agents ships or rejects each finding. The point is that the verifier doesn't care
who made a claim, so it can sit behind other SRE agents too.

HolmesGPT is a third-party input here, not part of the core. The app, its image,
its tests and CI run without it.

## Status

As of Dec 29, 2026:

| Part | State |
|---|---|
| A live run on a real model | **Done once.** HolmesGPT 0.50.0 with Claude Sonnet 5.6, for $0.0465. All 12 claims shipped. See [the live run](#the-live-run) |
| The second recording | **Synthetic fixture, not a live Holmes run.** Written by hand to reach every kind of verdict |
| Adapter, verifier, runner and workspace page | Work, and are tested in CI without a network. CI also checks the saved live answer again |
| The connection to HolmesGPT | Also tested end to end against a local stand-in for OpenRouter that gives scripted replies |

## The live run

It ran on Dec 29, 2026, at commit `df7001f`, with [the command below](#run-it-live).

| | |
|---|---|
| Agent and model | HolmesGPT 0.50.0 with Claude Sonnet 5.6, through OpenRouter |
| Model calls and cost | 2 calls, $0.0465 |
| Evidence opened | All 8 outputs |
| Holmes's claims | 12 shipped, 0 rejected |
| Files, as the run wrote them | [`evidence/holmes/2026-12-29T17-09-34Z-claude-sonnet-5.6/`](../evidence/holmes/2026-12-29T17-09-34Z-claude-sonnet-5.6/) |

**Holmes was right, and the verifier confirmed it.** Holmes blamed the retries of
checkout-api v2.14.0, which had no backoff, for filling the payments-api connection
pool. The facts of all 12 claims matched the evidence they cite.

So this run shows the verifier accepting a correct investigation. It doesn't show the
verifier catching a mistake by Holmes, because there was none to catch. Two checks on
the same answer show what would be rejected:

- **Planted false claims.** A button on the page adds this app's three registered
  false claims to Holmes's 12, and the verifier checks all 15 together. The three are
  rejected, and Holmes's 12 still ship. The page labels them "Planted, not from Holmes".
- **Altered claims.** A test takes Holmes's 12 claims and gets one fact wrong, or
  leaves out one citation, at a time. All 47 altered claims are rejected. The wrong
  numbers in them are far off, because the verifier accepts
  [close ones](../README.md#limits).

**Total spend.** Up to and including this run, the project's live runs on Dec 29 cost
$0.5008 of a shared $1 limit: $0.4543 for the model evaluation in
[PR #5](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/5), and $0.0465 here.

## How it works

The code is in [`app/integrations/holmes/`](../app/integrations/holmes/).

1. **Holmes reads only the captured evidence.** It gets one read-only tool, which
   returns one of the incident's eight outputs by id. It has no shell, web or
   Kubernetes access.
2. **Holmes answers in the verifier's claim form.** Each claim has a kind, its facts
   and the evidence ids it cites. A claim that is uncited, malformed or plain prose
   is kept as Holmes wrote it, and the verifier rejects it.
3. **The verifier decides.** It is the app's own, in `app/agents.py`, with no special
   case for Holmes. A claim can only rest on evidence that Holmes opened.
4. **A rejected claim says what would change the verdict**, as in the rest of the app.

## Try it for free

Open `/holmes` in the workspace. It opens with the live run, and the synthetic sample
is the second choice. To check the same two answers from the command line:

```sh
python3 scripts/run_holmes_verified.py --out /tmp/holmes \
  evidence/holmes/2026-12-29T17-09-34Z-claude-sonnet-5.6/recording.json
python3 scripts/run_holmes_verified.py --out /tmp/holmes
```

None of this calls a model, and the script needs no packages. Each time, the saved
answer goes through the verifier as it is now. The saved `verdicts.md` keeps the
wording from the day of the run.

The sample makes 12 claims. Seven ship and five are rejected:

| Rejected claim | Why |
|---|---|
| The error rate reached 45% | It peaked at 18.4% |
| An expiring TLS certificate was a cause | It had 29 days left |
| Database CPU was saturated | It cites a source that doesn't exist |
| checkout-api stayed healthy | True, but it cites evidence that was never opened |
| Customers were charged twice | It cites nothing |

## Run it live

HolmesGPT pins other versions of FastAPI, uvicorn and httpx than this app, so it
needs its own virtualenv. The install takes about 850 MB. From the repository root:

```sh
python3.12 -m venv ~/.venvs/holmes
~/.venvs/holmes/bin/pip install -r requirements-holmes.txt
```

Enter the OpenRouter key. Nothing shows while you paste it, so press Enter after:

```sh
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
```

See the price and the limit first. This calls no model:

```sh
~/.venvs/holmes/bin/python scripts/run_holmes_verified.py --live --dry-run
```

Then run it. This spends money, but never more than `--max-cost-usd`:

```sh
~/.venvs/holmes/bin/python scripts/run_holmes_verified.py --live \
  --model openrouter/anthropic/claude-sonnet-5.6 --max-cost-usd 0.30
```

**Cost.** The live run cost $0.0465, because Holmes opened all eight outputs in one
step and answered in the next. A run that opens one at a time without caching would
cost up to about $0.23. That is an estimate from the size of the real requests at
OpenRouter's price on Dec 29, 2026: $2 per million input tokens and $10 per million
output tokens.

**The limit.** Before each model call, the runner works out the most that call could
cost. If that could take the total past the limit, the call isn't made and the run
stops. After the call, the cost OpenRouter reports replaces the worst case. A model
without a published fixed price is refused. The runner counts only its own calls, so
set a credit limit on the OpenRouter key too.

**The key** is read from the environment. It is never saved, and it is hidden from
everything the script prints.

**Results** go to `evidence/holmes/<time>-<model>/`:

| File | Content |
|---|---|
| `recording.json` | Holmes's answer, the evidence it opened, its instructions, model, version and cost |
| `verdicts.json`, `verdicts.md` | The verifier's decision on each claim |

A run that fails, is cut off or reaches the limit writes no verdicts. A saved run can
be checked again for free, as [above](#try-it-for-free). Without `--out`, that writes
over the run's own verdicts.

To show another run in the workspace, copy its `recording.json` to
`app/integrations/holmes/recordings/<run>.json`, commit it, and update
[Status](#status). The page opens with the latest live run and keeps the others as
choices.

## What we found about HolmesGPT

From the source of version 0.50.0 (commit `72ab2fa`, Dec 18, 2026) and
[its docs](https://holmesgpt.dev/latest/), checked by running the package.

| Question | Answer |
|---|---|
| Package | `holmesgpt` 0.50.0 on PyPI, for Python 3.10 to 3.13 |
| Ways to run it | The command line (`holmes ask`), an HTTP server (`POST /api/chat`), or Python (`ToolCallingLLM.call`). **We use Python** |
| Models | Any that LiteLLM supports. OpenRouter needs the prefix `openrouter/` and `OPENROUTER_API_KEY` |
| Output | Free text, in `LLMResult.result`. Python and HTTP also accept a JSON schema as `response_format`. The command line does not |
| Limits | Steps and output tokens. There is no dollar limit |

**Why Python.** The command line turns on every built-in toolset that can run,
including `bash` and `internet`. Each can be turned off by name, but one that a later
version adds would be on. From Python we pass the full list of tools, which has one
entry. All of Holmes's model calls also go through one method there, which is where
the dollar limit sits.

**Custom tools** come in two forms. In YAML, each tool is a shell command and
`{{ name }}` becomes a parameter that the model fills in:

```yaml
toolsets:
  incident/evidence:
    description: "The captured telemetry of one past incident"
    prerequisites:
      - command: "test -d evidence"
    tools:
      - name: read_logs
        description: "Read the last lines of one service's log"
        command: "tail -n {{ lines }} evidence/{{ service }}.log"
```

In Python, a tool is a `Tool` subclass whose `_invoke()` returns a
`StructuredToolResult`, inside a `Toolset`. We use this form because it needs no shell
and records which evidence was opened.

**Traps in 0.50.0:**

- A toolset built in Python stays off until its `check_prerequisites()` has run.
- The Python pages of its docs pass `runbooks=config.get_runbook_catalog()`. The
  argument is now `skills=`, and that method is gone.
- It sends a `temperature`, which OpenRouter doesn't list for Claude Sonnet 5.6. The
  runner leaves it out.
- LiteLLM downloads a price list on import unless `LITELLM_LOCAL_MODEL_COST_MAP=True`.

We ask for the claim form in the instructions instead of using `response_format`,
because how a model combines a schema with tools can't be tested without a live call.
In the live run, that was enough: Holmes's whole answer was the claims, with no text
around them.

## Limits

- **Holmes is told how to fill in a claim.** Its instructions list the causes the
  verifier can check and the evidence each kind of claim has to cite. That is easier
  than finding them unaided, so 12 of 12 is not a score for investigating.
- **Rejected doesn't mean false.** It means that the cited evidence doesn't support
  the claim.
- **The verifier checks the facts of a claim, not its sentence.** The report text is
  rebuilt from the evidence, so Holmes's wording is shown but never ships.
- **It is one live run on one synthetic incident.** It says nothing about how good
  HolmesGPT is in general, or how often it makes a mistake that this verifier would
  catch.

## Tests

CI runs everything that doesn't need HolmesGPT. To run the rest with the real package,
still without a network or a key:

```sh
~/.venvs/holmes/bin/pip install pytest==9.2.0
~/.venvs/holmes/bin/python -m pytest --noconftest tests/test_holmes_live.py
```
