from tests.conftest import CALLBACK_HEADERS, analysis_request, complete_analysis, sample_report


def _submit(client, customer):
    return client.post("/v1/analyses", headers=customer.headers, json=analysis_request()).json()[
        "id"
    ]


def test_callback_requires_secret(client, customer_a):
    analysis_id = _submit(client, customer_a)
    body = {"analysis_id": analysis_id, "status": "failed"}
    assert client.post("/internal/n8n/callback", json=body).status_code == 401
    wrong = {"X-Callback-Secret": "nope"}
    assert client.post("/internal/n8n/callback", headers=wrong, json=body).status_code == 401


def test_completed_callback_stores_report(client, customer_a):
    analysis_id = _submit(client, customer_a)
    complete_analysis(client, analysis_id)

    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert analysis["status"] == "completed"
    assert analysis["report"]["sources"][0]["url"] == "https://acme.example/pricing"
    assert analysis["report"]["model"] == "claude-sonnet-5-5"


def test_failed_callback_records_stage_and_message(client, customer_a):
    analysis_id = _submit(client, customer_a)
    client.post(
        "/internal/n8n/callback",
        headers=CALLBACK_HEADERS,
        json={
            "analysis_id": analysis_id,
            "status": "failed",
            "error": {"stage": "llm", "message": "Anthropic API returned 401"},
        },
    )
    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert (analysis["status"], analysis["error_stage"]) == ("failed", "llm")
    assert analysis["error_message"] == "Anthropic API returned 401"


def test_invalid_report_fails_validation(client, customer_a):
    analysis_id = _submit(client, customer_a)
    report = sample_report()
    del report["recommendations"]
    client.post(
        "/internal/n8n/callback",
        headers=CALLBACK_HEADERS,
        json={"analysis_id": analysis_id, "status": "completed", "report": report},
    )
    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert (analysis["status"], analysis["error_stage"]) == ("failed", "report_validation")


def test_final_state_is_not_overwritten(client, customer_a):
    analysis_id = _submit(client, customer_a)
    complete_analysis(client, analysis_id)
    response = client.post(
        "/internal/n8n/callback",
        headers=CALLBACK_HEADERS,
        json={"analysis_id": analysis_id, "status": "failed", "error": {"message": "late"}},
    )
    assert response.json()["accepted"] is False
    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert analysis["status"] == "completed"
