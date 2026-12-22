from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import hash_api_key
from app.db import get_db
from app.models import Customer

_bearer = HTTPBearer(auto_error=False)


def get_current_customer(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> Customer:
    """Identify the caller from their API key. This is the ONLY source of customer identity."""
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer API key")
    customer = db.scalar(
        select(Customer).where(Customer.api_key_hash == hash_api_key(credentials.credentials))
    )
    if customer is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
    return customer


CurrentCustomer = Annotated[Customer, Depends(get_current_customer)]
DbSession = Annotated[Session, Depends(get_db)]
