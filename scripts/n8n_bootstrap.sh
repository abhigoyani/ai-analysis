#!/usr/bin/env bash
# Load credentials and the reusable workflow into the local n8n container, then publish it.
# Secrets are read from .env, written to a temp file inside the container only, and deleted.
set -euo pipefail
cd "$(dirname "$0")/.."

set -a; source .env; set +a
for var in N8N_WEBHOOK_SECRET N8N_CALLBACK_SECRET ANTHROPIC_API_KEY; do
  [[ -n "${!var:-}" ]] || { echo "Missing $var in .env" >&2; exit 1; }
done

credentials=$(python3 - <<'PY'
import json, os
def header_cred(cid, name, header, env):
    return {"id": cid, "name": name, "type": "httpHeaderAuth",
            "data": {"name": header, "value": os.environ[env]}}
print(json.dumps([
    header_cred("pkWebhookAuth001", "PackIntel webhook secret", "X-Webhook-Secret", "N8N_WEBHOOK_SECRET"),
    header_cred("pkCallbackAuth01", "PackIntel callback secret", "X-Callback-Secret", "N8N_CALLBACK_SECRET"),
    header_cred("pkAnthropicKey01", "Anthropic API key", "x-api-key", "ANTHROPIC_API_KEY"),
]))
PY
)

docker compose exec -T n8n sh -c 'umask 077; cat > /tmp/credentials.json' <<<"$credentials"
docker compose exec -T n8n sh -c 'n8n import:credentials --input=/tmp/credentials.json; rm -f /tmp/credentials.json'

docker compose exec -T n8n sh -c 'cat > /tmp/workflow.json' < n8n/workflows/competitive_analysis.json
docker compose exec -T n8n sh -c 'n8n import:workflow --input=/tmp/workflow.json; rm -f /tmp/workflow.json'
docker compose exec -T n8n n8n publish:workflow --id=pkCompetitiveAn1

echo "Restarting n8n so the published webhook is registered..."
docker compose restart n8n >/dev/null
echo "Done. Workflow 'Competitive analysis (reusable)' is live at /webhook/competitive-analysis"
