"""Assemble the importable n8n workflow JSON from the Code-node scripts in ./code.

The scripts live in .js files so they can be read and reviewed normally; the generated
workflows/competitive_analysis.json is what gets imported into n8n. No secrets are involved:
nodes reference n8n credentials by id/name only.

Usage: python3 n8n/build_workflow.py
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

HERE = Path(__file__).parent
WEBHOOK_CRED = {"httpHeaderAuth": {"id": "pkWebhookAuth001", "name": "PackIntel webhook secret"}}
CALLBACK_CRED = {"httpHeaderAuth": {"id": "pkCallbackAuth01", "name": "PackIntel callback secret"}}
ANTHROPIC_CRED = {"httpHeaderAuth": {"id": "pkAnthropicKey01", "name": "Anthropic API key"}}
USER_AGENT = "PackIntelResearchBot/0.1 (competitive-analysis proof of concept)"


def code_node(name: str, script: str, position: list[int], on_error: str | None = None) -> dict:
    node = {
        "name": name,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": position,
        "parameters": {"jsCode": (HERE / "code" / script).read_text()},
    }
    if on_error:
        node["onError"] = on_error
    return node


def headers(*pairs: tuple[str, str]) -> dict:
    return {
        "sendHeaders": True,
        "headerParameters": {"parameters": [{"name": k, "value": v} for k, v in pairs]},
    }


nodes = [
    {
        "name": "Webhook",
        "type": "n8n-nodes-base.webhook",
        "typeVersion": 2.3,  # 2.3+ stores the auth header as **hidden** in executions
        "position": [0, 300],
        "webhookId": "5d0c0f4e-6b8a-4c43-9d6e-0f6a2b7c1a11",
        "parameters": {
            "httpMethod": "POST",
            "path": "competitive-analysis",
            "authentication": "headerAuth",
            "responseMode": "responseNode",
            "options": {},
        },
        "credentials": WEBHOOK_CRED,
    },
    {
        "name": "Accept request",
        "type": "n8n-nodes-base.respondToWebhook",
        "typeVersion": 1.5,
        "position": [220, 300],
        "parameters": {
            "respondWith": "json",
            "responseBody": "={{ JSON.stringify({ execution_id: $execution.id }) }}",
            "options": {"responseCode": 202},
        },
    },
    code_node("Discover pages", "discover_pages.js", [440, 300], "continueErrorOutput"),
    {
        "name": "Fetch pages",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.5,
        "position": [660, 280],
        "onError": "continueRegularOutput",
        "parameters": {
            "url": "={{ $json.url }}",
            **headers(("User-Agent", USER_AGENT)),
            "options": {
                "batching": {"batch": {"batchSize": 3, "batchInterval": 1000}},
                "timeout": 15000,
                "response": {
                    "response": {"fullResponse": True, "neverError": True, "responseFormat": "text"}
                },
            },
        },
    },
    code_node("Extract text", "extract_text.js", [880, 280], "continueErrorOutput"),
    code_node(
        "Build Claude request", "build_claude_request.js", [1100, 280], "continueErrorOutput"
    ),
    {
        "name": "Call Claude",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.5,
        "position": [1320, 280],
        "onError": "continueErrorOutput",
        "retryOnFail": True,
        "maxTries": 3,
        "waitBetweenTries": 5000,
        "parameters": {
            "method": "POST",
            "url": "https://api.anthropic.com/v1/messages",
            "authentication": "genericCredentialType",
            "genericAuthType": "httpHeaderAuth",
            **headers(
                ("anthropic-version", "2026-10-21"),
                ("anthropic-beta", "server-side-fallback-2026-07-01"),
            ),
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($json.body) }}",
            "options": {"timeout": 600000},
        },
        "credentials": ANTHROPIC_CRED,
    },
    code_node("Parse report", "parse_report.js", [1540, 260], "continueErrorOutput"),
    code_node("Build failure", "build_failure.js", [1540, 520]),
    {
        "name": "Send result to backend",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.5,
        "position": [1780, 300],
        "retryOnFail": True,
        "maxTries": 3,
        "waitBetweenTries": 3000,
        "parameters": {
            "method": "POST",
            "url": "={{ $('Webhook').first().json.body.callback_url }}",
            "authentication": "genericCredentialType",
            "genericAuthType": "httpHeaderAuth",
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($json) }}",
            "options": {"timeout": 30000},
        },
        "credentials": CALLBACK_CRED,
    },
]


def link(*targets: str) -> list[list[dict]]:
    return [[{"node": t, "type": "main", "index": 0}] for t in targets]


# Nodes with onError=continueErrorOutput have two outputs: [success, error].
connections = {
    "Webhook": {"main": link("Accept request")},
    "Accept request": {"main": link("Discover pages")},
    "Discover pages": {"main": link("Fetch pages", "Build failure")},
    "Fetch pages": {"main": link("Extract text")},
    "Extract text": {"main": link("Build Claude request", "Build failure")},
    "Build Claude request": {"main": link("Call Claude", "Build failure")},
    "Call Claude": {"main": link("Parse report", "Build failure")},
    "Parse report": {"main": link("Send result to backend", "Build failure")},
    "Build failure": {"main": link("Send result to backend")},
}

workflow = {
    "id": "pkCompetitiveAn1",
    "name": "Competitive analysis (reusable)",
    "active": False,
    "nodes": [{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, n["name"])), **n} for n in nodes],
    "connections": connections,
    "settings": {"executionOrder": "v1", "saveDataSuccessExecution": "all"},
    "pinData": {},
}

out = HERE / "workflows" / "competitive_analysis.json"
out.write_text(json.dumps(workflow, indent=2) + "\n")
print(f"wrote {out.relative_to(HERE.parent)}")
