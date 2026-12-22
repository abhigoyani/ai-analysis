#!/usr/bin/env bash
# End-to-end demo for two customers through the same backend and the same n8n workflow.
#
#   KEY_A=pk_... KEY_B=pk_... bash scripts/demo.sh
#
# REQ_A / REQ_B override the request files (e.g. copies with your own recipient addresses).
#
# Prerequisites: stack running, workflow bootstrapped, both customers have connected Gmail,
# and examples/customer_{a,b}_request.json point at recipient inboxes you control.
set -euo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://localhost:8000}
: "${KEY_A:?set KEY_A}" "${KEY_B:?set KEY_B}"
REQ_A=${REQ_A:-examples/customer_a_request.json}
REQ_B=${REQ_B:-examples/customer_b_request.json}

call() { # call <key> <method> <path> [json-file]
  local key=$1 method=$2 path=$3 body=${4:-}
  curl -s -X "$method" "$API$path" -H "Authorization: Bearer $key" \
    ${body:+-H 'Content-Type: application/json' -d @"$body"}
}
status_code() { curl -s -o /dev/null -w '%{http_code}' -X "$2" "$API$3" -H "Authorization: Bearer $1"; }

echo "== Connected sender accounts"
echo "A: $(call "$KEY_A" GET /v1/email-connections | jq -c '.[] | {email_address, status}')"
echo "B: $(call "$KEY_B" GET /v1/email-connections | jq -c '.[] | {email_address, status}')"

echo "== Submitting one analysis per customer (same workflow)"
A_ID=$(call "$KEY_A" POST /v1/analyses "$REQ_A" | jq -r .id)
B_ID=$(call "$KEY_B" POST /v1/analyses "$REQ_B" | jq -r .id)
echo "A: $A_ID"
echo "B: $B_ID"

wait_for() { # wait_for <key> <id>
  local status
  while :; do
    status=$(call "$1" GET "/v1/analyses/$2" | jq -r .status)
    printf '  %s %s\n' "$2" "$status"
    [[ $status == completed || $status == failed ]] && break
    sleep 10
  done
}
echo "== Waiting for results (a few minutes: research + LLM)"
wait_for "$KEY_A" "$A_ID"
wait_for "$KEY_B" "$B_ID"

mkdir -p docs/samples
for pair in "a:$KEY_A:$A_ID" "b:$KEY_B:$B_ID"; do
  IFS=: read -r name key id <<<"$pair"
  call "$key" GET "/v1/analyses/$id/report?format=json" >"docs/samples/customer_${name}_report.json"
  call "$key" GET "/v1/analyses/$id/report?format=html" >"docs/samples/customer_${name}_report.html"
  call "$key" GET "/v1/analyses/$id/report?format=markdown" >"docs/samples/customer_${name}_report.md"
  echo "Saved docs/samples/customer_${name}_report.{json,html,md}"
done

echo "== Isolation: Customer A tries to read and send Customer B's report"
echo "  GET B's analysis with A's key      -> HTTP $(status_code "$KEY_A" GET "/v1/analyses/$B_ID")"
echo "  Deliver B's report with A's key    -> HTTP $(status_code "$KEY_A" POST "/v1/analyses/$B_ID/deliveries")"

echo "== Delivering each report from its own customer's Gmail"
call "$KEY_A" POST "/v1/analyses/$A_ID/deliveries" | jq -c '{status, sender_email, recipient_email, provider_message_id, error_message}'
call "$KEY_B" POST "/v1/analyses/$B_ID/deliveries" | jq -c '{status, sender_email, recipient_email, provider_message_id, error_message}'
