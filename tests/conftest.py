import os
import tempfile
from dataclasses import dataclass, field

from cryptography.fernet import Fernet

# Configure the app before it is imported: throwaway SQLite DB and test-only secrets.
_db_file = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.update(
    DATABASE_URL=f"sqlite:///{_db_file}",
    N8N_WEBHOOK_SECRET="test-webhook-secret",
    N8N_CALLBACK_SECRET="test-callback-secret",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    STATE_SIGNING_KEY="test-state-key",
    GOOGLE_CLIENT_ID="test-client-id",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.crypto import encrypt_secret, generate_api_key, hash_api_key  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, EmailConnection  # noqa: E402
from app.services.gmail import ConnectedAccount, GmailError, get_gmail_client  # noqa: E402
from app.services.workflow import WorkflowTriggerError, get_workflow_client  # noqa: E402

CALLBACK_HEADERS = {"X-Callback-Secret": "test-callback-secret"}


class FakeWorkflow:
    def __init__(self) -> None:
        self.payloads: list[dict] = []
        self.fail = False

    def trigger(self, payload: dict) -> str | None:
        if self.fail:
            raise WorkflowTriggerError("n8n webhook unreachable: ConnectError")
        self.payloads.append(payload)
        return f"exec-{len(self.payloads)}"


@dataclass
class FakeGmail:
    sent: list[dict] = field(default_factory=list)
    error: GmailError | None = None
    account: ConnectedAccount | None = None

    def authorization_url(self, state: str) -> str:
        return f"https://accounts.google.test/auth?state={state}"

    def exchange_code(self, code: str) -> ConnectedAccount:
        assert self.account is not None
        return self.account

    def send(self, refresh_token, sender, recipient, subject, html, text) -> str:
        if self.error:
            raise self.error
        self.sent.append({"refresh_token": refresh_token, "from": sender, "to": recipient})
        return f"gmail-msg-{len(self.sent)}"


@dataclass
class TestCustomer:
    id: object
    headers: dict


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def workflow() -> FakeWorkflow:
    return FakeWorkflow()


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
def client(workflow, gmail):
    app.dependency_overrides[get_workflow_client] = lambda: workflow
    app.dependency_overrides[get_gmail_client] = lambda: gmail
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _make_customer(name: str, sender: str) -> TestCustomer:
    api_key = generate_api_key()
    with SessionLocal() as db:
        customer = Customer(name=name, api_key_hash=hash_api_key(api_key))
        db.add(customer)
        db.flush()
        db.add(
            EmailConnection(
                customer_id=customer.id,
                email_address=sender,
                encrypted_refresh_token=encrypt_secret(f"refresh-token-{name}"),
            )
        )
        db.commit()
        return TestCustomer(customer.id, {"Authorization": f"Bearer {api_key}"})


@pytest.fixture
def customer_a() -> TestCustomer:
    return _make_customer("A", "sender-a@gmail.com")


@pytest.fixture
def customer_b() -> TestCustomer:
    return _make_customer("B", "sender-b@gmail.com")


def analysis_request(recipient: str = "manager@example.com", company: str = "Acme") -> dict:
    return {
        "company": {"name": company, "website": "https://acme.example"},
        "competitors": [
            {"name": "Rival One", "website": "https://rival1.example"},
            {"name": "Rival Two", "website": "https://rival2.example"},
        ],
        "priorities": ["pricing"],
        "recipient_email": recipient,
    }


def sample_report() -> dict:
    claim = {"text": "Has a free tier", "basis": "sourced", "source_ids": ["S1"]}
    return {
        "executive_summary": "Acme leads on price.",
        "profiles": [
            {"company": "Acme", "role": "customer", "summary": "Tools.", "key_facts": [claim]}
        ],
        "comparison": [
            {
                "dimension": "Pricing & packaging",
                "cells": [{"company": "Acme", "finding": claim}],
                "so_what": "Price is a lever.",
            }
        ],
        "similarities": [],
        "key_differentiators": [
            {"text": "Invented fact", "basis": "sourced", "source_ids": ["S99"]}
        ],
        "strengths_weaknesses": [],
        "market_gaps": [],
        "opportunities": [{"text": "Target SMBs", "basis": "interpretation", "source_ids": []}],
        "threats": [],
        "recommendations": [
            {
                "priority": "high",
                "title": "Lead with price",
                "rationale": "x",
                "actions": ["y"],
                "source_ids": ["S1", "S42"],
            }
        ],
        "limitations": [],
    }


def complete_analysis(client, analysis_id, report: dict | None = None) -> None:
    response = client.post(
        "/internal/n8n/callback",
        headers=CALLBACK_HEADERS,
        json={
            "analysis_id": str(analysis_id),
            "status": "completed",
            "execution_id": "exec-1",
            "model": "claude-sonnet-5-5",
            "report": report or sample_report(),
            "sources": [{"id": "S1", "url": "https://acme.example/pricing", "company": "Acme"}],
        },
    )
    assert response.status_code == 200, response.text
