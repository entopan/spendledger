from fastapi import APIRouter, Depends, Query

from app.database import get_db
from app.models import SummaryResponse
from app.security import CurrentUser, get_current_user
from app.services.analytics import build_summary

router = APIRouter(prefix="/api/summary", tags=["summary"])


@router.get("", response_model=SummaryResponse)
def get_spending_summary(
    period: str = Query(default="this_month", pattern="^(this_month|last_month|last_3_months|ytd|all)$"),
    account_type: str | None = Query(default=None, pattern="^(credit|depository)$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        return build_summary(conn, user_id=current_user.id, period=period, account_type=account_type)
