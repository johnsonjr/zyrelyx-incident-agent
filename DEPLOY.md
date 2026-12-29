# Cloud Run runbook (optional)

> **v2 is not deployed to Cloud Run.** Judges use the free Compose and tunnel
> setup in [docs/LOCAL_HOSTING.md](docs/LOCAL_HOSTING.md). v1 ran on Cloud Run
> from Dec 5, 2026 and no longer responds; see
> [evidence/DEPLOYMENT.md](evidence/DEPLOYMENT.md).

Follow this only to host v2 on Google Cloud. It needs a billing account and can
cost money.

## Prerequisites

- `gcloud` CLI installed and authenticated (`gcloud auth login`, `gcloud config set project <PROJECT_ID>`)
- GCP project with billing enabled, which requires a card on file. The script scales to zero when idle. Check current Cloud Run pricing before you deploy.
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

## Avoiding cold starts during judging (Jan 1–8, 2027)

Change `--min-instances 0` to `--min-instances 1` in `deploy.sh` and deploy
again. A warm instance is billed for as long as it runs, so set it back to `0`
and redeploy after Jan 8.

## Rollback

Delete the service entirely:

```sh
gcloud run services delete zyrelyx-incident-agent --region us-central1 --platform managed
```
