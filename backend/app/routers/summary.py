from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.database import get_db
from app.models import SummaryResponse
from app.security import CurrentUser, get_current_user
from app.services.analytics import build_summary

router = APIRouter(prefix="/api/summary", tags=["summary"])


def _parse_iso_date(raw: str | None, field_name: str) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_name} date (expected YYYY-MM-DD).",
        ) from exc


@router.get("", response_model=SummaryResponse)
def get_spending_summary(
    period: str = Query(
        default="this_month",
        pattern="^(this_month|last_month|last_3_months|ytd|all|custom)$",
    ),
    start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    account_type: str | None = Query(default=None, pattern="^(credit|depository)$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_start = _parse_iso_date(start_date, "start_date")
    parsed_end = _parse_iso_date(end_date, "end_date")
    with get_db() as conn:
        try:
            return build_summary(
                conn,
                user_id=current_user.id,
                period=period,
                account_type=account_type,
                start_date=parsed_start,
                end_date=parsed_end,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
