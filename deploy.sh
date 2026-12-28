#!/bin/sh
# Deploy the deterministic demo by default. Running this script requires authorization.
set -eu

provider=${LLM_PROVIDER:-stub}
variables="LLM_PROVIDER=$provider"
if [ -n "${LLM_MODEL:-}" ]; then
  variables="$variables,LLM_MODEL=$LLM_MODEL"
fi

case "$provider" in
  stub) set -- ;;
  openrouter|anthropic)
    case "$provider" in
      openrouter) key_variable=OPENROUTER_API_KEY ;;
      anthropic) key_variable=ANTHROPIC_API_KEY ;;
    esac
    : "${PROVIDER_KEY_SECRET:?Set the Secret Manager name and version for the provider key}"
    : "${RUN_TOKEN_SECRET:?Set the Secret Manager name and version for the run token}"
    set -- --set-secrets "$key_variable=$PROVIDER_KEY_SECRET,RUN_API_TOKEN=$RUN_TOKEN_SECRET"
    ;;
  *) printf 'Unknown provider: %s\n' "$provider" >&2; exit 2 ;;
esac

# One instance, because traces and run limits live in that instance's SQLite file.
gcloud run deploy zyrelyx-incident-agent --source . --region us-central1 \
  --platform managed --allow-unauthenticated --min-instances 0 --max-instances 1 \
  --cpu 1 --memory 512Mi --set-env-vars "$variables" "$@"
