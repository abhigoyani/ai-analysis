import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.auth import CurrentCustomer, DbSession
from app.config import get_settings
from app.crypto import decrypt_secret
from app.models import (
    Analysis,
    AnalysisStatus,
    ConnectionStatus,
    Customer,
    DeliveryStatus,
    EmailConnection,
    EmailDelivery,
)
from app.schemas import AnalysisCreate, AnalysisCreated, AnalysisOut, DeliveryOut
from app.services.gmail import GmailAuthorizationError, GmailClient, GmailError, get_gmail_client
from app.services.report import render_html, render_markdown, report_title
from app.services.workflow import WorkflowClient, get_workflow_client, start_analysis

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/analyses", tags=["analyses"])


def _get_own_analysis(db: DbSession, customer: Customer, analysis_id: uuid.UUID) -> Analysis:
    """Load an analysis owned by the caller. Others' analyses are indistinguishable from missing."""
    analysis = db.scalar(
        select(Analysis).where(Analysis.id == analysis_id, Analysis.customer_id == customer.id)
    )
    if analysis is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Analysis not found")
    _expire_if_stale(db, analysis)
    return analysis


def _expire_if_stale(db: DbSession, analysis: Analysis) -> None:
    """Safety net for a workflow that never calls back (crash, lost callback)."""
    if analysis.status not in (AnalysisStatus.QUEUED, AnalysisStatus.RUNNING):
        return
    created_at = analysis.created_at.replace(tzinfo=analysis.created_at.tzinfo or UTC)
    timeout = timedelta(minutes=get_settings().analysis_timeout_minutes)
    if datetime.now(UTC) - created_at > timeout:
        analysis.fail("timeout", f"No result from the workflow within {timeout}")
        db.commit()


def _already_delivered(current: DeliveryStatus) -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT,
        f"This report is already {current}; it is emailed at most once (failed attempts can be "
        "retried)",
    )


def _sender_for(db: DbSession, customer: Customer) -> EmailConnection | None:
    return db.scalar(select(EmailConnection).where(EmailConnection.customer_id == customer.id))


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=AnalysisCreated)
def create_analysis(
    body: AnalysisCreate,
    customer: CurrentCustomer,
    db: DbSession,
    background: BackgroundTasks,
    workflow: Annotated[WorkflowClient, Depends(get_workflow_client)],
) -> AnalysisCreated:
    connection = _sender_for(db, customer)
    if connection and connection.email_address == body.recipient_email.lower():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "recipient_email must differ from your connected sender account",
        )

    analysis = Analysis(
        customer_id=customer.id,
        request=body.model_dump(mode="json", exclude={"recipient_email"}),
        recipient_email=body.recipient_email.lower(),
    )
    db.add(analysis)
    db.commit()
    log.info("analysis %s: queued for customer %s", analysis.id, customer.id)

    background.add_task(start_analysis, analysis.id, workflow)
    return AnalysisCreated(id=analysis.id, status=analysis.status)


@router.get("", response_model=list[AnalysisOut])
def list_analyses(customer: CurrentCustomer, db: DbSession) -> list[Analysis]:
    analyses = db.scalars(
        select(Analysis)
        .where(Analysis.customer_id == customer.id)
        .order_by(Analysis.created_at.desc())
    ).all()
    for analysis in analyses:
        _expire_if_stale(db, analysis)
    return list(analyses)


@router.get("/{analysis_id}", response_model=AnalysisOut)
def get_analysis(analysis_id: uuid.UUID, customer: CurrentCustomer, db: DbSession) -> Analysis:
    return _get_own_analysis(db, customer, analysis_id)


@router.get("/{analysis_id}/report")
def get_report(
    analysis_id: uuid.UUID,
    customer: CurrentCustomer,
    db: DbSession,
    format: Literal["json", "markdown", "html"] = Query("json"),
):
    analysis = _get_own_analysis(db, customer, analysis_id)
    if analysis.status != AnalysisStatus.COMPLETED or analysis.report is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Report not available: {analysis.status}")
    title = report_title(analysis.request)
    if format == "html":
        return HTMLResponse(render_html(analysis.report, title))
    if format == "markdown":
        return PlainTextResponse(
            render_markdown(analysis.report, title), media_type="text/markdown"
        )
    return analysis.report


@router.post(
    "/{analysis_id}/deliveries",
    status_code=status.HTTP_201_CREATED,
    response_model=DeliveryOut,
    responses={502: {"model": DeliveryOut, "description": "Delivery attempted and failed"}},
)
def deliver_report(
    analysis_id: uuid.UUID,
    customer: CurrentCustomer,
    db: DbSession,
    gmail: Annotated[GmailClient, Depends(get_gmail_client)],
):
    """Email the report FROM the caller's own connected account TO the analysis recipient."""
    analysis = _get_own_analysis(db, customer, analysis_id)
    if analysis.status != AnalysisStatus.COMPLETED or analysis.report is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Report not available: {analysis.status}")

    connection = _sender_for(db, customer)  # chosen by authenticated identity only
    if connection is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect a Gmail account first")
    if connection.status != ConnectionStatus.ACTIVE:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Your Gmail connection was revoked; reconnect it first"
        )
    if connection.email_address == analysis.recipient_email:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Recipient must differ from your connected sender account",
        )

    already = db.scalar(
        select(EmailDelivery).where(
            EmailDelivery.analysis_id == analysis.id,
            EmailDelivery.status.in_([DeliveryStatus.SENDING, DeliveryStatus.SENT]),
        )
    )
    if already is not None:
        raise _already_delivered(already.status)

    delivery = EmailDelivery(
        analysis_id=analysis.id,
        customer_id=customer.id,
        sender_email=connection.email_address,
        recipient_email=analysis.recipient_email,
    )
    db.add(delivery)
    try:
        db.commit()
    except IntegrityError:  # a concurrent request got there first (unique partial index)
        db.rollback()
        raise _already_delivered(DeliveryStatus.SENDING) from None

    title = report_title(analysis.request)
    try:
        delivery.provider_message_id = gmail.send(
            refresh_token=decrypt_secret(connection.encrypted_refresh_token),
            sender=connection.email_address,
            recipient=analysis.recipient_email,
            subject=title,
            html=render_html(analysis.report, title),
            text=render_markdown(analysis.report, title),
        )
        delivery.status = DeliveryStatus.SENT
    except GmailError as exc:
        delivery.status = DeliveryStatus.FAILED
        delivery.error_message = str(exc)
        if isinstance(exc, GmailAuthorizationError):
            connection.status = ConnectionStatus.REVOKED
    db.commit()
    log.info("analysis %s: delivery %s %s", analysis.id, delivery.id, delivery.status)

    if delivery.status == DeliveryStatus.FAILED:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content=DeliveryOut.model_validate(delivery).model_dump(mode="json"),
        )
    return delivery
