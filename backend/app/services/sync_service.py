import sqlite3
import time
import uuid
from datetime import datetime, timezone

from app.database import seed_default_categories_for_user
from app.models import AccountOut, InstitutionOut, SyncResult
from app.providers.base import BankSyncProvider, ProviderSyncBatch, ProviderTransaction
from app.providers.mock_plaid import MockPlaidProvider
from app.providers.plaid_live import PlaidAPIError, PlaidLiveProvider
from app.security import decrypt_secret, encrypt_secret
from app.services.categorization import compute_initial_confidence, normalize_merchant_key
from app.services.income import reconcile_income_labels
from app.services.transfers import reconcile_transfer_pairs

KEYWORD_RULES: list[tuple[tuple[str, ...], str]] = [
    (("trader joe", "whole foods", "wholefds", "costco", "market", "grocery", "safeway"), "Groceries"),
    (("coffee", "ramen", "bistro", "restaurant", "sushi", "bakery", "sweetgreen", "dinner", "cafe"), "Restaurants"),
    (("airline", "delta", "united", "marriott", "hotel", "lyft", "uber", "airport", "lounge"), "Travel"),
    (("rent", "apartments", "home depot", "lowe", "hardware", "pg&e", "electric", "cleaning", "handyman", "landscaping", "hoa"), "Home"),
    (("amazon", "amzn", "target", "uniqlo", "apple store", "apple.com"), "Shopping"),
]


def get_mock_provider() -> MockPlaidProvider:
    return MockPlaidProvider()


def get_plaid_provider() -> PlaidLiveProvider:
    return PlaidLiveProvider()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resolve_category_and_confidence(
    conn: sqlite3.Connection, user_id: str, tx: ProviderTransaction
) -> tuple[str, int]:
    rows = conn.execute(
        "SELECT id, name, is_default_other FROM categories WHERE user_id = ?", (user_id,)
    ).fetchall()
    if not rows:
        seed_default_categories_for_user(conn, user_id)
        rows = conn.execute(
            "SELECT id, name, is_default_other FROM categories WHERE user_id = ?", (user_id,)
        ).fetchall()

    by_id = {row["id"] for row in rows}
    by_lower = {row["name"].lower(): row["id"] for row in rows}
    default_other = next(
        (str(row["id"]) for row in rows if row["is_default_other"] or row["name"].lower() == "other"),
        rows[0]["id"] if rows else "cat_other",
    )

    # Check learned per-user merchant rule first (set when the user confirms a merchant via Swipe).
    merchant_key = normalize_merchant_key(tx.merchant_name)
    if merchant_key and not tx.is_transfer:
        rule = conn.execute(
            "SELECT category_id FROM merchant_rules WHERE user_id = ? AND merchant_key = ?",
            (user_id, merchant_key),
        ).fetchone()
        if not rule and "zelle" in merchant_key:
            # Backward compatibility for Zelle rules saved before trailing reference stripping.
            legacy_rows = conn.execute(
                """
                SELECT merchant_key, category_id
                FROM merchant_rules
                WHERE user_id = ? AND merchant_key LIKE '%zelle%'
                ORDER BY updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            rule = next(
                (r for r in legacy_rows if normalize_merchant_key(str(r["merchant_key"])) == merchant_key),
                None,
            )
        if rule and rule["category_id"] in by_id:
            return str(rule["category_id"]), 100

    matched_hint = False
    matched_keyword = False
    chosen_id: str | None = None

    if tx.suggested_category and tx.suggested_category.lower() in by_lower:
        chosen_id = by_lower[tx.suggested_category.lower()]
        matched_hint = True
    else:
        haystack = f"{tx.merchant_name} {tx.raw_description}".lower()
        for keywords, cat_name in KEYWORD_RULES:
            if any(kw in haystack for kw in keywords) and cat_name.lower() in by_lower:
                chosen_id = by_lower[cat_name.lower()]
                matched_keyword = True
                break

    if not chosen_id:
        chosen_id = default_other

    confidence = compute_initial_confidence(
        provider_confidence=tx.initial_confidence,
        payment_channel=tx.payment_channel,
        bank_category_code=tx.bank_category_code,
        matched_provider_hint=matched_hint,
        matched_keyword=matched_keyword,
    )
    return str(chosen_id), confidence


def fetch_institution_out(
    conn: sqlite3.Connection, institution_id: str, user_id: str
) -> InstitutionOut | None:
    inst_row = conn.execute(
        "SELECT * FROM institutions WHERE id = ? AND user_id = ?",
        (institution_id, user_id),
    ).fetchone()
    if not inst_row:
        return None

    acc_rows = conn.execute(
        """
        SELECT a.*, i.name AS institution_name
        FROM accounts a
        JOIN institutions i ON i.id = a.institution_id
        WHERE a.institution_id = ? AND a.user_id = ? AND a.is_active = 1
        ORDER BY CASE a.type WHEN 'credit' THEN 0 ELSE 1 END, a.name
        """,
        (institution_id, user_id),
    ).fetchall()

    accounts = [
        AccountOut(
            id=r["id"],
            institution_id=r["institution_id"],
            institution_name=r["institution_name"],
            provider_account_id=r["provider_account_id"],
            name=r["name"],
            mask=r["mask"],
            type=r["type"],
            subtype=r["subtype"],
            current_balance=round(float(r["current_balance"]), 2),
            is_active=bool(r["is_active"]),
        )
        for r in acc_rows
    ]

    return InstitutionOut(
        id=inst_row["id"],
        provider_institution_id=inst_row["provider_institution_id"],
        name=inst_row["name"],
        provider_type=inst_row["provider_type"],
        status=inst_row["status"],
        error_message=inst_row["error_message"] or "",
        last_synced_at=inst_row["last_synced_at"],
        accounts=accounts,
    )


def _apply_sync_batch(
    conn: sqlite3.Connection,
    user_id: str,
    institution_id: str,
    institution_name: str,
    acc_map: dict[str, str],
    batch: ProviderSyncBatch,
) -> SyncResult:
    added_count = 0
    modified_count = 0
    removed_count = 0
    local_acc_ids = list(acc_map.values())

    for tx in batch.added:
        local_acc_id = acc_map.get(tx.provider_account_id)
        if not local_acc_id:
            continue
        cat_id, confidence = _resolve_category_and_confidence(conn, user_id, tx)
        rejected_json = "[]"
        last_reviewed_at: str | None = None
        user_note = ""
        is_transfer_val = 1 if tx.is_transfer else 0
        transfer_locked_val = 0
        is_income_val = 0
        income_source_val = ""
        income_locked_val = 0

        # If Plaid is posting a previously pending transaction, preserve any manual
        # categorization (100% confidence), note, or transfer/income locks set by the user.
        if tx.pending_transaction_id:
            pending_row = conn.execute(
                """
                SELECT category_id, category_confidence, rejected_category_ids, last_reviewed_at,
                       user_note, is_transfer, transfer_locked,
                       is_income, income_source, income_locked
                FROM transactions
                WHERE user_id = ? AND account_id = ? AND provider_tx_id = ?
                """,
                (user_id, local_acc_id, tx.pending_transaction_id),
            ).fetchone()
            if pending_row:
                if int(pending_row["category_confidence"]) == 100:
                    cat_exists = conn.execute(
                        "SELECT 1 FROM categories WHERE id = ? AND user_id = ?",
                        (pending_row["category_id"], user_id),
                    ).fetchone()
                    if cat_exists:
                        cat_id = str(pending_row["category_id"])
                        confidence = 100
                        rejected_json = str(pending_row["rejected_category_ids"] or "[]")
                        last_reviewed_at = pending_row["last_reviewed_at"]
                if pending_row["user_note"]:
                    user_note = str(pending_row["user_note"])
                if int(pending_row["transfer_locked"]) == 1:
                    is_transfer_val = int(pending_row["is_transfer"])
                    transfer_locked_val = 1
                if int(pending_row["income_locked"]) == 1:
                    is_income_val = int(pending_row["is_income"])
                    income_source_val = str(pending_row["income_source"] or "")
                    income_locked_val = 1

        cur = conn.execute(
            """
            INSERT OR IGNORE INTO transactions (
                id, user_id, account_id, provider_tx_id, date, posted_date,
                merchant_name, raw_description, amount, payment_channel,
                bank_category_code, bank_category_label,
                category_id, category_confidence, rejected_category_ids, last_reviewed_at,
                user_note, is_pending, is_transfer, transfer_locked,
                is_income, income_source, income_locked
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"tx_{uuid.uuid4().hex[:12]}",
                user_id,
                local_acc_id,
                tx.provider_tx_id,
                tx.date,
                tx.posted_date,
                tx.merchant_name,
                tx.raw_description,
                round(tx.amount, 2),
                tx.payment_channel,
                tx.bank_category_code,
                tx.bank_category_label,
                cat_id,
                confidence,
                rejected_json,
                last_reviewed_at,
                user_note,
                1 if tx.is_pending else 0,
                is_transfer_val,
                transfer_locked_val,
                is_income_val,
                income_source_val,
                income_locked_val,
            ),
        )
        if cur.rowcount > 0:
            added_count += 1

    if local_acc_ids:
        acc_placeholders = ",".join("?" for _ in local_acc_ids)
        for tx in batch.modified:
            cur = conn.execute(
                f"""
                UPDATE transactions
                SET date = ?, posted_date = ?, raw_description = ?,
                    amount = ?, is_pending = ?,
                    bank_category_code = CASE WHEN ? != '' THEN ? ELSE bank_category_code END,
                    bank_category_label = CASE WHEN ? != '' THEN ? ELSE bank_category_label END
                WHERE user_id = ?
                  AND account_id IN ({acc_placeholders})
                  AND provider_tx_id = ?
                """,
                (
                    tx.date,
                    tx.posted_date,
                    tx.raw_description,
                    round(tx.amount, 2),
                    1 if tx.is_pending else 0,
                    tx.bank_category_code,
                    tx.bank_category_code,
                    tx.bank_category_label,
                    tx.bank_category_label,
                    user_id,
                    *local_acc_ids,
                    tx.provider_tx_id,
                ),
            )
            if cur.rowcount > 0:
                modified_count += 1

        for provider_tx_id in batch.removed_ids:
            cur = conn.execute(
                f"""
                DELETE FROM transactions
                WHERE user_id = ?
                  AND account_id IN ({acc_placeholders})
                  AND provider_tx_id = ?
                """,
                (user_id, *local_acc_ids, provider_tx_id),
            )
            if cur.rowcount > 0:
                removed_count += 1

    for provider_acc_id, new_balance in batch.updated_balances.items():
        local_acc_id = acc_map.get(provider_acc_id)
        if local_acc_id:
            conn.execute(
                "UPDATE accounts SET current_balance = ? WHERE id = ? AND user_id = ?",
                (round(new_balance, 2), local_acc_id, user_id),
            )

    # Rigid 1-to-1 transfer & same-card perk/refund pairing across all user accounts.
    reconcile_transfer_pairs(conn, user_id)
    # Auto-classify unpaired checking/savings income deposits (excluding all transfers).
    reconcile_income_labels(conn, user_id)

    synced_at = _utc_now_iso()
    conn.execute(
        """
        UPDATE institutions
        SET sync_cursor = ?, last_synced_at = ?, status = 'connected', error_message = ''
        WHERE id = ? AND user_id = ?
        """,
        (batch.next_cursor, synced_at, institution_id, user_id),
    )

    return SyncResult(
        institution_id=institution_id,
        institution_name=institution_name,
        added=added_count,
        modified=modified_count,
        removed=removed_count,
        synced_at=synced_at,
    )


def link_institution(
    conn: sqlite3.Connection,
    user_id: str,
    provider_institution_id: str,
    selected_account_ids: list[str],
    provider: BankSyncProvider | None = None,
) -> tuple[InstitutionOut, SyncResult]:
    """Link a mock bank institution for a user and run initial 6-month backfill."""
    prov = provider or get_mock_provider()
    inst_def = prov.get_institution(provider_institution_id)
    if not inst_def:
        raise ValueError(f"Unknown institution: {provider_institution_id}")

    existing = conn.execute(
        """
        SELECT id FROM institutions
        WHERE user_id = ? AND provider_institution_id = ? AND provider_type = ?
        """,
        (user_id, provider_institution_id, prov.provider_type),
    ).fetchone()
    if existing:
        raise FileExistsError(f"{inst_def.name} is already linked.")

    valid_accounts = [
        a for a in inst_def.accounts if a.provider_account_id in selected_account_ids
    ]
    if not valid_accounts:
        raise ValueError("Please select at least one valid account to link.")

    inst_id = f"inst_{uuid.uuid4().hex[:10]}"
    now = _utc_now_iso()

    conn.execute(
        """
        INSERT INTO institutions (
            id, user_id, provider_item_id, provider_institution_id, name,
            provider_type, provider_access_token, status, error_message,
            sync_cursor, last_synced_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, '', 'connected', '', NULL, NULL, ?)
        """,
        (
            inst_id,
            user_id,
            f"item_{uuid.uuid4().hex[:12]}",
            inst_def.provider_institution_id,
            inst_def.name,
            prov.provider_type,
            now,
        ),
    )

    for acc in valid_accounts:
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask,
                type, subtype, current_balance, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                f"acc_{uuid.uuid4().hex[:10]}",
                user_id,
                inst_id,
                acc.provider_account_id,
                acc.name,
                acc.mask,
                acc.type,
                acc.subtype,
                acc.current_balance,
            ),
        )

    sync_result = sync_institution(conn, inst_id, user_id=user_id, mock_provider=prov)
    institution_out = fetch_institution_out(conn, inst_id, user_id=user_id)
    assert institution_out is not None
    return institution_out, sync_result


def link_plaid_public_token(
    conn: sqlite3.Connection,
    user_id: str,
    public_token: str,
    fallback_institution_name: str = "",
    plaid_provider: PlaidLiveProvider | None = None,
) -> tuple[InstitutionOut, SyncResult]:
    """Exchange a Plaid public_token, persist the Item & accounts for this user, and run initial sync."""
    plaid = plaid_provider or get_plaid_provider()
    access_token, item_id = plaid.exchange_public_token(public_token)
    provider_inst_id, inst_name, accounts = plaid.get_item_accounts(
        access_token, fallback_institution_name=fallback_institution_name
    )

    if not accounts:
        raise ValueError(
            f"No checking or credit card accounts were returned by {inst_name}."
        )

    inst_id = f"inst_{uuid.uuid4().hex[:10]}"
    now = _utc_now_iso()

    conn.execute(
        """
        INSERT INTO institutions (
            id, user_id, provider_item_id, provider_institution_id, name,
            provider_type, provider_access_token, status, error_message,
            sync_cursor, last_synced_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, 'plaid', ?, 'connected', '', NULL, NULL, ?)
        """,
        (inst_id, user_id, item_id, provider_inst_id, inst_name, encrypt_secret(access_token), now),
    )

    for acc in accounts:
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask,
                type, subtype, current_balance, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                f"acc_{uuid.uuid4().hex[:10]}",
                user_id,
                inst_id,
                acc.provider_account_id,
                acc.name,
                acc.mask,
                acc.type,
                acc.subtype,
                acc.current_balance,
            ),
        )

    sync_result = sync_institution(conn, inst_id, user_id=user_id, plaid_provider=plaid)
    # Plaid prepares initial historical transactions asynchronously right after Link.
    if sync_result.added == 0 and plaid._external_client is None:
        for _ in range(3):
            time.sleep(2.0)
            sync_result = sync_institution(conn, inst_id, user_id=user_id, plaid_provider=plaid)
            if sync_result.added > 0:
                break

    institution_out = fetch_institution_out(conn, inst_id, user_id=user_id)
    assert institution_out is not None
    return institution_out, sync_result


def sync_institution(
    conn: sqlite3.Connection,
    institution_id: str,
    user_id: str,
    mock_provider: BankSyncProvider | None = None,
    plaid_provider: PlaidLiveProvider | None = None,
) -> SyncResult:
    inst = conn.execute(
        "SELECT * FROM institutions WHERE id = ? AND user_id = ?",
        (institution_id, user_id),
    ).fetchone()
    if not inst:
        raise KeyError(f"Institution not found: {institution_id}")

    acc_rows = conn.execute(
        """
        SELECT id, provider_account_id, type
        FROM accounts
        WHERE institution_id = ? AND user_id = ? AND is_active = 1
        """,
        (institution_id, user_id),
    ).fetchall()
    acc_map = {r["provider_account_id"]: r["id"] for r in acc_rows}
    acc_types = {r["provider_account_id"]: r["type"] for r in acc_rows}

    if inst["provider_type"] == "plaid":
        plaid = plaid_provider or get_plaid_provider()
        try:
            batch = plaid.sync_transactions_by_token(
                access_token=decrypt_secret(inst["provider_access_token"]),
                cursor=inst["sync_cursor"],
                account_types_by_provider_id=acc_types,
            )
        except PlaidAPIError as exc:
            if exc.error_code in ("ITEM_LOGIN_REQUIRED", "INVALID_ACCESS_TOKEN", "PENDING_EXPIRATION"):
                conn.execute(
                    "UPDATE institutions SET status = 'needs_reauth', error_message = ? WHERE id = ? AND user_id = ?",
                    (str(exc), institution_id, user_id),
                )
                conn.commit()
            raise
    else:
        prov = mock_provider or get_mock_provider()
        batch = prov.sync_transactions(
            provider_institution_id=inst["provider_institution_id"],
            selected_account_ids=list(acc_map.keys()),
            cursor=inst["sync_cursor"],
        )

    return _apply_sync_batch(
        conn=conn,
        user_id=user_id,
        institution_id=institution_id,
        institution_name=inst["name"],
        acc_map=acc_map,
        batch=batch,
    )


def unlink_institution_record(
    conn: sqlite3.Connection,
    institution_id: str,
    user_id: str,
    plaid_provider: PlaidLiveProvider | None = None,
) -> bool:
    inst = conn.execute(
        """
        SELECT id, provider_type, provider_access_token
        FROM institutions
        WHERE id = ? AND user_id = ?
        """,
        (institution_id, user_id),
    ).fetchone()
    if not inst:
        return False

    if inst["provider_type"] == "plaid" and inst["provider_access_token"]:
        plaid = plaid_provider or get_plaid_provider()
        try:
            plaid.remove_item(decrypt_secret(inst["provider_access_token"]))
        except PlaidAPIError:
            # Proceed with local cleanup even if Plaid already invalidated the Item.
            pass

    conn.execute(
        "DELETE FROM institutions WHERE id = ? AND user_id = ?",
        (institution_id, user_id),
    )
    # Clear any orphaned transfer halves whose partner belonged to the unlinked institution.
    reconcile_transfer_pairs(conn, user_id)
    reconcile_income_labels(conn, user_id)
    return True
