from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.database import get_db
from app.models import (
    CategoryBadge,
    PairTransferRequest,
    ReconcileTransfersResponse,
    RecoverSwipeResponse,
    ReviewCardOut,
    ReviewPreferencesOut,
    ReviewPreferencesUpdate,
    ReviewQueueResponse,
    SameMerchantCountOut,
    SwipeRequest,
    SwipeResponse,
    SwipeSortBy,
    TransactionListResponse,
    TransactionOut,
    TransactionUpdate,
    TransferCandidateOut,
    TransferPartnerSummary,
)
from app.security import CurrentUser, get_current_user
from app.services.categorization import (
    UserCategoryHistory,
    apply_swipe_decision,
    build_user_category_history,
    clean_zelle_merchant_name,
    get_next_plausible_category,
    get_swipe_history_count,
    normalize_merchant_key,
    parse_rejected_ids,
    recover_last_swipe,
    should_default_bulk_merchant,
)
from app.services.income import (
    get_income_source_label,
    reconcile_income_labels,
    set_manual_income_label,
)
from app.services.transfers import (
    TransferPairConflictError,
    find_pair_candidates,
    pair_transactions_manually,
    reconcile_transfer_pairs,
    set_manual_transfer_flag,
    unpair_transaction,
)

router = APIRouter(prefix="/api/transactions", tags=["transactions"])

TX_JOIN_SELECT = """
    SELECT
        t.*,
        a.name AS account_name,
        a.mask AS account_mask,
        a.type AS account_type,
        i.name AS institution_name,
        c.name AS category_name,
        c.color AS category_color,
        pt.id AS partner_id,
        pt.date AS partner_date,
        pt.merchant_name AS partner_merchant_name,
        pt.amount AS partner_amount,
        pa.name AS partner_account_name,
        pa.mask AS partner_account_mask,
        pi.name AS partner_institution_name
    FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    JOIN institutions i ON i.id = a.institution_id
    JOIN categories c ON c.id = t.category_id
    LEFT JOIN transactions pt ON pt.id = t.transfer_pair_id AND pt.user_id = t.user_id
    LEFT JOIN accounts pa ON pa.id = pt.account_id
    LEFT JOIN institutions pi ON pi.id = pa.institution_id
"""


def _row_to_tx(r) -> TransactionOut:
    partner: TransferPartnerSummary | None = None
    if r["partner_id"] is not None:
        partner = TransferPartnerSummary(
            id=r["partner_id"],
            date=r["partner_date"],
            merchant_name=r["partner_merchant_name"],
            amount=round(float(r["partner_amount"]), 2),
            account_name=r["partner_account_name"],
            account_mask=r["partner_account_mask"],
            institution_name=r["partner_institution_name"],
        )

    is_income = bool(r["is_income"]) and not bool(r["is_transfer"])
    income_source = (r["income_source"] or "") if is_income else ""

    return TransactionOut(
        id=r["id"],
        account_id=r["account_id"],
        account_name=r["account_name"],
        account_mask=r["account_mask"],
        account_type=r["account_type"],
        institution_name=r["institution_name"],
        date=r["date"],
        posted_date=r["posted_date"],
        merchant_name=r["merchant_name"],
        raw_description=r["raw_description"],
        amount=round(float(r["amount"]), 2),
        payment_channel=r["payment_channel"],
        bank_category_code=r["bank_category_code"],
        bank_category_label=r["bank_category_label"],
        category_id=r["category_id"],
        category_name=r["category_name"],
        category_color=r["category_color"],
        category_confidence=int(r["category_confidence"]),
        rejected_category_ids=parse_rejected_ids(r["rejected_category_ids"]),
        user_note=r["user_note"],
        is_pending=bool(r["is_pending"]),
        is_transfer=bool(r["is_transfer"]),
        transfer_pair_id=r["transfer_pair_id"],
        transfer_match_type=r["transfer_match_type"] or "",
        transfer_locked=bool(r["transfer_locked"]),
        transfer_partner=partner,
        is_income=is_income,
        income_source=income_source,
        income_source_label=get_income_source_label(income_source) if is_income else "",
        income_locked=bool(r["income_locked"]),
    )


def _validate_iso_date(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"Invalid {field_name}; expected YYYY-MM-DD."
        ) from exc
    return cleaned


def _parse_exclude_ids(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    parts = raw.split(",") if isinstance(raw, str) else raw
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in parts:
        val = str(item).strip()
        if val and val not in seen:
            seen.add(val)
            cleaned.append(val)
            if len(cleaned) >= 500:
                break
    return cleaned


def _build_review_where(
    *,
    user_id: str,
    max_confidence: int,
    start_date: str | None = None,
    end_date: str | None = None,
    account_id: str | None = None,
    hide_pending: bool = False,
    exclude_ids: list[str] | None = None,
    alias: str = "t",
) -> tuple[str, list[object]]:
    prefix = f"{alias}." if alias else ""
    clauses = [
        f"{prefix}user_id = ?",
        f"{prefix}is_transfer = 0",
        f"{prefix}is_income = 0",
        f"{prefix}category_confidence <= ?",
    ]
    params: list[object] = [user_id, max_confidence]

    if start_date:
        clauses.append(f"{prefix}date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append(f"{prefix}date <= ?")
        params.append(end_date)
    if account_id:
        clauses.append(f"{prefix}account_id = ?")
        params.append(account_id)
    if hide_pending:
        clauses.append(f"{prefix}is_pending = 0")
    if exclude_ids:
        placeholders = ",".join("?" for _ in exclude_ids)
        clauses.append(f"{prefix}id NOT IN ({placeholders})")
        params.extend(exclude_ids)

    return " AND ".join(clauses), params


def _count_badge_unverified(
    conn,
    *,
    user_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    hide_pending: bool = False,
) -> int:
    where_sql, params = _build_review_where(
        user_id=user_id,
        max_confidence=99,
        start_date=start_date,
        end_date=end_date,
        account_id=None,
        hide_pending=hide_pending,
        exclude_ids=None,
        alias="",
    )
    row = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM transactions WHERE {where_sql}",
        params,
    ).fetchone()
    return int(row["cnt"]) if row else 0


def _review_order_by(sort_by: SwipeSortBy) -> str:
    # Keep actively swiped-down cards at the top until confirmed or skipped.
    pinned_prefix = (
        "CASE WHEN t.last_reviewed_at IS NOT NULL THEN 0 ELSE 1 END ASC, "
        "t.last_reviewed_at DESC"
    )
    if sort_by == "date_desc":
        return f"{pinned_prefix}, t.date DESC, t.category_confidence ASC, t.id DESC"
    if sort_by == "amount_desc":
        return f"{pinned_prefix}, ABS(t.amount) DESC, t.date DESC, t.category_confidence ASC"
    return f"{pinned_prefix}, t.category_confidence ASC, t.date DESC"


def _tx_matches_review_filter(
    row,
    *,
    max_confidence: int,
    start_date: str | None,
    end_date: str | None,
    account_id: str | None,
    hide_pending: bool,
) -> bool:
    if row is None:
        return False
    if bool(row["is_transfer"]) or bool(row["is_income"]):
        return False
    if int(row["category_confidence"]) > max_confidence:
        return False
    tx_date = str(row["date"])
    if start_date and tx_date < start_date:
        return False
    if end_date and tx_date > end_date:
        return False
    if account_id and str(row["account_id"]) != account_id:
        return False
    if hide_pending and bool(row["is_pending"]):
        return False
    return True


def _count_unverified_by_merchant(conn, user_id: str) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT merchant_name
        FROM transactions
        WHERE user_id = ? AND is_transfer = 0 AND is_income = 0 AND category_confidence < 100
        """,
        (user_id,),
    ).fetchall()
    counts: dict[str, int] = {}
    for r in rows:
        key = normalize_merchant_key(r["merchant_name"])
        if key:
            counts[key] = counts.get(key, 0) + 1
    return counts


def _build_review_card(
    row,
    all_cats,
    merchant_counts: dict[str, int],
    history: UserCategoryHistory | None = None,
) -> ReviewCardOut:
    tx_out = _row_to_tx(row)
    current_badge = CategoryBadge(
        id=tx_out.category_id,
        name=tx_out.category_name,
        color=tx_out.category_color,
    )
    next_badge, remaining_candidates = get_next_plausible_category(row, all_cats, history=history)
    m_key = normalize_merchant_key(tx_out.merchant_name)
    same_merchant_count = merchant_counts.get(m_key, 1) if m_key else 1
    cat_by_id = {str(c["id"]): c for c in all_cats}
    rejected_badges = [
        CategoryBadge(
            id=str(cat_by_id[cid]["id"]),
            name=str(cat_by_id[cid]["name"]),
            color=str(cat_by_id[cid]["color"]),
        )
        for cid in tx_out.rejected_category_ids
        if cid in cat_by_id
    ]
    return ReviewCardOut(
        transaction=tx_out,
        current_category=current_badge,
        next_plausible_category=next_badge,
        remaining_candidates=remaining_candidates,
        same_merchant_count=max(1, same_merchant_count),
        same_merchant_label=clean_zelle_merchant_name(tx_out.merchant_name) or tx_out.merchant_name,
        default_apply_same_merchant=should_default_bulk_merchant(
            tx_out.merchant_name, tx_out.payment_channel
        ),
        rejected_categories=rejected_badges,
    )


def _load_review_preferences(conn, user_id: str) -> ReviewPreferencesOut:
    row = conn.execute(
        """
        SELECT
            swipe_date_preset,
            swipe_start_date,
            swipe_end_date,
            swipe_max_confidence,
            swipe_sort_by,
            swipe_hide_pending
        FROM user_preferences
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()
    if not row:
        return ReviewPreferencesOut()
    preset = str(row["swipe_date_preset"] or "all")
    if preset not in ("all", "this_month", "last_30_days", "last_90_days", "ytd", "custom"):
        preset = "all"
    sort_by = str(row["swipe_sort_by"] or "confidence")
    if sort_by not in ("confidence", "date_desc", "amount_desc"):
        sort_by = "confidence"
    max_conf = max(0, min(99, int(row["swipe_max_confidence"])))
    return ReviewPreferencesOut(
        swipe_date_preset=preset,  # type: ignore[arg-type]
        swipe_start_date=row["swipe_start_date"] or None,
        swipe_end_date=row["swipe_end_date"] or None,
        swipe_max_confidence=max_conf,
        swipe_sort_by=sort_by,  # type: ignore[arg-type]
        swipe_hide_pending=bool(row["swipe_hide_pending"]),
    )


@router.get("/review-preferences", response_model=ReviewPreferencesOut)
def get_review_preferences(current_user: CurrentUser = Depends(get_current_user)):
    """Return this user's persisted Swipe review preferences."""
    with get_db() as conn:
        return _load_review_preferences(conn, current_user.id)


@router.put("/review-preferences", response_model=ReviewPreferencesOut)
def update_review_preferences(
    payload: ReviewPreferencesUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Persist this user's Swipe date range, confidence filter, sort order, and pending preference."""
    with get_db() as conn:
        current = _load_review_preferences(conn, current_user.id)
        fields = payload.model_fields_set

        preset = (
            payload.swipe_date_preset
            if ("swipe_date_preset" in fields and payload.swipe_date_preset is not None)
            else current.swipe_date_preset
        )
        start_date = (
            _validate_iso_date(payload.swipe_start_date, "swipe_start_date")
            if "swipe_start_date" in fields
            else current.swipe_start_date
        )
        end_date = (
            _validate_iso_date(payload.swipe_end_date, "swipe_end_date")
            if "swipe_end_date" in fields
            else current.swipe_end_date
        )
        max_conf = (
            int(payload.swipe_max_confidence)
            if ("swipe_max_confidence" in fields and payload.swipe_max_confidence is not None)
            else current.swipe_max_confidence
        )
        sort_by = (
            payload.swipe_sort_by
            if ("swipe_sort_by" in fields and payload.swipe_sort_by is not None)
            else current.swipe_sort_by
        )
        hide_pending = (
            bool(payload.swipe_hide_pending)
            if ("swipe_hide_pending" in fields and payload.swipe_hide_pending is not None)
            else current.swipe_hide_pending
        )

        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        conn.execute(
            """
            INSERT INTO user_preferences (
                user_id,
                swipe_date_preset,
                swipe_start_date,
                swipe_end_date,
                swipe_max_confidence,
                swipe_sort_by,
                swipe_hide_pending,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                swipe_date_preset = excluded.swipe_date_preset,
                swipe_start_date = excluded.swipe_start_date,
                swipe_end_date = excluded.swipe_end_date,
                swipe_max_confidence = excluded.swipe_max_confidence,
                swipe_sort_by = excluded.swipe_sort_by,
                swipe_hide_pending = excluded.swipe_hide_pending,
                updated_at = excluded.updated_at
            """,
            (
                current_user.id,
                preset,
                start_date,
                end_date,
                max_conf,
                sort_by,
                1 if hide_pending else 0,
                now_iso,
            ),
        )
        return _load_review_preferences(conn, current_user.id)


@router.get("/review-queue", response_model=ReviewQueueResponse)
def get_review_queue(
    max_confidence: int = Query(default=99, ge=0, le=99),
    limit: int = Query(default=30, ge=1, le=100),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    sort_by: SwipeSortBy = Query(default="confidence"),
    account_id: str | None = Query(default=None),
    hide_pending: bool = Query(default=False),
    exclude_ids: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return this user's unverified expense transactions (< 100 confidence) ordered for swipe review."""
    clean_start = _validate_iso_date(start_date, "start_date")
    clean_end = _validate_iso_date(end_date, "end_date")
    clean_account = (account_id or "").strip() or None
    excluded = _parse_exclude_ids(exclude_ids)

    with get_db() as conn:
        all_cats = conn.execute(
            """
            SELECT id, name, color, sort_order
            FROM categories
            WHERE user_id = ?
            ORDER BY sort_order ASC, name ASC
            """,
            (current_user.id,),
        ).fetchall()

        where_sql, where_params = _build_review_where(
            user_id=current_user.id,
            max_confidence=max_confidence,
            start_date=clean_start,
            end_date=clean_end,
            account_id=clean_account,
            hide_pending=hide_pending,
            exclude_ids=excluded,
            alias="t",
        )

        total_unverified = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM transactions t WHERE {where_sql}",
            where_params,
        ).fetchone()["cnt"]

        skipped_in_filter = 0
        if excluded:
            base_where, base_params = _build_review_where(
                user_id=current_user.id,
                max_confidence=max_confidence,
                start_date=clean_start,
                end_date=clean_end,
                account_id=clean_account,
                hide_pending=hide_pending,
                exclude_ids=None,
                alias="t",
            )
            placeholders = ",".join("?" for _ in excluded)
            skipped_in_filter = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM transactions t WHERE {base_where} AND t.id IN ({placeholders})",
                    [*base_params, *excluded],
                ).fetchone()["cnt"]
            )

        badge_unverified = _count_badge_unverified(
            conn,
            user_id=current_user.id,
            start_date=clean_start,
            end_date=clean_end,
            hide_pending=hide_pending,
        )

        order_by_sql = _review_order_by(sort_by)
        rows = conn.execute(
            f"""
            {TX_JOIN_SELECT}
            WHERE {where_sql}
            ORDER BY {order_by_sql}
            LIMIT ?
            """,
            [*where_params, limit],
        ).fetchall()

        merchant_counts = _count_unverified_by_merchant(conn, current_user.id)
        history = build_user_category_history(conn, current_user.id)
        recoverable_count = get_swipe_history_count(conn, current_user.id)

    cards = [_build_review_card(row, all_cats, merchant_counts, history) for row in rows]
    return ReviewQueueResponse(
        items=cards,
        total_unverified=int(total_unverified),
        badge_unverified=badge_unverified,
        skipped_in_filter=skipped_in_filter,
        can_recover=recoverable_count > 0,
        recoverable_count=recoverable_count,
    )


@router.post("/swipe/recover", response_model=RecoverSwipeResponse)
def recover_swipe(
    max_confidence: int = Query(default=99, ge=0, le=99),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    account_id: str | None = Query(default=None),
    hide_pending: bool = Query(default=False),
    exclude_ids: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Undo this user's most recent swipe decision (including same-merchant bulk updates)."""
    clean_start = _validate_iso_date(start_date, "start_date")
    clean_end = _validate_iso_date(end_date, "end_date")
    clean_account = (account_id or "").strip() or None
    excluded = _parse_exclude_ids(exclude_ids)

    with get_db() as conn:
        try:
            recovered_tx_id, previous_direction, restored_count = recover_last_swipe(
                conn, user_id=current_user.id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        all_cats = conn.execute(
            """
            SELECT id, name, color, sort_order
            FROM categories
            WHERE user_id = ?
            ORDER BY sort_order ASC, name ASC
            """,
            (current_user.id,),
        ).fetchall()
        merchant_counts = _count_unverified_by_merchant(conn, current_user.id)
        history = build_user_category_history(conn, current_user.id)
        row = conn.execute(
            f"{TX_JOIN_SELECT} WHERE t.id = ? AND t.user_id = ?",
            (recovered_tx_id, current_user.id),
        ).fetchone()
        recovered_card = (
            _build_review_card(row, all_cats, merchant_counts, history)
            if row is not None
            else None
        )
        matches_filter = _tx_matches_review_filter(
            row,
            max_confidence=max_confidence,
            start_date=clean_start,
            end_date=clean_end,
            account_id=clean_account,
            hide_pending=hide_pending,
        )

        # Ensure recovered tx itself is not counted as excluded.
        effective_excluded = [eid for eid in excluded if eid != recovered_tx_id]
        where_sql, where_params = _build_review_where(
            user_id=current_user.id,
            max_confidence=max_confidence,
            start_date=clean_start,
            end_date=clean_end,
            account_id=clean_account,
            hide_pending=hide_pending,
            exclude_ids=effective_excluded,
            alias="t",
        )
        remaining = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM transactions t WHERE {where_sql}",
            where_params,
        ).fetchone()["cnt"]
        badge_unverified = _count_badge_unverified(
            conn,
            user_id=current_user.id,
            start_date=clean_start,
            end_date=clean_end,
            hide_pending=hide_pending,
        )
        recoverable_count = get_swipe_history_count(conn, current_user.id)

    return RecoverSwipeResponse(
        recovered_card=recovered_card,
        matches_active_filter=matches_filter,
        restored_count=restored_count,
        previous_direction=previous_direction,  # type: ignore[arg-type]
        remaining_unverified=int(remaining),
        badge_unverified=badge_unverified,
        can_recover=recoverable_count > 0,
        recoverable_count=recoverable_count,
    )


@router.post("/{tx_id}/swipe", response_model=SwipeResponse)
def swipe_transaction(
    tx_id: str,
    payload: SwipeRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    clean_start = _validate_iso_date(payload.start_date, "start_date")
    clean_end = _validate_iso_date(payload.end_date, "end_date")
    clean_account = (payload.account_id or "").strip() or None
    excluded = _parse_exclude_ids(payload.exclude_ids)

    with get_db() as conn:
        try:
            (
                _,
                assigned_badge,
                rejected_ids,
                cycle_reset,
                merchant_updated_count,
                affected_tx_ids,
            ) = apply_swipe_decision(
                conn,
                user_id=current_user.id,
                tx_id=tx_id,
                direction=payload.direction,
                presented_alternative_id=payload.presented_alternative_id,
                apply_to_same_merchant=payload.apply_to_same_merchant,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        row = conn.execute(
            f"{TX_JOIN_SELECT} WHERE t.id = ? AND t.user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()

        updated_card: ReviewCardOut | None = None
        if payload.direction == "down" and row is not None:
            all_cats = conn.execute(
                """
                SELECT id, name, color, sort_order
                FROM categories
                WHERE user_id = ?
                ORDER BY sort_order ASC, name ASC
                """,
                (current_user.id,),
            ).fetchall()
            merchant_counts = _count_unverified_by_merchant(conn, current_user.id)
            history = build_user_category_history(conn, current_user.id)
            updated_card = _build_review_card(row, all_cats, merchant_counts, history)

        where_sql, where_params = _build_review_where(
            user_id=current_user.id,
            max_confidence=payload.max_confidence,
            start_date=clean_start,
            end_date=clean_end,
            account_id=clean_account,
            hide_pending=payload.hide_pending,
            exclude_ids=excluded,
            alias="t",
        )
        remaining = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM transactions t WHERE {where_sql}",
            where_params,
        ).fetchone()["cnt"]
        badge_unverified = _count_badge_unverified(
            conn,
            user_id=current_user.id,
            start_date=clean_start,
            end_date=clean_end,
            hide_pending=payload.hide_pending,
        )
        recoverable_count = get_swipe_history_count(conn, current_user.id)

    tx_out = _row_to_tx(row)
    return SwipeResponse(
        transaction=tx_out,
        direction=payload.direction,
        assigned_category=assigned_badge,
        confidence=tx_out.category_confidence,
        rejected_category_ids=rejected_ids,
        cycle_reset=cycle_reset,
        remaining_unverified=int(remaining),
        badge_unverified=badge_unverified,
        merchant_updated_count=merchant_updated_count,
        affected_tx_ids=affected_tx_ids,
        applied_to_same_merchant=(
            payload.apply_to_same_merchant if payload.direction in ("right", "left") else False
        ),
        can_recover=recoverable_count > 0,
        recoverable_count=recoverable_count,
        updated_card=updated_card,
    )


@router.get("", response_model=TransactionListResponse)
def list_transactions(
    tx_type: Literal["expenses", "income", "all"] = Query(default="expenses"),
    income_source: str | None = Query(default=None),
    account_type: str | None = Query(default=None, pattern="^(credit|depository)$"),
    account_id: str | None = None,
    category_id: str | None = None,
    payment_channel: str | None = None,
    start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    search: str | None = None,
    include_transfers: bool = False,
    sort_by: Literal["date", "amount"] = Query(default="date"),
    sort_dir: Literal["desc", "asc"] = Query(default="desc"),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(get_current_user),
):
    conditions: list[str] = ["t.user_id = ?"]
    params: list[object] = [current_user.id]

    if tx_type == "income":
        # Internal transfers are ALWAYS excluded from income.
        conditions.append("t.is_transfer = 0")
        conditions.append("t.is_income = 1")
        if income_source and income_source.strip():
            conditions.append("t.income_source = ?")
            params.append(income_source.strip().lower())
    elif tx_type == "expenses":
        conditions.append("t.is_income = 0")
        if not include_transfers:
            conditions.append("t.is_transfer = 0")
    else:
        # tx_type == "all"
        if not include_transfers:
            conditions.append("t.is_transfer = 0")
        if income_source and income_source.strip():
            conditions.append("t.income_source = ?")
            params.append(income_source.strip().lower())

    if account_type:
        conditions.append("a.type = ?")
        params.append(account_type)
    if account_id:
        conditions.append("t.account_id = ?")
        params.append(account_id)
    if category_id and tx_type != "income":
        conditions.append("t.category_id = ?")
        params.append(category_id)
    if payment_channel:
        conditions.append("t.payment_channel = ?")
        params.append(payment_channel)
    if start_date:
        conditions.append("t.date >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("t.date <= ?")
        params.append(end_date)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        conditions.append(
            "(LOWER(t.merchant_name) LIKE ? OR LOWER(t.raw_description) LIKE ? OR LOWER(t.user_note) LIKE ? OR LOWER(t.bank_category_code) LIKE ?)"
        )
        params.extend([like, like, like, like])

    where_sql = f"WHERE {' AND '.join(conditions)}"

    if sort_by == "amount":
        if tx_type == "income":
            order_sql = (
                "(-t.amount) DESC, t.date DESC, t.id DESC"
                if sort_dir == "desc"
                else "(-t.amount) ASC, t.date DESC, t.id DESC"
            )
        elif tx_type == "all":
            order_sql = (
                "ABS(t.amount) DESC, t.date DESC, t.id DESC"
                if sort_dir == "desc"
                else "ABS(t.amount) ASC, t.date DESC, t.id DESC"
            )
        else:
            order_sql = (
                "t.amount DESC, t.date DESC, t.id DESC"
                if sort_dir == "desc"
                else "t.amount ASC, t.date DESC, t.id DESC"
            )
    else:
        order_sql = (
            "t.date DESC, t.is_pending DESC, t.id DESC"
            if sort_dir == "desc"
            else "t.date ASC, t.is_pending ASC, t.id ASC"
        )

    with get_db() as conn:
        rows = conn.execute(
            f"""
            {TX_JOIN_SELECT}
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        agg = conn.execute(
            f"""
            SELECT
                COUNT(*) AS cnt,
                COALESCE(SUM(CASE WHEN t.is_transfer = 0 AND t.is_income = 0 THEN t.amount ELSE 0.0 END), 0.0) AS total_spend,
                COALESCE(SUM(CASE WHEN t.is_transfer = 0 AND t.is_income = 1 THEN -t.amount ELSE 0.0 END), 0.0) AS total_income
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            {where_sql}
            """,
            params,
        ).fetchone()

    total_count = int(agg["cnt"])
    loaded_end = offset + len(rows)
    has_more = loaded_end < total_count

    return TransactionListResponse(
        items=[_row_to_tx(r) for r in rows],
        total_count=total_count,
        total_spend=round(float(agg["total_spend"]), 2),
        total_income=round(float(agg["total_income"]), 2),
        has_more=has_more,
        next_offset=loaded_end if has_more else None,
    )


@router.post("/reconcile-transfers", response_model=ReconcileTransfersResponse)
def reconcile_transfers_endpoint(current_user: CurrentUser = Depends(get_current_user)):
    """Re-run rigid paired transfer reconciliation and income classification."""
    with get_db() as conn:
        counts = reconcile_transfer_pairs(conn, current_user.id)
        reconcile_income_labels(conn, current_user.id)
    return ReconcileTransfersResponse(**counts)


@router.get("/{tx_id}/pair-candidates", response_model=list[TransferCandidateOut])
def get_pair_candidates(
    tx_id: str,
    limit: int = Query(default=15, ge=1, le=50),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return ranked opposite-sign candidate transactions to pair with `tx_id`."""
    with get_db() as conn:
        try:
            candidates = find_pair_candidates(conn, current_user.id, tx_id, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [TransferCandidateOut(**item) for item in candidates]


@router.post("/{tx_id}/pair", response_model=TransactionOut)
def pair_transaction_endpoint(
    tx_id: str,
    payload: PairTransferRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Manually pair two unpaired transactions into a locked 1-to-1 transfer / offset pair."""
    import sqlite3

    with get_db() as conn:
        try:
            pair_transactions_manually(conn, current_user.id, tx_id, payload.partner_tx_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TransferPairConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="One of these transactions is already paired with another transaction.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        row = conn.execute(
            f"{TX_JOIN_SELECT} WHERE t.id = ? AND t.user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()
        return _row_to_tx(row)


@router.post("/{tx_id}/unpair", response_model=TransactionOut)
def unpair_transaction_endpoint(
    tx_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Symmetrically unpair a transaction and its partner and lock both as non-transfers."""
    with get_db() as conn:
        try:
            unpair_transaction(conn, current_user.id, tx_id, lock=True)
            reconcile_income_labels(conn, current_user.id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        row = conn.execute(
            f"{TX_JOIN_SELECT} WHERE t.id = ? AND t.user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()
        return _row_to_tx(row)


@router.get("/{tx_id}/same-merchant-count", response_model=SameMerchantCountOut)
def get_same_merchant_count(
    tx_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return how many other non-transfer, non-income expenses share this transaction's merchant."""
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, merchant_name, category_id FROM transactions WHERE id = ? AND user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found.")

        merchant_name = str(existing["merchant_name"] or "")
        existing_cat_id = str(existing["category_id"] or "")
        merchant_key = normalize_merchant_key(merchant_name)
        if not merchant_key:
            return SameMerchantCountOut(
                merchant_name=merchant_name,
                other_expense_count=0,
                other_unconfirmed_or_different_count=0,
            )

        rows = conn.execute(
            """
            SELECT merchant_name, category_id, category_confidence
            FROM transactions
            WHERE user_id = ?
              AND id != ?
              AND is_transfer = 0
              AND is_income = 0
            """,
            (current_user.id, tx_id),
        ).fetchall()
        same_merchant_rows = [
            r for r in rows if normalize_merchant_key(r["merchant_name"]) == merchant_key
        ]
        other_count = len(same_merchant_rows)
        other_actionable = sum(
            1
            for r in same_merchant_rows
            if str(r["category_id"]) != existing_cat_id or int(r["category_confidence"]) < 100
        )
        display_merchant = clean_zelle_merchant_name(merchant_name) or merchant_name
        return SameMerchantCountOut(
            merchant_name=display_merchant,
            other_expense_count=other_count,
            other_unconfirmed_or_different_count=other_actionable,
        )


@router.patch("/{tx_id}", response_model=TransactionOut)
def update_transaction(
    tx_id: str,
    payload: TransactionUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    if payload.is_transfer is True and payload.is_income is True:
        raise HTTPException(
            status_code=400,
            detail="A transaction cannot be both an internal transfer and income.",
        )

    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, merchant_name, is_income FROM transactions WHERE id = ? AND user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found.")

        original_merchant_key = normalize_merchant_key(existing["merchant_name"])
        updates: list[str] = []
        params: list[object] = []

        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        if payload.category_id is not None:
            cat = conn.execute(
                "SELECT id FROM categories WHERE id = ? AND user_id = ?",
                (payload.category_id, current_user.id),
            ).fetchone()
            if not cat:
                raise HTTPException(status_code=400, detail="Category does not exist.")
            updates.append("category_id = ?")
            params.append(payload.category_id)
            updates.append("category_confidence = 100")
            updates.append("rejected_category_ids = '[]'")
            updates.append("last_reviewed_at = ?")
            params.append(now_iso)
        if payload.user_note is not None:
            updates.append("user_note = ?")
            params.append(payload.user_note.strip())
        if payload.merchant_name is not None:
            updates.append("merchant_name = ?")
            params.append(payload.merchant_name.strip())

        if updates:
            conn.execute(
                f"UPDATE transactions SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                [*params, tx_id, current_user.id],
            )

        if payload.is_transfer is not None:
            set_manual_transfer_flag(conn, current_user.id, tx_id, payload.is_transfer)

        if payload.is_income is not None:
            try:
                set_manual_income_label(
                    conn,
                    current_user.id,
                    tx_id,
                    is_income=payload.is_income,
                    income_source=payload.income_source,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif payload.income_source is not None and payload.is_transfer is not True:
            try:
                set_manual_income_label(
                    conn,
                    current_user.id,
                    tx_id,
                    is_income=True,
                    income_source=payload.income_source,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        updated_same_merchant_count = 0
        final_is_income = (
            payload.is_income
            if payload.is_income is not None
            else bool(existing["is_income"])
        )
        if (
            payload.apply_category_to_same_merchant
            and payload.category_id is not None
            and not final_is_income
        ):
            new_merchant_key = (
                normalize_merchant_key(payload.merchant_name)
                if payload.merchant_name is not None
                else original_merchant_key
            )
            keys_to_match = {k for k in (original_merchant_key, new_merchant_key) if k}
            if keys_to_match:
                siblings = conn.execute(
                    """
                    SELECT id, merchant_name
                    FROM transactions
                    WHERE user_id = ?
                      AND id != ?
                      AND is_transfer = 0
                      AND is_income = 0
                    """,
                    (current_user.id, tx_id),
                ).fetchall()
                sibling_ids = [
                    r["id"]
                    for r in siblings
                    if normalize_merchant_key(r["merchant_name"]) in keys_to_match
                ]
                if sibling_ids:
                    placeholders = ",".join("?" for _ in sibling_ids)
                    conn.execute(
                        f"""
                        UPDATE transactions
                        SET category_id = ?,
                            category_confidence = 100,
                            rejected_category_ids = '[]',
                            last_reviewed_at = ?
                        WHERE user_id = ? AND id IN ({placeholders})
                        """,
                        [payload.category_id, now_iso, current_user.id, *sibling_ids],
                    )
                    updated_same_merchant_count = len(sibling_ids)

                # Learn per-user merchant rule(s) so future synced expenses also get 100% confidence.
                for m_key in keys_to_match:
                    conn.execute(
                        """
                        INSERT INTO merchant_rules (user_id, merchant_key, category_id, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(user_id, merchant_key)
                        DO UPDATE SET category_id = excluded.category_id, updated_at = excluded.updated_at
                        """,
                        (current_user.id, m_key, payload.category_id, now_iso),
                    )

        row = conn.execute(
            f"{TX_JOIN_SELECT} WHERE t.id = ? AND t.user_id = ?",
            (tx_id, current_user.id),
        ).fetchone()
        tx_out = _row_to_tx(row)
        tx_out.updated_same_merchant_count = updated_same_merchant_count
        return tx_out
