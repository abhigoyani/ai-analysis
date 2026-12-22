"""Triggering the reusable n8n workflow."""

import logging
import uuid

import httpx

from app.config import get_settings
from app.db import SessionLocal
from app.models import Analysis, AnalysisStatus
from app.schemas import ReportContent

log = logging.getLogger(__name__)

WEBHOOK_SECRET_HEADER = "X-Webhook-Secret"


class WorkflowTriggerError(Exception):
    pass


class WorkflowClient:
    """Thin client for the n8n webhook. Swapped for a fake in tests."""

    def trigger(self, payload: dict) -> str | None:
        settings = get_settings()
        try:
            response = httpx.post(
                settings.n8n_webhook_url,
                json=payload,
                headers={WEBHOOK_SECRET_HEADER: settings.n8n_webhook_secret.get_secret_value()},
                timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise WorkflowTriggerError(
                f"n8n webhook returned HTTP {exc.response.status_code}"
            ) from exc
        except httpx.HTTPError as exc:
            raise WorkflowTriggerError(
                f"n8n webhook unreachable: {exc.__class__.__name__}"
            ) from exc
        body = response.json() if response.content else {}
        execution_id = body.get("execution_id")
        return str(execution_id) if execution_id else None


def get_workflow_client() -> WorkflowClient:
    return WorkflowClient()


def build_payload(analysis: Analysis) -> dict:
    """Everything the workflow needs, and nothing more: no customer id, recipient or secrets."""
    settings = get_settings()
    return {
        "analysis_id": str(analysis.id),
        "callback_url": f"{settings.callback_base_url}/internal/n8n/callback",
        "model": settings.llm_model,
        "company": analysis.request["company"],
        "competitors": analysis.request["competitors"],
        "priorities": analysis.request["priorities"],
        "report_schema": ReportContent.model_json_schema(),
    }


def start_analysis(analysis_id: uuid.UUID, client: WorkflowClient) -> None:
    """Background task: hand the analysis to n8n and record the outcome of the hand-off."""
    with SessionLocal() as db:
        analysis = db.get(Analysis, analysis_id)
        if analysis is None or analysis.status != AnalysisStatus.QUEUED:
            return
        try:
            execution_id = client.trigger(build_payload(analysis))
        except WorkflowTriggerError as exc:
            log.warning("analysis %s: workflow trigger failed: %s", analysis_id, exc)
            analysis.fail("workflow_trigger", str(exc))
            db.commit()
            return

        db.refresh(analysis)  # the callback may already have landed
        if analysis.status == AnalysisStatus.QUEUED:
            analysis.status = AnalysisStatus.RUNNING
        analysis.n8n_execution_id = execution_id
        db.commit()
        log.info("analysis %s: running as n8n execution %s", analysis_id, execution_id)
