"""Small, explicit crypto helpers: API-key hashing, token encryption, OAuth state signing."""

import hashlib
import secrets
import uuid

from cryptography.fernet import Fernet
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import get_settings

OAUTH_STATE_MAX_AGE_SECONDS = 600


def generate_api_key() -> str:
    return "pk_" + secrets.token_urlsafe(32)


def hash_api_key(api_key: str) -> str:
    # Keys are 256-bit random values, so a fast hash is sufficient (no brute-force risk).
    return hashlib.sha256(api_key.encode()).hexdigest()


def _fernet() -> Fernet:
    return Fernet(get_settings().token_encryption_key.get_secret_value())


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def _state_serializer() -> URLSafeTimedSerializer:
    key = get_settings().state_signing_key.get_secret_value()
    return URLSafeTimedSerializer(key, salt="gmail-oauth-state")


def sign_oauth_state(customer_id: uuid.UUID) -> str:
    return _state_serializer().dumps({"cid": str(customer_id), "n": secrets.token_hex(8)})


def verify_oauth_state(state: str) -> uuid.UUID | None:
    try:
        data = _state_serializer().loads(state, max_age=OAUTH_STATE_MAX_AGE_SECONDS)
        return uuid.UUID(data["cid"])
    except (BadSignature, KeyError, ValueError, TypeError):
        return None
