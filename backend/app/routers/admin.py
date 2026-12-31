"""Admin-only user allowlist management endpoints."""

import sqlite3
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db, seed_default_categories_for_user
from app.models import AdminUserCreate, AdminUserOut, AdminUserUpdate
from app.security import (
    CurrentUser,
    is_valid_email,
    normalize_email,
    require_admin,
    revoke_all_user_sessions,
)

router = APIRouter(
    prefix="/api/admin/users",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _fetch_admin_user(conn: sqlite3.Connection, user_id: str) -> AdminUserOut | None:
    row = conn.execute(
        """
        SELECT
            u.id,
            u.email,
            u.display_name,
            u.role,
            u.is_active,
            u.created_at,
            u.last_login_at,
            (SELECT COUNT(*) FROM institutions i WHERE i.user_id = u.id) AS institution_count,
            (SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.id AND t.is_transfer = 0) AS transaction_count
        FROM users u
        WHERE u.id = ?
        """,
        (user_id,),
    ).fetchone()
    if not row:
        return None
    return AdminUserOut(
        id=str(row["id"]),
        email=str(row["email"]),
        display_name=str(row["display_name"] or ""),
        role=str(row["role"]),  # type: ignore[arg-type]
        is_active=bool(row["is_active"]),
        created_at=str(row["created_at"]),
        last_login_at=row["last_login_at"],
        institution_count=int(row["institution_count"]),
        transaction_count=int(row["transaction_count"]),
    )


@router.get("", response_model=list[AdminUserOut])
def list_registered_users():
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT
                u.id,
                u.email,
                u.display_name,
                u.role,
                u.is_active,
                u.created_at,
                u.last_login_at,
                (SELECT COUNT(*) FROM institutions i WHERE i.user_id = u.id) AS institution_count,
                (SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.id AND t.is_transfer = 0) AS transaction_count
            FROM users u
            ORDER BY CASE u.role WHEN 'admin' THEN 0 ELSE 1 END, u.created_at ASC
            """
        ).fetchall()

    return [
        AdminUserOut(
            id=str(r["id"]),
            email=str(r["email"]),
            display_name=str(r["display_name"] or ""),
            role=str(r["role"]),  # type: ignore[arg-type]
            is_active=bool(r["is_active"]),
            created_at=str(r["created_at"]),
            last_login_at=r["last_login_at"],
            institution_count=int(r["institution_count"]),
            transaction_count=int(r["transaction_count"]),
        )
        for r in rows
    ]


@router.post("", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
def register_user(payload: AdminUserCreate):
    email = normalize_email(payload.email)
    if not is_valid_email(email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    user_id = f"usr_{uuid.uuid4().hex[:10]}"
    display_name = payload.display_name.strip() or email.split("@", 1)[0]
    now = _utc_now_iso()

    with get_db() as conn:
        try:
            conn.execute(
                """
                INSERT INTO users (
                    id, email, display_name, role, is_active, session_version, created_at, last_login_at
                )
                VALUES (?, ?, ?, ?, 1, 1, ?, NULL)
                """,
                (user_id, email, display_name, payload.role, now),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{email} is already registered.",
            ) from exc

        seed_default_categories_for_user(conn, user_id)
        created = _fetch_admin_user(conn, user_id)

    assert created is not None
    return created


@router.patch("/{user_id}", response_model=AdminUserOut)
def update_registered_user(
    user_id: str,
    payload: AdminUserUpdate,
    current_user: CurrentUser = Depends(require_admin),
):
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, email, display_name, role, is_active, session_version FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="User not found.")

        if user_id == current_user.id:
            if payload.is_active is False:
                raise HTTPException(
                    status_code=400, detail="You cannot disable your own admin account."
                )
            if payload.role == "member":
                raise HTTPException(
                    status_code=400, detail="You cannot remove admin privileges from yourself."
                )

        updates: list[str] = []
        params: list[object] = []

        if payload.display_name is not None:
            updates.append("display_name = ?")
            params.append(payload.display_name.strip())
        if payload.role is not None:
            updates.append("role = ?")
            params.append(payload.role)
        if payload.is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if payload.is_active else 0)
            if not payload.is_active:
                # Immediately invalidate active sessions & unused OTPs when disabling a user.
                updates.append("session_version = session_version + 1")
                conn.execute(
                    "UPDATE email_passcodes SET used_at = ? WHERE email = ? AND used_at IS NULL",
                    (_utc_now_iso(), existing["email"]),
                )
                revoke_all_user_sessions(conn, user_id)
        if payload.revoke_sessions and payload.is_active is not False:
            updates.append("session_version = session_version + 1")
            revoke_all_user_sessions(conn, user_id)

        if updates:
            conn.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                [*params, user_id],
            )

        updated = _fetch_admin_user(conn, user_id)

    assert updated is not None
    return updated


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_registered_user(
    user_id: str,
    current_user: CurrentUser = Depends(require_admin),
):
    if user_id == current_user.id:
        raise HTTPException(
            status_code=400, detail="You cannot delete your own admin account."
        )

    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="User not found.")

        # Clean up any active Plaid Items before cascading user deletion.
        from app.services.sync_service import unlink_institution_record

        inst_rows = conn.execute(
            "SELECT id FROM institutions WHERE user_id = ?", (user_id,)
        ).fetchall()
        for inst in inst_rows:
            unlink_institution_record(conn, str(inst["id"]), user_id=user_id)

        conn.execute("DELETE FROM email_passcodes WHERE email = ?", (existing["email"],))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
