from datetime import UTC, datetime, timedelta

from app.db import SessionLocal
from app.models import Analysis
from tests.conftest import analysis_request


def test_submit_queues_then_runs_via_workflow(client, customer_a, workflow):
    response = client.post("/v1/analyses", headers=customer_a.headers, json=analysis_request())
    assert response.status_code == 202
    assert response.json()["status"] == "queued"

    # TestClient runs background tasks before returning, so the hand-off has happened.
    analysis = client.get(
        f"/v1/analyses/{response.json()['id']}", headers=customer_a.headers
    ).json()
    assert analysis["status"] == "running"
    assert analysis["n8n_execution_id"] == "exec-1"


def test_workflow_payload_is_minimal(client, customer_a, workflow):
    client.post("/v1/analyses", headers=customer_a.headers, json=analysis_request())
    payload = workflow.payloads[0]
    assert set(payload) == {
        "analysis_id",
        "callback_url",
        "model",
        "company",
        "competitors",
        "priorities",
        "report_schema",
    }
    assert "manager@example.com" not in str(payload)  # recipient is not the workflow's business
    assert str(customer_a.id) not in str(payload)


def test_trigger_failure_marks_analysis_failed(client, customer_a, workflow):
    workflow.fail = True
    analysis_id = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request()
    ).json()["id"]
    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert analysis["status"] == "failed"
    assert analysis["error_stage"] == "workflow_trigger"
    assert "unreachable" in analysis["error_message"]


def test_stale_running_analysis_times_out(client, customer_a):
    analysis_id = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request()
    ).json()["id"]
    with SessionLocal() as db:
        analysis = db.get(Analysis, __import__("uuid").UUID(analysis_id))
        analysis.created_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()

    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert analysis["status"] == "failed"
    assert analysis["error_stage"] == "timeout"


def test_validation_rules(client, customer_a):
    one_competitor = analysis_request()
    one_competitor["competitors"] = one_competitor["competitors"][:1]
    assert (
        client.post("/v1/analyses", headers=customer_a.headers, json=one_competitor).status_code
        == 422
    )

    no_site_or_description = analysis_request()
    no_site_or_description["company"] = {"name": "Acme"}
    response = client.post("/v1/analyses", headers=customer_a.headers, json=no_site_or_description)
    assert response.status_code == 422

    bad_priority = analysis_request() | {"priorities": ["world domination"]}
    assert (
        client.post("/v1/analyses", headers=customer_a.headers, json=bad_priority).status_code
        == 422
    )


def test_recipient_must_differ_from_connected_sender(client, customer_a):
    response = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request("Sender-A@gmail.com")
    )
    assert response.status_code == 422
    assert "differ" in response.json()["detail"]


def test_report_not_available_until_completed(client, customer_a):
    analysis_id = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request()
    ).json()["id"]
    response = client.get(f"/v1/analyses/{analysis_id}/report", headers=customer_a.headers)
    assert response.status_code == 409
