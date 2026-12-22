"""API request/response models and the LLM report contract.

`ReportContent` is the single source of truth for the report structure: its JSON schema is
sent to n8n with each run and passed to Claude as a structured-output format, so the
workflow never hard-codes a copy that could drift.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, model_validator

from app.models import AnalysisStatus, ConnectionStatus, DeliveryStatus


class StrictModel(BaseModel):
    # Unknown fields are rejected, so callers cannot smuggle in e.g. `customer_id` or `sender`.
    model_config = ConfigDict(extra="forbid")


# ---------- Analysis request ----------


class Priority(StrEnum):
    PRICING = "pricing"
    FEATURES = "features"
    POSITIONING = "positioning"
    TARGET_CUSTOMERS = "target_customers"
    GO_TO_MARKET = "go_to_market"


class CompanyInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    website: HttpUrl | None = None
    description: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def website_or_description(self) -> "CompanyInput":
        if self.website is None and not self.description:
            raise ValueError("Provide a website or a short description")
        return self


class CompetitorInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    website: HttpUrl


class AnalysisCreate(StrictModel):
    company: CompanyInput
    competitors: list[CompetitorInput] = Field(min_length=2, max_length=2)
    priorities: list[Priority] = Field(default_factory=list)
    recipient_email: EmailStr


# ---------- LLM report contract (kept within the structured-output JSON-schema subset) ----------


class LLMModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


Basis = Literal["sourced", "interpretation", "unavailable"]


class Claim(LLMModel):
    text: str
    basis: Basis = Field(
        description="sourced = stated in the cited evidence; interpretation = your analysis; "
        "unavailable = could not be verified from the evidence"
    )
    source_ids: list[str] = Field(description="Evidence IDs like 'S3'. Required when sourced.")


class CompanyProfile(LLMModel):
    company: str
    role: Literal["customer", "competitor"]
    summary: str
    key_facts: list[Claim]


class ComparisonCell(LLMModel):
    company: str
    finding: Claim


class ComparisonRow(LLMModel):
    dimension: Literal[
        "Products & key features",
        "Target customers & industries",
        "Pricing & packaging",
        "Positioning & value proposition",
        "Differentiators / USPs",
        "Go-to-market & marketing",
    ]
    cells: list[ComparisonCell] = Field(description="One cell per company, customer first")
    so_what: str = Field(description="What this comparison means for the customer")


class StrengthsWeaknesses(LLMModel):
    company: str
    strengths: list[Claim]
    weaknesses: list[Claim]


class Recommendation(LLMModel):
    priority: Literal["high", "medium", "low"]
    title: str
    rationale: str
    actions: list[str]
    source_ids: list[str] = Field(
        description="Evidence IDs like 'S3' for the findings this recommendation builds on"
    )


class ReportContent(LLMModel):
    executive_summary: str
    profiles: list[CompanyProfile]
    comparison: list[ComparisonRow]
    similarities: list[Claim]
    key_differentiators: list[Claim]
    strengths_weaknesses: list[StrengthsWeaknesses]
    market_gaps: list[Claim]
    opportunities: list[Claim]
    threats: list[Claim]
    recommendations: list[Recommendation] = Field(description="Ordered, most important first")
    limitations: list[str] = Field(description="Gaps in the evidence the reader should know")


# ---------- n8n callback ----------


class Source(BaseModel):
    id: str
    url: str
    title: str = ""
    company: str = ""
    kind: Literal["website", "news"] = "website"


class WorkflowError(BaseModel):
    stage: str = "workflow"
    message: str


class WorkflowCallback(BaseModel):
    analysis_id: uuid.UUID
    status: Literal["completed", "failed"]
    execution_id: str | None = None
    model: str | None = None
    report: dict[str, Any] | None = None
    sources: list[Source] = Field(default_factory=list)
    research_notes: list[str] = Field(default_factory=list)
    error: WorkflowError | None = None


# ---------- Responses ----------


class EmailConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    email_address: str
    status: ConnectionStatus
    created_at: datetime


class AuthorizationUrlOut(BaseModel):
    authorization_url: str


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: DeliveryStatus
    sender_email: str
    recipient_email: str
    provider_message_id: str | None
    error_message: str | None
    created_at: datetime


class AnalysisCreated(BaseModel):
    id: uuid.UUID
    status: AnalysisStatus


class AnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: AnalysisStatus
    request: dict[str, Any]
    recipient_email: str
    error_stage: str | None
    error_message: str | None
    n8n_execution_id: str | None
    created_at: datetime
    completed_at: datetime | None
    report: dict[str, Any] | None
    deliveries: list[DeliveryOut]
