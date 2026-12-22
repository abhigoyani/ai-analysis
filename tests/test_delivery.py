from app.services.gmail import GmailAuthorizationError, GmailError
from tests.conftest import analysis_request, complete_analysis


def _completed(client, customer, recipient="manager@example.com"):
    analysis_id = client.post(
        "/v1/analyses", headers=customer.headers, json=analysis_request(recipient)
    ).json()["id"]
    complete_analysis(client, analysis_id)
    return analysis_id


def test_successful_delivery_records_message_id(client, customer_a, gmail):
    analysis_id = _completed(client, customer_a)
    response = client.post(f"/v1/analyses/{analysis_id}/deliveries", headers=customer_a.headers)
    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["provider_message_id"]) == ("sent", "gmail-msg-1")
    assert (body["sender_email"], body["recipient_email"]) == (
        "sender-a@gmail.com",
        "manager@example.com",
    )


def test_failed_send_is_not_reported_as_sent_and_analysis_stays_completed(
    client, customer_a, gmail
):
    gmail.error = GmailError("Gmail send failed (HTTP 400): Invalid To header")
    analysis_id = _completed(client, customer_a)

    response = client.post(f"/v1/analyses/{analysis_id}/deliveries", headers=customer_a.headers)
    assert response.status_code == 502
    assert response.json()["status"] == "failed"
    assert response.json()["provider_message_id"] is None

    analysis = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()
    assert analysis["status"] == "completed"
    assert analysis["deliveries"][0]["status"] == "failed"


def test_revoked_authorisation_marks_connection_revoked(client, customer_a, gmail):
    gmail.error = GmailAuthorizationError("invalid_grant")
    analysis_id = _completed(client, customer_a)

    assert (
        client.post(
            f"/v1/analyses/{analysis_id}/deliveries", headers=customer_a.headers
        ).status_code
        == 502
    )
    connection = client.get("/v1/email-connections", headers=customer_a.headers).json()[0]
    assert connection["status"] == "revoked"

    retry = client.post(f"/v1/analyses/{analysis_id}/deliveries", headers=customer_a.headers)
    assert retry.status_code == 409
    assert "reconnect" in retry.json()["detail"]


def test_cannot_deliver_before_completion(client, customer_a, gmail):
    analysis_id = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request()
    ).json()["id"]
    response = client.post(f"/v1/analyses/{analysis_id}/deliveries", headers=customer_a.headers)
    assert response.status_code == 409
    assert gmail.sent == []


def test_report_is_emailed_at_most_once(client, customer_a, gmail):
    analysis_id = _completed(client, customer_a)
    url = f"/v1/analyses/{analysis_id}/deliveries"
    assert client.post(url, headers=customer_a.headers).status_code == 201

    repeat = client.post(url, headers=customer_a.headers)
    assert repeat.status_code == 409
    assert "already sent" in repeat.json()["detail"]
    assert len(gmail.sent) == 1


def test_failed_delivery_can_be_retried(client, customer_a, gmail):
    gmail.error = GmailError("Gmail send failed (HTTP 503)")
    analysis_id = _completed(client, customer_a)
    url = f"/v1/analyses/{analysis_id}/deliveries"
    assert client.post(url, headers=customer_a.headers).status_code == 502

    gmail.error = None
    assert client.post(url, headers=customer_a.headers).status_code == 201
    deliveries = client.get(f"/v1/analyses/{analysis_id}", headers=customer_a.headers).json()[
        "deliveries"
    ]
    assert sorted(d["status"] for d in deliveries) == ["failed", "sent"]
