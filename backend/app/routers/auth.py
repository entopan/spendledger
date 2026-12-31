import time
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.config import settings
from app.database import get_db
from app.models import (
    AuthLoginRequest,
    AuthStatusResponse,
    AuthTouchResponse,
    OtpRequestPayload,
    OtpRequestResponse,
    OtpVerifyPayload,
    UserSummaryOut,
)
from app.security import (
    CurrentUser,
    SESSION_COOKIE_NAME,
    clear_session_cookie,
    create_session_token,
    create_user_session_token,
    format_idle_expired_message,
    generate_otp_code,
    get_client_ip,
    get_current_user,
    get_effective_idle_timeout_seconds,
    get_misconfigured_message,
    hash_otp_code,
    is_token_idle_expired,
    is_valid_email,
    login_rate_limiter,
    normalize_email,
    otp_request_email_cooldown_limiter,
    otp_request_email_hourly_limiter,
    otp_request_ip_limiter,
    resolve_authenticated_user,
    revoke_session_by_token,
    set_session_cookie,
    verify_credentials,
    verify_otp_code_hash,
)
from app.services.email_service import EmailDeliveryError, send_login_passcode

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _user_summary(user: CurrentUser | None) -> UserSummaryOut | None:
    if user is None:
        return None
    return UserSummaryOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,  # type: ignore[arg-type]
    )


@router.get("/status", response_model=AuthStatusResponse)
def get_auth_status(request: Request, response: Response):
    mode = settings.auth_mode
    idle_ttl = get_effective_idle_timeout_seconds()
    if settings.auth_misconfigured:
        return AuthStatusResponse(
            auth_enabled=True,
            authenticated=False,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=mode == "password" and bool(settings.auth_username.strip()),
            misconfigured=True,
            message=get_misconfigured_message(),
            console_otp_active=False,
            idle_timeout_seconds=idle_ttl,
            device_bound=True,
        )

    if not settings.auth_enabled:
        from app.security import _load_owner_user

        owner = _load_owner_user()
        return AuthStatusResponse(
            auth_enabled=False,
            authenticated=True,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=False,
            misconfigured=False,
            username=owner.email,
            user=_user_summary(owner),
            console_otp_active=settings.console_otp_allowed,
            idle_timeout_seconds=idle_ttl,
            device_bound=False,
        )

    user = resolve_authenticated_user(request)
    expired_msg = ""
    if user is None:
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if raw_cookie:
            clear_session_cookie(response, request)
            if is_token_idle_expired(raw_cookie):
                expired_msg = format_idle_expired_message(idle_ttl)

    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=user is not None,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        misconfigured=False,
        message=expired_msg,
        username=user.email if user else "",
        user=_user_summary(user),
        console_otp_active=settings.console_otp_allowed,
        idle_timeout_seconds=idle_ttl,
        device_bound=True,
    )


@router.post("/touch", response_model=AuthTouchResponse)
def touch_session(_current_user: CurrentUser = Depends(get_current_user)):
    """Keep an actively-used session alive; sliding cookie refresh happens in middleware."""
    return AuthTouchResponse(
        ok=True,
        idle_timeout_seconds=get_effective_idle_timeout_seconds(),
    )


@router.post("/request-code", response_model=OtpRequestResponse)
def request_login_code(payload: OtpRequestPayload, request: Request):
    if settings.auth_mode != "email_otp":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email passcode login is not enabled on this server.",
        )
    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=get_misconfigured_message(),
        )

    email = normalize_email(payload.email)
    if not is_valid_email(email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    client_ip = get_client_ip(request)
    cooldown = max(5, int(settings.otp_resend_cooldown_seconds))
    otp_request_email_cooldown_limiter.window_seconds = cooldown

    ip_ok, ip_retry = otp_request_ip_limiter.check_allowed(client_ip)
    if not ip_ok:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many passcode requests. Try again in {ip_retry} seconds.",
            headers={"Retry-After": str(ip_retry)},
        )

    cd_ok, cd_retry = otp_request_email_cooldown_limiter.check_allowed(email)
    if not cd_ok:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {cd_retry} seconds before requesting another code.",
            headers={"Retry-After": str(cd_retry)},
        )

    hr_ok, hr_retry = otp_request_email_hourly_limiter.check_allowed(email)
    if not hr_ok:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Hourly code limit reached. Try again in {hr_retry} seconds.",
            headers={"Retry-After": str(hr_retry)},
        )

    # Record request against rate limiters regardless of whether the email is registered
    # to prevent both email spam and user-enumeration timing/rate differences.
    otp_request_ip_limiter.record_event(client_ip)
    otp_request_email_cooldown_limiter.record_event(email)
    otp_request_email_hourly_limiter.record_event(email)

    ttl_minutes = max(1, int(settings.otp_ttl_minutes))
    now = _utc_now()
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(minutes=ttl_minutes)).isoformat()

    with get_db() as conn:
        user_row = conn.execute(
            "SELECT id, is_active FROM users WHERE email = ?", (email,)
        ).fetchone()
        if user_row and user_row["is_active"]:
            code = generate_otp_code()
            code_hash = hash_otp_code(email, code)

            # Invalidate any prior active passcodes for this email.
            conn.execute(
                "UPDATE email_passcodes SET used_at = ? WHERE email = ? AND used_at IS NULL",
                (now_iso, email),
            )
            conn.execute(
                """
                INSERT INTO email_passcodes (email, code_hash, expires_at, attempts, used_at, created_at, request_ip)
                VALUES (?, ?, ?, 0, NULL, ?, ?)
                """,
                (email, code_hash, expires_iso, now_iso, client_ip),
            )
            try:
                send_login_passcode(to_email=email, code=code, ttl_minutes=ttl_minutes)
            except EmailDeliveryError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=str(exc),
                ) from exc

    return OtpRequestResponse(
        sent=True,
        message="If this email is registered, a 6-digit login code has been sent.",
        cooldown_seconds=cooldown,
    )


@router.post("/verify-code", response_model=AuthStatusResponse)
def verify_login_code(payload: OtpVerifyPayload, request: Request, response: Response):
    if settings.auth_mode != "email_otp":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email passcode login is not enabled on this server.",
        )
    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=get_misconfigured_message(),
        )

    email = normalize_email(payload.email)
    digits = "".join(ch for ch in payload.code if ch.isdigit())
    if not is_valid_email(email) or len(digits) != 6:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login code.",
        )

    client_ip = get_client_ip(request)
    ip_key = f"ip:{client_ip}"
    email_key = f"email:{email}"

    for key in (ip_key, email_key):
        allowed, retry_after = login_rate_limiter.check_allowed(key)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed attempts. Try again in {retry_after} seconds.",
                headers={"Retry-After": str(retry_after)},
            )

    now = _utc_now()
    now_iso = now.isoformat()
    max_attempts = max(1, int(settings.otp_max_attempts))
    verified_user: CurrentUser | None = None
    verified_sv = 1

    with get_db() as conn:
        user_row = conn.execute(
            """
            SELECT id, email, display_name, role, is_active, session_version
            FROM users
            WHERE email = ?
            """,
            (email,),
        ).fetchone()
        otp_row = conn.execute(
            """
            SELECT id, code_hash, expires_at, attempts
            FROM email_passcodes
            WHERE email = ? AND used_at IS NULL
            ORDER BY id DESC
            LIMIT 1
            """,
            (email,),
        ).fetchone()

        is_expired = True
        if otp_row is not None:
            expires_at = datetime.fromisoformat(str(otp_row["expires_at"]))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            is_expired = expires_at <= now

        valid = False
        if (
            user_row
            and user_row["is_active"]
            and otp_row
            and not is_expired
            and int(otp_row["attempts"]) < max_attempts
            and verify_otp_code_hash(email, digits, str(otp_row["code_hash"]))
        ):
            valid = True

        if valid and user_row and otp_row:
            conn.execute(
                "UPDATE email_passcodes SET used_at = ? WHERE id = ?",
                (now_iso, otp_row["id"]),
            )
            conn.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?",
                (now_iso, user_row["id"]),
            )
            verified_user = CurrentUser(
                id=str(user_row["id"]),
                email=str(user_row["email"]),
                display_name=str(user_row["display_name"] or ""),
                role=str(user_row["role"]),
            )
            verified_sv = int(user_row["session_version"])
        elif otp_row is not None:
            next_attempts = int(otp_row["attempts"]) + 1
            if next_attempts >= max_attempts or is_expired:
                conn.execute(
                    "UPDATE email_passcodes SET attempts = ?, used_at = ? WHERE id = ?",
                    (next_attempts, now_iso, otp_row["id"]),
                )
            else:
                conn.execute(
                    "UPDATE email_passcodes SET attempts = ? WHERE id = ?",
                    (next_attempts, otp_row["id"]),
                )

    if verified_user is None:
        login_rate_limiter.record_failure(ip_key)
        login_rate_limiter.record_failure(email_key)
        time.sleep(0.25)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login code.",
        )

    login_rate_limiter.record_success(ip_key)
    login_rate_limiter.record_success(email_key)

    session_token, session_proof = create_user_session_token(
        user_id=verified_user.id,
        email=verified_user.email,
        role=verified_user.role,
        session_version=verified_sv,
        request=request,
    )
    set_session_cookie(response, request, session_token)

    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=True,
        auth_mode="email_otp",
        username_required=False,
        misconfigured=False,
        username=verified_user.email,
        user=_user_summary(verified_user),
        console_otp_active=settings.console_otp_allowed,
        idle_timeout_seconds=get_effective_idle_timeout_seconds(),
        device_bound=bool(session_proof),
        session_proof=session_proof,
    )


@router.post("/login", response_model=AuthStatusResponse)
def login(payload: AuthLoginRequest, request: Request, response: Response):
    mode = settings.auth_mode
    idle_ttl = get_effective_idle_timeout_seconds()
    if mode == "email_otp":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This server uses Email + Passcode login. Request a 6-digit login code instead.",
        )

    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=get_misconfigured_message(),
        )

    if not settings.auth_enabled:
        return AuthStatusResponse(
            auth_enabled=False,
            authenticated=True,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=False,
            idle_timeout_seconds=idle_ttl,
            device_bound=False,
        )

    client_ip = get_client_ip(request)
    allowed, retry_after = login_rate_limiter.check_allowed(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    if not verify_credentials(
        token=payload.token,
        username=payload.username,
        password=payload.password,
    ):
        login_rate_limiter.record_failure(client_ip)
        time.sleep(0.25)
        detail = (
            "Invalid access token."
            if mode == "token"
            else (
                "Invalid username or password."
                if settings.auth_username.strip()
                else "Invalid password."
            )
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)

    login_rate_limiter.record_success(client_ip)
    user_label = payload.username.strip() or settings.auth_username.strip() or "owner"
    session_token, session_proof = create_session_token(user_label, request=request)
    set_session_cookie(response, request, session_token)

    from app.security import _load_owner_user

    owner = _load_owner_user()
    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=True,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        username=user_label,
        user=_user_summary(owner),
        idle_timeout_seconds=idle_ttl,
        device_bound=bool(session_proof),
        session_proof=session_proof,
    )


@router.post("/logout", response_model=AuthStatusResponse)
def logout(request: Request, response: Response):
    mode = settings.auth_mode
    revoke_session_by_token(request.cookies.get(SESSION_COOKIE_NAME))
    clear_session_cookie(response, request)
    return AuthStatusResponse(
        auth_enabled=settings.auth_enabled,
        authenticated=not settings.auth_enabled,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        misconfigured=settings.auth_misconfigured,
        user=None,
        console_otp_active=settings.console_otp_allowed,
        idle_timeout_seconds=get_effective_idle_timeout_seconds(),
        device_bound=True,
    )
