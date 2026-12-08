import time
from fastapi import APIRouter, HTTPException, Request, Response, status

from app.config import settings
from app.models import AuthLoginRequest, AuthStatusResponse
from app.security import (
    SESSION_COOKIE_NAME,
    create_session_token,
    get_client_ip,
    login_rate_limiter,
    should_set_secure_cookie,
    verify_credentials,
    verify_session_token,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _misconfigured_message() -> str:
    return (
        "An access token is required in production mode. "
        "Set SPENDING_ACCESS_TOKEN_HASH (or SPENDING_ACCESS_TOKEN) in your environment variables."
    )


@router.get("/status", response_model=AuthStatusResponse)
def get_auth_status(request: Request):
    mode = "password" if settings.auth_mode == "password" else "token"
    if settings.auth_misconfigured:
        return AuthStatusResponse(
            auth_enabled=True,
            authenticated=False,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=mode == "password" and bool(settings.auth_username.strip()),
            misconfigured=True,
            message=_misconfigured_message(),
        )

    if not settings.auth_enabled:
        return AuthStatusResponse(
            auth_enabled=False,
            authenticated=True,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=False,
            misconfigured=False,
        )

    session = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=session is not None,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        misconfigured=False,
        username=str(session.get("sub", "")) if session else "",
    )


@router.post("/login", response_model=AuthStatusResponse)
def login(payload: AuthLoginRequest, request: Request, response: Response):
    mode = "password" if settings.auth_mode == "password" else "token"
    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_misconfigured_message(),
        )

    if not settings.auth_enabled:
        return AuthStatusResponse(
            auth_enabled=False,
            authenticated=True,
            auth_mode=mode,  # type: ignore[arg-type]
            username_required=False,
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
        # Small constant delay slows automated guessing.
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
    session_token = create_session_token(user_label)
    max_age = max(1, settings.session_max_age_days) * 86400

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=should_set_secure_cookie(request),
        path="/",
    )

    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=True,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        username=user_label,
    )


@router.post("/logout", response_model=AuthStatusResponse)
def logout(request: Request, response: Response):
    mode = "password" if settings.auth_mode == "password" else "token"
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=should_set_secure_cookie(request),
    )
    return AuthStatusResponse(
        auth_enabled=settings.auth_enabled,
        authenticated=not settings.auth_enabled,
        auth_mode=mode,  # type: ignore[arg-type]
        username_required=mode == "password" and bool(settings.auth_username.strip()),
        misconfigured=settings.auth_misconfigured,
    )
