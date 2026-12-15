"""Recurring bills & subscriptions API routes."""

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.models import RecurringOverrideRequest, RecurringSummaryResponse
from app.security import CurrentUser, get_current_user
from app.services.categorization import normalize_merchant_key
from app.services.recurring import build_recurring_summary, set_recurring_override

router = APIRouter(prefix="/api/recurring", tags=["recurring"])


@router.get("", response_model=RecurringSummaryResponse)
def get_recurring_summary(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        return build_recurring_summary(conn, user_id=current_user.id)


@router.post("/override", response_model=RecurringSummaryResponse)
def update_recurring_override(
    payload: RecurringOverrideRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    mkey = normalize_merchant_key(payload.merchant_key)
    if not mkey:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Merchant key is required.",
        )

    with get_db() as conn:
        set_recurring_override(conn, user_id=current_user.id, merchant_key=mkey, status=payload.status)
        return build_recurring_summary(conn, user_id=current_user.id)
