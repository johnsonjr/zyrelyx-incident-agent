# Verified Incident Response — a verification-first multi-agent on-call copilot

An alert fires. A triage agent classifies it. Diagnostic agents run real tool
calls against a telemetry service (logs / metrics / health / deploy events). A
draft incident report is assembled in which **every claim cites a tool-output
id**. Then a separate **verifier agent** checks each claim against the tool
evidence and rejects anything the evidence does not support. Only verified
claims ship — as an incident timeline plus a postmortem draft, with
OpenTelemetry traces for every step.

The demo scenario is synthetic telemetry (labelled as such everywhere it
appears): "Retry storm drowns the payments DB pool" — a bad deploy removes
retry backoff, a connection pool saturates, and a plausible-but-false claim
("the TLS certificate expired") is planted in the telemetry for the verifier
to catch if it is drafted (the deterministic provider drafts it every time;
the verifier's catch rate on injected false claims is 10/10 — see
`evidence/`).

## Links

- **Repo:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Demo video:** `demo/demo-video.mp4` (179s, narrated, captioned;
  production notes in `evidence/RECORDING_NOTES.md`)
- **Live URL:** pending the Cloud Run deploy (Bolt B3 — `deploy.sh` is
  one-command ready; blocked on the hosting billing step)

## Status

- Built fresh during the **Dec 1–7, 2026** Zyrelyx sprint window. No code from
  any pre-window project.
- LLM access sits behind ONE client interface (`app/llm.py`), provider chosen
  by env: `LLM_PROVIDER=openrouter` (default live route, model
  `LLM_MODEL=anthropic/claude-haiku-4.5`), `LLM_PROVIDER=anthropic` (direct
  Anthropic API, Claude Haiku 5.5), or `LLM_PROVIDER=stub` (deterministic
  offline provider used in tests).
- The verifier is evidence logic, not vibes: a claim ships only if its cited
  tool outputs exist and its stated facts match the telemetry values.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp hooks/pre-commit .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
```

Run the tests:

```bash
.venv/bin/pytest
```

Run the pipeline once (CLI):

```bash
.venv/bin/python -m app.run_once            # scripted incident, prints verified report
```

Run the server:

```bash
.venv/bin/uvicorn app.server:app --port 8080
# GET  /            status page
# POST /run         run the scripted incident, returns the verified report JSON
# GET  /traces      list recent incident traces
# GET  /traces/<id> one trace waterfall (JSON)
```

## Secrets

API keys only via environment variables (`OPENROUTER_API_KEY`,
`ANTHROPIC_API_KEY`), never committed. The pre-commit hook in
`hooks/pre-commit` greps staged files for key patterns and blocks the commit
if it finds one.
