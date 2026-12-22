"""Endpoints called by n8n, not by customers."""

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import ValidationError

from app.auth import DbSession
from app.config import get_settings
from app.models import Analysis, AnalysisStatus, utcnow
from app.schemas import WorkflowCallback
from app.services.report import build_stored_report

log = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", include_in_schema=False)


def _check_secret(provided: str | None) -> None:
    expected = get_settings().n8n_callback_secret.get_secret_value()
    if not provided or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid callback secret")


@router.post("/n8n/callback")
def workflow_callback(
    body: WorkflowCallback,
    db: DbSession,
    x_callback_secret: Annotated[str | None, Header()] = None,
) -> dict:
    _check_secret(x_callback_secret)
    analysis = db.get(Analysis, body.analysis_id)
    if analysis is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown analysis")
    if analysis.status in (AnalysisStatus.COMPLETED, AnalysisStatus.FAILED):
        # Idempotent: late or duplicate callbacks never overwrite a final state.
        return {"accepted": False, "reason": f"analysis already {analysis.status}"}

    analysis.n8n_execution_id = body.execution_id or analysis.n8n_execution_id
    if body.status == "failed" or body.report is None:
        error = body.error
        analysis.fail(
            error.stage if error else "workflow",
            error.message if error else "Workflow reported completion without a report",
        )
    else:
        try:
            analysis.report = build_stored_report(
                body.report, body.sources, body.model, body.research_notes
            )
            analysis.status = AnalysisStatus.COMPLETED
            analysis.completed_at = utcnow()
        except ValidationError as exc:
            analysis.fail("report_validation", f"LLM output did not match the report schema: {exc}")
    db.commit()
    log.info("analysis %s: %s via callback", analysis.id, analysis.status)
    return {"accepted": True, "status": analysis.status}
