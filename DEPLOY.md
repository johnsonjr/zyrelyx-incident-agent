# Deploy Runbook — Zyrelyx Incident Agent

> **Status: Deployment has NOT been run yet; it is blocked on JJ's GCP billing card.**

To host the demo for free on a Mac instead, see
[docs/LOCAL_HOSTING.md](docs/LOCAL_HOSTING.md).

## Prerequisites

- `gcloud` CLI installed and authenticated (`gcloud auth login`, `gcloud config set project <PROJECT_ID>`)
- GCP project with billing enabled — **requires a billing account with a card on file (JJ action)**. Expected charge is $0 on the Cloud Run free tier at the configured scale-to-zero settings.
- No API key needed for the default stub deploy.

## Deploy

```sh
./deploy.sh
```

The script deploys the public stub demo with up to two Cloud Run instances.
It sets `LLM_PROVIDER=stub`. Run limits apply to each instance
separately. After deployment, verify `GET /health`, run `POST /run` and
inspect the corresponding trace through `GET /traces/{id}`. Verify the
published URL from a fresh session before adding it to Devpost.

## Configure a live provider

For an authorized live deployment, set `LLM_PROVIDER` to `anthropic` or
`openrouter` when running `./deploy.sh`. Set `PROVIDER_KEY_SECRET` and
`RUN_TOKEN_SECRET` to Secret Manager references such as
`incident-provider-key:1` and `incident-run-token:1`. The script maps the
first to the provider API key and the second to `RUN_API_TOKEN`. Send
`Authorization: Bearer <token>` with `POST /run` and confirm the provider,
model and `degraded_mode` field in the result.

Direct Anthropic defaults to `claude-haiku-5-5`. OpenRouter defaults to
`anthropic/claude-haiku-4.5`. Set `LLM_MODEL` to override the relevant default.

Trace reads are public on the demo deployment. Use synthetic alerts and
telemetry. The image stores traces and run counts in `/data`, which on Cloud Run
is lost when the instance stops. The files use SQLite WAL mode, which needs a
local disk: the app refuses to start if `/data` can't support it, and network
file shares are not safe for it.

## Judging week option (Dec 8–12)

To avoid cold starts while judges are evaluating, pin one warm instance for Dec 8–12 only:

- Edit `deploy.sh`: change `--min-instances 0` to `--min-instances 1`, then run `./deploy.sh`.
- Cost: ≈$1.62 for the week at 1 CPU / 512Mi.
- **After Dec 13:** set `--min-instances` back to `0` and redeploy, so the service returns to scale-to-zero ($0 idle).

## Rollback

Delete the service entirely:

```sh
gcloud run services delete zyrelyx-incident-agent --region us-central1 --platform managed
```
