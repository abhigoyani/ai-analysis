"""Gmail OAuth connection and sending, via Google's REST endpoints.

Each customer's refresh token is stored encrypted and only decrypted in memory, right
before a send. Access tokens are never persisted.
"""

import base64
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.parse import urlencode

import httpx

from app.config import get_settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = ["openid", "email", GMAIL_SEND_SCOPE]


class GmailError(Exception):
    """A Gmail operation failed. The message is safe to show to the customer."""


class GmailAuthorizationError(GmailError):
    """The stored grant is no longer valid (revoked, expired); the customer must reconnect."""


@dataclass(frozen=True)
class ConnectedAccount:
    email_address: str
    refresh_token: str


class GmailClient:
    """Real Google client. Swapped for a fake in tests."""

    def __init__(self) -> None:
        self._settings = get_settings()

    def authorization_url(self, state: str) -> str:
        params = {
            "client_id": self._settings.google_client_id,
            "redirect_uri": self._settings.google_redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",  # we need a refresh token to send later
            "prompt": "consent",  # always return a refresh token, even on re-connect
            "state": state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def exchange_code(self, code: str) -> ConnectedAccount:
        tokens = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._settings.google_redirect_uri,
            }
        )
        if GMAIL_SEND_SCOPE not in tokens.get("scope", "").split():
            raise GmailError("Permission to send email was not granted on the consent screen")
        if not tokens.get("refresh_token"):
            raise GmailError("Google did not return a refresh token; please reconnect")

        response = httpx.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
            timeout=15,
        )
        if response.status_code != 200 or not response.json().get("email"):
            raise GmailError("Could not read the connected account's email address")
        return ConnectedAccount(response.json()["email"].lower(), tokens["refresh_token"])

    def send(
        self, refresh_token: str, sender: str, recipient: str, subject: str, html: str, text: str
    ) -> str:
        """Send as the connected account. Returns Gmail's message id only on confirmed success."""
        access_token = self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )["access_token"]

        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(text)
        message.add_alternative(html, subtype="html")
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

        try:
            response = httpx.post(
                SEND_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                json={"raw": raw},
                timeout=30,
            )
        except httpx.HTTPError as exc:
            raise GmailError(f"Gmail API unreachable: {exc.__class__.__name__}") from exc
        if response.status_code in (401, 403):
            raise GmailAuthorizationError(
                f"Gmail rejected the send (HTTP {response.status_code}): {_google_error(response)}"
            )
        if response.status_code != 200 or not response.json().get("id"):
            raise GmailError(
                f"Gmail send failed (HTTP {response.status_code}): {_google_error(response)}"
            )
        return response.json()["id"]

    def _token_request(self, data: dict) -> dict:
        data = {
            **data,
            "client_id": self._settings.google_client_id,
            "client_secret": self._settings.google_client_secret.get_secret_value(),
        }
        try:
            response = httpx.post(TOKEN_URL, data=data, timeout=15)
        except httpx.HTTPError as exc:
            raise GmailError(
                f"Google token endpoint unreachable: {exc.__class__.__name__}"
            ) from exc
        if response.status_code == 200:
            return response.json()
        error = _google_error(response)
        if "invalid_grant" in error:
            raise GmailAuthorizationError(
                "Google authorization is no longer valid (invalid_grant); reconnect the account"
            )
        raise GmailError(f"Google token request failed (HTTP {response.status_code}): {error}")


def _google_error(response: httpx.Response) -> str:
    """Extract Google's error code/description. These never contain token material."""
    try:
        body = response.json()
    except ValueError:
        return "unparseable error response"
    error = body.get("error")
    if isinstance(error, dict):  # Gmail API style
        return str(error.get("message") or error.get("status") or "unknown error")[:300]
    description = body.get("error_description")
    return f"{error}: {description}" if description else str(error or "unknown error")


def get_gmail_client() -> GmailClient:
    return GmailClient()
