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


def _parse_as_of(as_of: str | None) -> date | None:
    if not as_of:
        return None
    try:
        return date.fromisoformat(as_of)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid as_of date (expected YYYY-MM-DD).") from exc


@router.get("/templates", response_model=list[CardPerkTemplateOut])
def get_perk_templates(current_user: CurrentUser = Depends(get_current_user)):
    _ = current_user
    return list_card_templates()


@router.get("", response_model=PerksDashboardResponse)
def get_perks_dashboard(
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.post("/cards", response_model=PerksDashboardResponse, status_code=201)
def create_perk_card_endpoint(
    payload: CreateCardPerkProfileRequest,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            create_card_profile(conn, current_user.id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.patch("/cards/{profile_id}", response_model=PerksDashboardResponse)
def update_perk_card_endpoint(
    profile_id: str,
    payload: UpdateCardPerkProfileRequest,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            update_card_profile(conn, current_user.id, profile_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.delete("/cards/{profile_id}", response_model=PerksDashboardResponse)
def delete_perk_card_endpoint(
    profile_id: str,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            delete_card_profile(conn, current_user.id, profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.post("/cards/{profile_id}/perks", response_model=PerksDashboardResponse, status_code=201)
def create_card_perk_endpoint(
    profile_id: str,
    payload: CreateCardPerkRequest,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            create_card_perk(conn, current_user.id, profile_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.patch("/items/{perk_id}", response_model=PerksDashboardResponse)
def update_card_perk_endpoint(
    perk_id: str,
    payload: UpdateCardPerkRequest,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            update_card_perk(conn, current_user.id, perk_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.delete("/items/{perk_id}", response_model=PerksDashboardResponse)
def delete_card_perk_endpoint(
    perk_id: str,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            delete_card_perk(conn, current_user.id, perk_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)


@router.put("/items/{perk_id}/usage", response_model=PerksDashboardResponse)
def set_perk_usage_endpoint(
    perk_id: str,
    payload: SetPerkUsageRequest,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(get_current_user),
):
    parsed_date = _parse_as_of(as_of)
    with get_db() as conn:
        try:
            set_perk_usage(conn, current_user.id, perk_id, payload, as_of=parsed_date)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_perks_dashboard(conn, current_user.id, as_of=parsed_date)
