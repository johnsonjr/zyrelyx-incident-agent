# Deploy Runbook — Zyrelyx Incident Agent

> **Status: Deployment has NOT been run yet; it is blocked on JJ's GCP billing card.**

## Prerequisites

- `gcloud` CLI installed and authenticated (`gcloud auth login`, `gcloud config set project <PROJECT_ID>`)
- GCP project with billing enabled — **requires a billing account with a card on file (JJ action)**. Expected charge is $0 on the Cloud Run free tier at the configured scale-to-zero settings.
- No API key needed for the default stub deploy.

## Deploy

```sh
./deploy.sh
```

This runs:

```sh
gcloud run deploy zyrelyx-incident-agent --source . --region us-central1 --platform managed --allow-unauthenticated --min-instances 0 --max-instances 2 --cpu 1 --memory 512Mi --set-env-vars LLM_PROVIDER=stub,LLM_MODEL=claude-haiku-5-5
```

Post-deploy smoke check: `curl` the service URL returned by the deploy — expect HTTP 200 and the string `Verified Incident Response`.

## Flip to the live LLM

By default the service runs with `LLM_PROVIDER=stub` (no external calls, no cost).

To use the live model:

1. Provide `ANTHROPIC_API_KEY` — via Secret Manager and `--set-secrets`, or as an env var in your deploy environment. Do not commit the key.
2. Redeploy with the provider flipped:

```sh
LLM_PROVIDER=anthropic ./deploy.sh
```

`LLM_MODEL` defaults to `claude-haiku-5-5`; override it the same way if needed (`LLM_MODEL=<model> LLM_PROVIDER=anthropic ./deploy.sh`).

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
