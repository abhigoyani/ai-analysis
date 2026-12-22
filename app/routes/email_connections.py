import logging
from html import escape
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.auth import CurrentCustomer, DbSession
from app.crypto import encrypt_secret, sign_oauth_state, verify_oauth_state
from app.models import ConnectionStatus, Customer, EmailConnection
from app.schemas import AuthorizationUrlOut, EmailConnectionOut
from app.services.gmail import GmailClient, GmailError, get_gmail_client

log = logging.getLogger(__name__)
router = APIRouter(tags=["email connections"])


@router.post("/v1/email-connections/gmail", response_model=AuthorizationUrlOut)
def start_gmail_connection(
    customer: CurrentCustomer, gmail: Annotated[GmailClient, Depends(get_gmail_client)]
) -> AuthorizationUrlOut:
    """Step 1: get a Google consent URL. The signed `state` binds the result to this customer."""
    return AuthorizationUrlOut(
        authorization_url=gmail.authorization_url(sign_oauth_state(customer.id))
    )


@router.get("/v1/email-connections", response_model=list[EmailConnectionOut])
def list_connections(customer: CurrentCustomer, db: DbSession) -> list[EmailConnection]:
    return list(
        db.scalars(select(EmailConnection).where(EmailConnection.customer_id == customer.id))
    )


def _page(message: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(f"<p>{escape(message)}</p>", status_code=status_code)


@router.get("/oauth/google/callback", include_in_schema=False)
def gmail_oauth_callback(
    db: DbSession,
    gmail: Annotated[GmailClient, Depends(get_gmail_client)],
    state: str = Query(""),
    code: str | None = Query(None),
    error: str | None = Query(None),
) -> HTMLResponse:
    """Step 2: Google redirects the browser here. The customer comes from the signed state only."""
    customer_id = verify_oauth_state(state)
    if customer_id is None or db.get(Customer, customer_id) is None:
        return _page("Invalid or expired connection link. Start again.", 400)
    if error or not code:
        return _page(f"Google did not authorise the connection: {error or 'no code'}", 400)

    try:
        account = gmail.exchange_code(code)
    except GmailError as exc:
        return _page(f"Could not connect Gmail: {exc}", 400)

    connection = db.scalar(
        select(EmailConnection).where(EmailConnection.customer_id == customer_id)
    ) or EmailConnection(customer_id=customer_id)
    connection.provider = "gmail"
    connection.email_address = account.email_address
    connection.encrypted_refresh_token = encrypt_secret(account.refresh_token)
    connection.status = ConnectionStatus.ACTIVE
    db.add(connection)
    db.commit()
    log.info("customer %s: connected gmail sender", customer_id)
    return _page(f"Connected {account.email_address}. You can close this window.")
