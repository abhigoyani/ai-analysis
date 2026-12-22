"""Customer A must never read B's data or cause B's sender account to be used."""

from tests.conftest import analysis_request, complete_analysis


def test_requests_without_valid_api_key_are_rejected(client):
    assert client.get("/v1/analyses").status_code == 401
    bad = {"Authorization": "Bearer pk_not-a-real-key"}
    assert client.get("/v1/analyses", headers=bad).status_code == 401


def test_customer_cannot_read_another_customers_analysis(client, customer_a, customer_b):
    b_id = client.post("/v1/analyses", headers=customer_b.headers, json=analysis_request()).json()[
        "id"
    ]
    complete_analysis(client, b_id)

    assert client.get(f"/v1/analyses/{b_id}", headers=customer_a.headers).status_code == 404
    assert client.get(f"/v1/analyses/{b_id}/report", headers=customer_a.headers).status_code == 404
    assert client.get("/v1/analyses", headers=customer_a.headers).json() == []
    assert client.get(f"/v1/analyses/{b_id}", headers=customer_b.headers).status_code == 200


def test_customer_cannot_deliver_another_customers_report(client, customer_a, customer_b, gmail):
    b_id = client.post("/v1/analyses", headers=customer_b.headers, json=analysis_request()).json()[
        "id"
    ]
    complete_analysis(client, b_id)

    response = client.post(f"/v1/analyses/{b_id}/deliveries", headers=customer_a.headers)
    assert response.status_code == 404
    assert gmail.sent == []


def test_body_cannot_choose_customer_or_sender(client, customer_a, customer_b):
    for smuggled in (
        {"customer_id": str(customer_b.id)},
        {"sender_email": "sender-b@gmail.com"},
    ):
        body = analysis_request() | smuggled
        response = client.post("/v1/analyses", headers=customer_a.headers, json=body)
        assert response.status_code == 422


def test_each_report_is_sent_from_its_own_customers_account(client, customer_a, customer_b, gmail):
    a_id = client.post(
        "/v1/analyses", headers=customer_a.headers, json=analysis_request("manager-a@example.com")
    ).json()["id"]
    b_id = client.post(
        "/v1/analyses", headers=customer_b.headers, json=analysis_request("manager-b@example.com")
    ).json()["id"]
    complete_analysis(client, a_id)
    complete_analysis(client, b_id)

    assert (
        client.post(f"/v1/analyses/{a_id}/deliveries", headers=customer_a.headers).status_code
        == 201
    )
    assert (
        client.post(f"/v1/analyses/{b_id}/deliveries", headers=customer_b.headers).status_code
        == 201
    )

    assert gmail.sent == [
        {
            "refresh_token": "refresh-token-A",
            "from": "sender-a@gmail.com",
            "to": "manager-a@example.com",
        },
        {
            "refresh_token": "refresh-token-B",
            "from": "sender-b@gmail.com",
            "to": "manager-b@example.com",
        },
    ]


def test_connection_listing_never_exposes_tokens(client, customer_a):
    body = client.get("/v1/email-connections", headers=customer_a.headers).json()
    assert body[0]["email_address"] == "sender-a@gmail.com"
    assert "token" not in str(body).lower()
