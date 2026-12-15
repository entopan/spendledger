from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException

from app.config import settings
from app.database import get_db
from app.models import (
    AppConfigStatus,
    AvailableInstitution,
    InstitutionOut,
    LinkBankRequest,
    LinkBankResponse,
    MockAccountPreview,
    PlaidCompleteRequest,
    PlaidCompleteResponse,
    PlaidLinkTokenRequest,
    PlaidLinkTokenResponse,
    PlaidSandboxQuickLinkRequest,
    SyncResult,
)
from app.providers.plaid_live import PlaidAPIError
from app.security import CurrentUser, decrypt_secret, get_current_user
from app.services.sync_service import (
    fetch_institution_out,
    get_mock_provider,
    get_plaid_provider,
    link_institution,
    link_plaid_public_token,
    sync_institution,
    unlink_institution_record,
)

router = APIRouter(prefix="/api", tags=["accounts"])


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@router.get("/config/status", response_model=AppConfigStatus)
def get_config_status(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        if current_user.role == "admin":
            linked_plaid = conn.execute(
                "SELECT COUNT(*) AS cnt FROM institutions WHERE provider_type = 'plaid'"
            ).fetchone()["cnt"]
        else:
            linked_plaid = conn.execute(
                "SELECT COUNT(*) AS cnt FROM institutions WHERE provider_type = 'plaid' AND user_id = ?",
                (current_user.id,),
            ).fetchone()["cnt"]

    env_val = "production" if settings.plaid_env.lower() == "production" else "sandbox"
    mode_val = "plaid" if settings.active_provider_mode == "plaid" else "mock"
    return AppConfigStatus(
        provider_mode=mode_val,  # type: ignore[arg-type]
        plaid_configured=settings.plaid_configured,
        plaid_env=env_val,  # type: ignore[arg-type]
        linked_plaid_items=int(linked_plaid),
        trial_item_limit=10,
    )


@router.get("/providers/institutions", response_model=list[AvailableInstitution])
def list_provider_institutions(current_user: CurrentUser = Depends(get_current_user)):
    provider = get_mock_provider()
    with get_db() as conn:
        linked_ids = {
            r["provider_institution_id"]
            for r in conn.execute(
                """
                SELECT provider_institution_id
                FROM institutions
                WHERE user_id = ? AND provider_type = 'mock'
                """,
                (current_user.id,),
            ).fetchall()
        }

    return [
        AvailableInstitution(
            provider_institution_id=inst.provider_institution_id,
            name=inst.name,
            tagline=inst.tagline,
            accent_color=inst.accent_color,
            already_linked=inst.provider_institution_id in linked_ids,
            accounts=[
                MockAccountPreview(
                    provider_account_id=a.provider_account_id,
                    name=a.name,
                    mask=a.mask,
                    type=a.type,  # type: ignore[arg-type]
                    subtype=a.subtype,
                    current_balance=a.current_balance,
                )
                for a in inst.accounts
            ],
        )
        for inst in provider.list_available_institutions()
    ]


@router.get("/accounts", response_model=list[InstitutionOut])
def list_linked_accounts(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        inst_rows = conn.execute(
            "SELECT id FROM institutions WHERE user_id = ? ORDER BY created_at ASC",
            (current_user.id,),
        ).fetchall()
        results: list[InstitutionOut] = []
        for row in inst_rows:
            item = fetch_institution_out(conn, row["id"], user_id=current_user.id)
            if item:
                results.append(item)
        return results


@router.post("/accounts/link", response_model=LinkBankResponse, status_code=201)
def link_mock_bank_account(
    payload: LinkBankRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            institution, sync = link_institution(
                conn,
                user_id=current_user.id,
                provider_institution_id=payload.provider_institution_id,
                selected_account_ids=payload.selected_account_ids,
            )
            return LinkBankResponse(institution=institution, sync=sync)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Plaid Hosted Link Endpoints ---


@router.get("/plaid/pending-session", response_model=PlaidLinkTokenResponse | None)
def get_pending_plaid_session(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT * FROM pending_link_sessions
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (current_user.id,),
        ).fetchone()
    if not row:
        return None
    return PlaidLinkTokenResponse(
        link_token=row["link_token"],
        hosted_link_url=row["hosted_link_url"],
        mode=row["mode"],
        institution_id=row["institution_id"],
    )


@router.post("/plaid/link-token", response_model=PlaidLinkTokenResponse)
def create_plaid_link_token(
    payload: PlaidLinkTokenRequest | None = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    plaid = get_plaid_provider()
    access_token: str | None = None
    mode = "new"
    target_inst_id = payload.institution_id if payload else None

    with get_db() as conn:
        if target_inst_id:
            inst = conn.execute(
                """
                SELECT id, provider_type, provider_access_token
                FROM institutions
                WHERE id = ? AND user_id = ?
                """,
                (target_inst_id, current_user.id),
            ).fetchone()
            if not inst or inst["provider_type"] != "plaid":
                raise HTTPException(status_code=404, detail="Plaid institution not found.")
            access_token = decrypt_secret(inst["provider_access_token"])
            mode = "update"

        try:
            res = plaid.create_hosted_link_token(
                client_user_id=f"spendledger-{current_user.id}",
                access_token=access_token,
            )
        except PlaidAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        conn.execute(
            """
            INSERT OR REPLACE INTO pending_link_sessions (
                link_token, user_id, hosted_link_url, mode, institution_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                res["link_token"],
                current_user.id,
                res["hosted_link_url"],
                mode,
                target_inst_id,
                _utc_now_iso(),
            ),
        )

    return PlaidLinkTokenResponse(
        link_token=res["link_token"],
        hosted_link_url=res["hosted_link_url"],
        expiration=res.get("expiration"),
        mode=mode,  # type: ignore[arg-type]
        institution_id=target_inst_id,
    )


@router.post("/plaid/complete", response_model=PlaidCompleteResponse)
def complete_plaid_link_session(
    payload: PlaidCompleteRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    plaid = get_plaid_provider()
    with get_db() as conn:
        other_owner = conn.execute(
            "SELECT user_id FROM pending_link_sessions WHERE link_token = ? AND user_id != ?",
            (payload.link_token, current_user.id),
        ).fetchone()
        if other_owner:
            raise HTTPException(status_code=404, detail="Plaid link session not found.")

        session_row = conn.execute(
            "SELECT * FROM pending_link_sessions WHERE link_token = ? AND user_id = ?",
            (payload.link_token, current_user.id),
        ).fetchone()
        mode = session_row["mode"] if session_row else "new"
        target_inst_id = session_row["institution_id"] if session_row else None

        try:
            status = plaid.get_link_session_status(payload.link_token)
        except PlaidAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if status.state == "pending":
            return PlaidCompleteResponse(
                status="pending",
                message="Waiting for you to finish signing in on Plaid Hosted Link…",
            )

        if status.state == "exited":
            conn.execute(
                "DELETE FROM pending_link_sessions WHERE link_token = ? AND user_id = ?",
                (payload.link_token, current_user.id),
            )
            return PlaidCompleteResponse(
                status="exited",
                message=status.exit_message or "Plaid Link session was canceled.",
            )

        # Completed!
        conn.execute(
            "DELETE FROM pending_link_sessions WHERE link_token = ? AND user_id = ?",
            (payload.link_token, current_user.id),
        )

        if mode == "update" and target_inst_id:
            conn.execute(
                """
                UPDATE institutions
                SET status = 'connected', error_message = ''
                WHERE id = ? AND user_id = ?
                """,
                (target_inst_id, current_user.id),
            )
            try:
                sync_res = sync_institution(
                    conn, target_inst_id, user_id=current_user.id, plaid_provider=plaid
                )
            except PlaidAPIError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            inst_out = fetch_institution_out(conn, target_inst_id, user_id=current_user.id)
            return PlaidCompleteResponse(
                status="updated",
                message=f"Reconnected {sync_res.institution_name} cleanly.",
                institution=inst_out,
                sync=sync_res,
            )

        if not status.public_tokens:
            return PlaidCompleteResponse(
                status="exited",
                message="No bank connection was completed in this session.",
            )

        try:
            inst_out, sync_res = link_plaid_public_token(
                conn,
                user_id=current_user.id,
                public_token=status.public_tokens[0],
                fallback_institution_name=status.institution_name,
                plaid_provider=plaid,
            )
        except PlaidAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return PlaidCompleteResponse(
            status="linked",
            message=f"Connected {inst_out.name} via Plaid.",
            institution=inst_out,
            sync=sync_res,
        )


@router.post("/plaid/sandbox-quick-link", response_model=LinkBankResponse, status_code=201)
def sandbox_quick_link(
    payload: PlaidSandboxQuickLinkRequest | None = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Sandbox-only shortcut to link a Plaid Sandbox test bank without browser sign-in."""
    plaid = get_plaid_provider()
    inst_id = payload.institution_id if payload else "ins_109508"
    with get_db() as conn:
        try:
            public_token = plaid.create_sandbox_public_token(institution_id=inst_id)
            inst_out, sync_res = link_plaid_public_token(
                conn,
                user_id=current_user.id,
                public_token=public_token,
                plaid_provider=plaid,
            )
            return LinkBankResponse(institution=inst_out, sync=sync_res)
        except PlaidAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/accounts/{institution_id}/sync", response_model=SyncResult)
def sync_single_institution(
    institution_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        try:
            return sync_institution(conn, institution_id, user_id=current_user.id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PlaidAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/sync", response_model=list[SyncResult])
def sync_all_institutions(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id FROM institutions WHERE user_id = ? ORDER BY created_at ASC",
            (current_user.id,),
        ).fetchall()
        results: list[SyncResult] = []
        for r in rows:
            try:
                results.append(sync_institution(conn, r["id"], user_id=current_user.id))
            except PlaidAPIError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return results


@router.delete("/accounts/{institution_id}", status_code=204)
def unlink_institution(
    institution_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        removed = unlink_institution_record(conn, institution_id, user_id=current_user.id)
        if not removed:
            raise HTTPException(status_code=404, detail="Institution not found.")
