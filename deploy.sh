#!/bin/sh
# Zyrelyx Incident Agent — Cloud Run deploy script
#
# Prerequisites:
#   - Requires a GCP billing account with a card on file (expected charge $0 on free tier).
#   - Requires ANTHROPIC_API_KEY set via --set-secrets or env before switching LLM_PROVIDER=anthropic.
#     The default deploy uses LLM_PROVIDER=stub and needs no API key.
#
# Post-deploy smoke check:
#   curl the deployed Cloud Run URL, expect HTTP 200 and the string 'Verified Incident Response'.
#   Example: curl -s https://<your-service-url>/ | grep 'Verified Incident Response'
set -eu

gcloud run deploy zyrelyx-incident-agent --source . --region us-central1 --platform managed --allow-unauthenticated --min-instances 0 --max-instances 2 --cpu 1 --memory 512Mi --set-env-vars LLM_PROVIDER=${LLM_PROVIDER:-stub},LLM_MODEL=${LLM_MODEL:-claude-haiku-5-5}
