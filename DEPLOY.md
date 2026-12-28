# Deploy

For local hosting, use Docker Compose as described in the [README](README.md).
This page covers Google Cloud Run.

> **Status on Dec 28, 2026:** the v1 service returns 500 on `/` and 503 on
> `/health`. The error pages come from Google's front end, not from this app,
> so the container is not serving. The cause is not known without access to
> the service's logs. This version has not been deployed.

## Find out why v1 is down

```sh
gcloud run services describe zyrelyx-incident-agent --region us-central1
gcloud run services logs read zyrelyx-incident-agent --region us-central1 --limit 50
```

Check that billing is still active on the project as well.

## Deploy the stub demo

You need an authenticated `gcloud`, a selected project and active billing.

```sh
./deploy.sh
python3 scripts/smoke.py https://YOUR-SERVICE-URL
```

The script caps the service at one instance, because traces and run limits
live in that instance's SQLite file. Cloud Run's disk is temporary, so traces
are lost when the instance stops. Use a host with a persistent disk if they
must survive.

To avoid cold starts during judging, change `--min-instances 0` to `1` and
redeploy. This keeps one instance running and billed, so set it back afterwards.

## Deploy with a live provider

Store the provider key and a run token in Secret Manager, then pass their
references:

```sh
LLM_PROVIDER=openrouter \
PROVIDER_KEY_SECRET=incident-provider-key:1 \
RUN_TOKEN_SECRET=incident-run-token:1 \
./deploy.sh
```

Callers must then send `Authorization: Bearer <token>`. This applies to the
stub demo too, and the workspace shows a field for the token.

## Remove the service

```sh
gcloud run services delete zyrelyx-incident-agent --region us-central1
```
