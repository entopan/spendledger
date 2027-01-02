from dataclasses import dataclass
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.security import CurrentUser, get_current_user
from app.database import get_db
from app.models import (
    CardPerkTemplateOut,
    CreateCardPerkProfileRequest,
    CreateCardPerkRequest,
    PerksDashboardResponse,
    SetPerkUsageRequest,
    UpdateCardPerkProfileRequest,
    UpdateCardPerkRequest,
)
from app.services.perks import (
    build_perks_dashboard,
    create_card_perk,
    create_card_profile,
    delete_card_perk,
    delete_card_profile,
    list_card_templates,
    set_perk_usage,
    update_card_perk,
    update_card_profile,
)

router = APIRouter(prefix="/api/perks", tags=["perks"])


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


@dataclass(frozen=True)
class PerksDateParams:
    as_of: date | None
    year: int | None
    start_date: date | None
    end_date: date | None


def get_perks_date_params(
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    year: int | None = Query(default=None, ge=2000, le=2100),
    start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
) -> PerksDateParams:
    parsed_as_of = _parse_iso_date(as_of, "as_of")
    parsed_start = _parse_iso_date(start_date, "start_date")
    parsed_end = _parse_iso_date(end_date, "end_date")
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise HTTPException(
            status_code=400,
            detail="start_date must be on or before end_date.",
        )
    return PerksDateParams(
        as_of=parsed_as_of,
        year=year,
        start_date=parsed_start,
        end_date=parsed_end,
    )


def _build_dashboard_for_params(conn, user_id: str, params: PerksDateParams) -> PerksDashboardResponse:
    try:
        return build_perks_dashboard(
            conn,
            user_id,
            as_of=params.as_of,
            year=params.year,
            start_date=params.start_date,
            end_date=params.end_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/templates", response_model=list[CardPerkTemplateOut])
def get_perk_templates(current_user: CurrentUser = Depends(get_current_user)):
    _ = current_user
    return list_card_templates()


@router.get("", response_model=PerksDashboardResponse)
def get_perks_dashboard(
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.post("/cards", response_model=PerksDashboardResponse, status_code=201)
def create_perk_card_endpoint(
    payload: CreateCardPerkProfileRequest,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            create_card_profile(conn, current_user.id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.patch("/cards/{profile_id}", response_model=PerksDashboardResponse)
def update_perk_card_endpoint(
    profile_id: str,
    payload: UpdateCardPerkProfileRequest,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            update_card_profile(conn, current_user.id, profile_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.delete("/cards/{profile_id}", response_model=PerksDashboardResponse)
def delete_perk_card_endpoint(
    profile_id: str,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            delete_card_profile(conn, current_user.id, profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.post("/cards/{profile_id}/perks", response_model=PerksDashboardResponse, status_code=201)
def create_card_perk_endpoint(
    profile_id: str,
    payload: CreateCardPerkRequest,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            create_card_perk(conn, current_user.id, profile_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.patch("/items/{perk_id}", response_model=PerksDashboardResponse)
def update_card_perk_endpoint(
    perk_id: str,
    payload: UpdateCardPerkRequest,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            update_card_perk(conn, current_user.id, perk_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.delete("/items/{perk_id}", response_model=PerksDashboardResponse)
def delete_card_perk_endpoint(
    perk_id: str,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            delete_card_perk(conn, current_user.id, perk_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)


@router.put("/items/{perk_id}/usage", response_model=PerksDashboardResponse)
def set_perk_usage_endpoint(
    perk_id: str,
    payload: SetPerkUsageRequest,
    date_params: PerksDateParams = Depends(get_perks_date_params),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            set_perk_usage(conn, current_user.id, perk_id, payload, as_of=date_params.as_of)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_dashboard_for_params(conn, current_user.id, date_params)
