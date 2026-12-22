from sqlalchemy import select

from app.crypto import decrypt_secret, sign_oauth_state
from app.db import SessionLocal
from app.models import EmailConnection
from app.services.gmail import ConnectedAccount


def test_connect_flow_binds_account_to_customer_from_state(client, customer_a, gmail):
    url = client.post("/v1/email-connections/gmail", headers=customer_a.headers).json()[
        "authorization_url"
    ]
    state = url.split("state=")[1]

    gmail.account = ConnectedAccount("new-sender@gmail.com", "fresh-refresh-token")
    response = client.get("/oauth/google/callback", params={"state": state, "code": "abc"})
    assert response.status_code == 200

    with SessionLocal() as db:
        connection = db.scalar(
            select(EmailConnection).where(EmailConnection.customer_id == customer_a.id)
        )
        assert connection.email_address == "new-sender@gmail.com"
        assert connection.encrypted_refresh_token != "fresh-refresh-token"  # encrypted at rest
        assert decrypt_secret(connection.encrypted_refresh_token) == "fresh-refresh-token"


def test_forged_or_tampered_state_is_rejected(client, customer_a, gmail):
    gmail.account = ConnectedAccount("attacker@gmail.com", "t")
    tampered = sign_oauth_state(customer_a.id)[:-2] + "xx"
    for state in ("", "garbage", tampered):
        response = client.get("/oauth/google/callback", params={"state": state, "code": "abc"})
        assert response.status_code == 400
