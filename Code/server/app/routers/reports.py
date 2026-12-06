from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app import clock
from app.database import get_db
from app.schemas.reports import SummaryOut
from app.security.rbac import require_reader
from app.services import report_service

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/summary", response_model=SummaryOut)
def get_summary(
    request: Request,
    range: Literal["day", "week"] = "day",
    child_id: int = Depends(require_reader),
    db: Session = Depends(get_db),
):
    return report_service.summary(db, child_id, range, request.app.state.settings.report_tz, clock.utcnow())
