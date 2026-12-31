"""Multi-user email OTP & session authentication, rate limiting, and at-rest secret encryption."""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response, status

from app.config import settings
from app.database import DEFAULT_OWNER_EMAIL, OWNER_USER_ID, get_db

SESSION_COOKIE_NAME = "spendledger_session"
ENCRYPTED_PREFIX = "enc:v1:"

SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


@dataclass(frozen=True)
class CurrentUser:
    id: str
    email: str
    display_name: str
    role: str  # "admin" | "member"


def normalize_email(raw: str) -> str:
    return raw.strip().lower()


def is_valid_email(raw: str) -> bool:
    email = normalize_email(raw)
    return bool(email and len(email) <= 254 and EMAIL_REGEX.match(email))


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def hash_password(plaintext: str) -> str:
    """Hash a password with scrypt using a random 16-byte salt."""
    if not plaintext:
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        plaintext.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verify_scrypt_hash(plaintext: str, encoded: str) -> bool:
    """Verify plaintext against a `scrypt$n$r$p$salt$hash` string in constant time."""
    try:
        parts = encoded.strip().split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        if n < 1024 or n > 2**20 or r < 1 or r > 64 or p < 1 or p > 16:
            return False
        salt = _b64url_decode(parts[4])
        expected_dk = _b64url_decode(parts[5])
        maxmem = max(SCRYPT_MAXMEM, 256 * r * n)
        actual_dk = hashlib.scrypt(
            plaintext.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=maxmem,
            dklen=len(expected_dk),
        )
        return hmac.compare_digest(actual_dk, expected_dk)
    except Exception:
        return False


def generate_access_token() -> str:
    """Generate a high-entropy SpendLedger access token (`sl_...`)."""
    return f"sl_{secrets.token_urlsafe(32)}"


def generate_otp_code() -> str:
    """Generate a cryptographically random 6-digit numeric login passcode."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _timing_safe_eq(a: str, b: str) -> bool:
    da = hashlib.sha256(a.encode("utf-8")).digest()
    db = hashlib.sha256(b.encode("utf-8")).digest()
    return hmac.compare_digest(da, db)


def verify_credentials(token: str = "", username: str = "", password: str = "") -> bool:
    """Validate legacy access token or user/password credentials in constant time."""
    supplied_secret = (token or password).strip()
    if not supplied_secret:
        return False

    # 1. Access token mode
    if settings.access_token_hash.strip():
        return verify_scrypt_hash(supplied_secret, settings.access_token_hash)
    if settings.access_token.strip():
        return _timing_safe_eq(supplied_secret, settings.access_token.strip())

    # 2. Password mode
    pw_ok = False
    if settings.auth_password_hash.strip():
        pw_ok = verify_scrypt_hash(supplied_secret, settings.auth_password_hash)
    elif settings.auth_password.strip():
        pw_ok = _timing_safe_eq(supplied_secret, settings.auth_password.strip())

    expected_user = settings.auth_username.strip().lower()
    if expected_user:
        user_ok = hmac.compare_digest(username.strip().lower(), expected_user)
    else:
        user_ok = True

    return pw_ok and user_ok


def credential_fingerprint() -> str:
    """Short fingerprint of active legacy credentials so rotating tokens invalidates old cookies."""
    material = "|".join(
        [
            settings.access_token_hash.strip(),
            settings.access_token.strip(),
            settings.auth_username.strip().lower(),
            settings.auth_password_hash.strip(),
            settings.auth_password.strip(),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _load_or_create_fallback_secrets() -> dict[str, str]:
    """Persist fallback secrets alongside the SQLite DB when env vars are omitted."""
    secrets_path = Path(settings.db_path).resolve().parent / ".app_secrets.json"
    secrets_path.parent.mkdir(parents=True, exist_ok=True)
    if secrets_path.exists():
        try:
            data = json.loads(secrets_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("session_secret") and data.get("encryption_key"):
                return {
                    "session_secret": str(data["session_secret"]),
                    "encryption_key": str(data["encryption_key"]),
                }
        except Exception:
            pass

    generated = {
        "session_secret": secrets.token_urlsafe(48),
        "encryption_key": Fernet.generate_key().decode("ascii"),
    }
    secrets_path.write_text(json.dumps(generated, indent=2), encoding="utf-8")
    try:
        os.chmod(secrets_path, 0o600)
    except OSError:
        pass
    return generated


def get_session_secret() -> bytes:
    raw = settings.session_secret.strip()
    if not raw:
        raw = _load_or_create_fallback_secrets()["session_secret"]
    return hashlib.sha256(raw.encode("utf-8")).digest()


def hash_otp_code(email: str, code: str) -> str:
    """Return an HMAC-SHA256 hex digest of a login passcode bound to its email."""
    normalized = normalize_email(email)
    msg = f"otp:v1:{normalized}:{code.strip()}".encode("utf-8")
    return hmac.new(get_session_secret(), msg, hashlib.sha256).hexdigest()


def verify_otp_code_hash(email: str, code: str, expected_hash: str) -> bool:
    """Constant-time verification of a 6-digit OTP against its stored digest."""
    actual = hash_otp_code(email, code)
    return hmac.compare_digest(actual, expected_hash)


def get_fernet() -> Fernet:
    raw = settings.encryption_key.strip()
    if not raw:
        raw = _load_or_create_fallback_secrets()["encryption_key"]
    try:
        return Fernet(raw.encode("ascii"))
    except Exception:
        derived = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
        return Fernet(derived)


def encrypt_secret(plaintext: str) -> str:
    """Encrypt sensitive values (such as Plaid access_tokens) before writing to SQLite."""
    if not plaintext:
        return ""
    if plaintext.startswith(ENCRYPTED_PREFIX):
        return plaintext
    token = get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{ENCRYPTED_PREFIX}{token}"


def decrypt_secret(stored: str) -> str:
    """Decrypt encrypted SQLite values; passes through legacy plaintext values cleanly."""
    if not stored:
        return ""
    if not stored.startswith(ENCRYPTED_PREFIX):
        return stored
    cipher = stored[len(ENCRYPTED_PREFIX) :]
    try:
        return get_fernet().decrypt(cipher.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError(
            "Unable to decrypt stored bank access token. Ensure SPENDING_ENCRYPTION_KEY matches the key used when linking."
        ) from exc


BACKGROUND_REQUEST_HEADER = "x-spendledger-background"
DEVICE_ID_HEADER = "x-spendledger-device-id"
SESSION_PROOF_HEADER = "x-spendledger-session-proof"

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._\-:]{8,128}$")
_SESSION_PROOF_RE = re.compile(r"^[A-Za-z0-9._\-]{16,256}$")


def get_effective_idle_timeout_seconds() -> int:
    """Return configured session inactivity timeout in seconds (0 disables idle expiration)."""
    return max(0, int(settings.session_idle_timeout_seconds))


def format_idle_timeout_label(seconds: int | None = None) -> str:
    ttl = get_effective_idle_timeout_seconds() if seconds is None else max(0, int(seconds))
    if ttl >= 60 and ttl % 60 == 0:
        mins = ttl // 60
        return f"{mins} minute" if mins == 1 else f"{mins} minutes"
    return f"{ttl} second" if ttl == 1 else f"{ttl} seconds"


def format_idle_expired_message(seconds: int | None = None) -> str:
    return f"Signed out after {format_idle_timeout_label(seconds)} of inactivity. Please sign in again."


def is_background_request(request: Request) -> bool:
    """Return True when the client marks a request as passive/background so it won't extend idle TTL."""
    val = request.headers.get(BACKGROUND_REQUEST_HEADER, "").strip().lower()
    return val in ("1", "true", "yes")


def get_request_device_id(request: Request | None) -> str:
    """Extract and validate the persistent per-device identifier header sent by the browser client."""
    if request is None:
        return ""
    raw = request.headers.get(DEVICE_ID_HEADER, "").strip()
    return raw if _DEVICE_ID_RE.match(raw) else ""


def get_request_session_proof(request: Request | None) -> str:
    """Extract and validate the ephemeral per-app-window proof header stored only in sessionStorage."""
    if request is None:
        return ""
    raw = request.headers.get(SESSION_PROOF_HEADER, "").strip()
    return raw if _SESSION_PROOF_RE.match(raw) else ""


def parse_device_label(request: Request | None) -> str:
    """Derive a concise human-readable device label from User-Agent (e.g. 'iPhone · Safari')."""
    if request is None:
        return "API Client"
    ua = request.headers.get("user-agent", "").lower()
    if not ua:
        return "Browser"

    if "iphone" in ua:
        os_name = "iPhone"
    elif "ipad" in ua:
        os_name = "iPad"
    elif "android" in ua:
        os_name = "Android"
    elif "mac os x" in ua or "macintosh" in ua:
        os_name = "Mac"
    elif "windows" in ua:
        os_name = "Windows"
    elif "linux" in ua:
        os_name = "Linux"
    else:
        os_name = "Device"

    if "edg/" in ua or "edgios" in ua:
        browser = "Edge"
    elif "firefox" in ua or "fxios" in ua:
        browser = "Firefox"
    elif "chrome" in ua or "crios" in ua:
        browser = "Chrome"
    elif "safari" in ua:
        browser = "Safari"
    else:
        browser = "Browser"

    return f"{os_name} · {browser}"


def compute_device_binding_hash(device_id: str, session_proof: str) -> str:
    """Compute a keyed HMAC binding hash tying a server session to (device_id, ephemeral session_proof)."""
    msg = f"device-bind:v1:{device_id}:{session_proof}".encode("utf-8")
    return hmac.new(get_session_secret(), msg, hashlib.sha256).hexdigest()


def _device_id_tag(device_id: str) -> str:
    return hashlib.sha256(device_id.encode("utf-8")).hexdigest()[:16]


def _utc_iso_from_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat()


def _sign_payload(payload: dict) -> str:
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def _decode_signed_payload_unexpired_unchecked(token: str | None) -> dict | None:
    """Verify HMAC signature and JSON shape without checking expiry (used for logout revocation)."""
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(actual_sig, expected_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _decode_signed_payload_raw(token: str | None) -> dict | None:
    """Verify HMAC signature and absolute expiry (exp), without checking inactivity timeout."""
    payload = _decode_signed_payload_unexpired_unchecked(token)
    if not payload:
        return None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return None
    return payload


def _is_payload_idle_expired(payload: dict, now: int | None = None) -> bool:
    idle_ttl = get_effective_idle_timeout_seconds()
    if idle_ttl <= 0:
        return False
    current_ts = int(time.time()) if now is None else now
    last_activity = int(payload.get("la") or payload.get("iat") or 0)
    return (current_ts - last_activity) > idle_ttl


def _decode_signed_payload(token: str | None) -> dict | None:
    payload = _decode_signed_payload_raw(token)
    if not payload:
        return None
    if _is_payload_idle_expired(payload):
        return None
    return payload


def is_token_idle_expired(token: str | None) -> bool:
    """Return True when a signed, otherwise unexpired token has exceeded the optional inactivity TTL."""
    payload = _decode_signed_payload_raw(token)
    if not payload:
        return False
    return _is_payload_idle_expired(payload)


def refresh_session_token(token: str | None) -> str | None:
    """Slide the last-activity timestamp (`la`) forward on a valid, non-expired token without extending `exp`."""
    payload = _decode_signed_payload(token)
    if not payload:
        return None
    updated = dict(payload)
    updated["la"] = int(time.time())
    return _sign_payload(updated)


def _persist_user_session(
    *,
    user_id: str,
    session_version: int,
    now_ts: int,
    exp_ts: int,
    request: Request | None,
) -> tuple[str, str, str]:
    """Create a tracked server-side session row, optionally cryptographically bound to the caller's device."""
    session_id = f"ses_{secrets.token_urlsafe(18)}"
    device_id = get_request_device_id(request)
    if device_id:
        session_proof = secrets.token_urlsafe(32)
        binding_hash = compute_device_binding_hash(device_id, session_proof)
    else:
        session_proof = ""
        binding_hash = ""

    now_iso = _utc_iso_from_ts(now_ts)
    exp_iso = _utc_iso_from_ts(exp_ts)
    prune_cutoff = _utc_iso_from_ts(now_ts - 7 * 86400)
    device_label = parse_device_label(request)
    ip_addr = get_client_ip(request) if request is not None else ""

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO user_sessions (
                id, user_id, device_id, device_label, binding_hash,
                session_version, ip_address, created_at, last_seen_at, expires_at, revoked_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                session_id,
                user_id,
                device_id,
                device_label,
                binding_hash,
                int(session_version),
                ip_addr,
                now_iso,
                now_iso,
                exp_iso,
            ),
        )
        conn.execute(
            """
            DELETE FROM user_sessions
            WHERE user_id = ?
              AND (expires_at <= ? OR (revoked_at IS NOT NULL AND revoked_at <= ?))
            """,
            (user_id, now_iso, prune_cutoff),
        )

    return session_id, device_id, session_proof


def _verify_tracked_session(
    payload: dict,
    expected_user_id: str,
    request: Request | None,
) -> bool:
    """Verify server-side session row is active, unexpired, and matches device + ephemeral window proof."""
    sid = str(payload.get("sid") or "").strip()
    if not sid:
        return False

    now_ts = int(time.time())
    now_iso = _utc_iso_from_ts(now_ts)

    with get_db() as conn:
        row = conn.execute(
            """
            SELECT id, user_id, device_id, binding_hash, last_seen_at, expires_at, revoked_at
            FROM user_sessions
            WHERE id = ?
            """,
            (sid,),
        ).fetchone()
        if not row:
            return False
        if str(row["user_id"]) != expected_user_id:
            return False
        if row["revoked_at"] is not None:
            return False
        if str(row["expires_at"]) <= now_iso:
            return False

        binding_hash = str(row["binding_hash"] or "")
        if binding_hash:
            if request is None:
                return False
            req_device_id = get_request_device_id(request)
            req_proof = get_request_session_proof(request)
            if not req_device_id or not req_proof:
                return False
            stored_device_id = str(row["device_id"] or "")
            if not stored_device_id or not hmac.compare_digest(req_device_id, stored_device_id):
                return False
            token_did = str(payload.get("did") or "")
            if token_did and not hmac.compare_digest(token_did, _device_id_tag(req_device_id)):
                return False
            expected_hash = compute_device_binding_hash(req_device_id, req_proof)
            if not hmac.compare_digest(expected_hash, binding_hash):
                return False

        # Throttle last_seen_at updates to at most once per minute per session.
        last_seen_str = str(row["last_seen_at"] or "")
        should_touch = True
        if last_seen_str:
            try:
                last_dt = datetime.fromisoformat(last_seen_str)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                should_touch = (now_ts - int(last_dt.timestamp())) >= 60
            except ValueError:
                should_touch = True
        if should_touch:
            conn.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE id = ?",
                (now_iso, sid),
            )

    return True


def revoke_session_by_token(token: str | None) -> None:
    """Revoke the server-side user_sessions row referenced by a session cookie token."""
    payload = _decode_signed_payload_unexpired_unchecked(token)
    if not payload:
        return
    sid = str(payload.get("sid") or "").strip()
    if not sid:
        return
    now_iso = _utc_iso_from_ts(int(time.time()))
    with get_db() as conn:
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (now_iso, sid),
        )


def revoke_all_user_sessions(conn, user_id: str) -> None:
    """Revoke all active device sessions for a user inside an open DB transaction."""
    now_iso = _utc_iso_from_ts(int(time.time()))
    conn.execute(
        "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (now_iso, user_id),
    )


def create_user_session_token(
    user_id: str,
    email: str,
    role: str,
    session_version: int,
    request: Request | None = None,
) -> tuple[str, str]:
    """Create a device-bound per-user session cookie token and ephemeral window proof."""
    now = int(time.time())
    max_age = max(1, settings.session_max_age_days) * 86400
    exp = now + max_age
    session_id, device_id, session_proof = _persist_user_session(
        user_id=user_id,
        session_version=session_version,
        now_ts=now,
        exp_ts=exp,
        request=request,
    )
    payload: dict[str, object] = {
        "v": 2,
        "sid": session_id,
        "uid": user_id,
        "email": normalize_email(email),
        "role": role,
        "sv": int(session_version),
        "iat": now,
        "la": now,
        "exp": exp,
    }
    if device_id:
        payload["did"] = _device_id_tag(device_id)
    return _sign_payload(payload), session_proof


def verify_user_session_token(
    token: str | None,
    request: Request | None = None,
) -> CurrentUser | None:
    """Verify a v2 user session token against HMAC, expiry, user status/version, and device binding."""
    payload = _decode_signed_payload(token)
    if not payload or payload.get("v") != 2:
        return None

    uid = str(payload.get("uid") or "").strip()
    if not uid:
        return None

    with get_db() as conn:
        row = conn.execute(
            """
            SELECT id, email, display_name, role, is_active, session_version
            FROM users
            WHERE id = ?
            """,
            (uid,),
        ).fetchone()

    if not row or not row["is_active"]:
        return None
    if int(row["session_version"]) != int(payload.get("sv", -1)):
        return None

    if not _verify_tracked_session(payload, uid, request):
        return None

    return CurrentUser(
        id=str(row["id"]),
        email=str(row["email"]),
        display_name=str(row["display_name"] or ""),
        role=str(row["role"]),
    )


def create_session_token(
    username: str,
    request: Request | None = None,
) -> tuple[str, str]:
    """Create a device-bound legacy single-user session token and ephemeral window proof."""
    now = int(time.time())
    max_age = max(1, settings.session_max_age_days) * 86400
    exp = now + max_age
    owner = _load_owner_user()
    session_id, device_id, session_proof = _persist_user_session(
        user_id=owner.id,
        session_version=1,
        now_ts=now,
        exp_ts=exp,
        request=request,
    )
    payload: dict[str, object] = {
        "v": 1,
        "sid": session_id,
        "sub": username or settings.auth_username.strip() or "owner",
        "iat": now,
        "la": now,
        "exp": exp,
        "fp": credential_fingerprint(),
    }
    if device_id:
        payload["did"] = _device_id_tag(device_id)
    return _sign_payload(payload), session_proof


def verify_session_token(
    token: str | None,
    request: Request | None = None,
) -> dict | None:
    """Return decoded legacy session payload if valid, unexpired, matching credentials, and device-bound."""
    payload = _decode_signed_payload(token)
    if not payload or payload.get("v") == 2:
        return None
    if not hmac.compare_digest(str(payload.get("fp", "")), credential_fingerprint()):
        return None
    owner = _load_owner_user()
    if not _verify_tracked_session(payload, owner.id, request):
        return None
    return payload


def should_set_secure_cookie(request: Request) -> bool:
    mode = settings.cookie_secure.strip().lower()
    if mode == "true":
        return True
    if mode == "false":
        return False
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return forwarded_proto == "https" or request.url.scheme == "https"


def set_session_cookie(response: Response, request: Request, session_token: str) -> None:
    """Set the HttpOnly session cookie.

    By default (`session_cookie_persistent=False`, `session_idle_timeout_seconds=0`), emits a
    browser session-only cookie (no Max-Age/Expires) so the login stays active on the bound device
    until the browser/app is closed or the device reboots.
    """
    idle_ttl = get_effective_idle_timeout_seconds()
    cookie_max_age: int | None = None
    if idle_ttl > 0 or settings.session_cookie_persistent:
        abs_max_age = max(1, settings.session_max_age_days) * 86400
        payload = _decode_signed_payload_raw(session_token)
        if payload and payload.get("exp"):
            remaining_abs = max(1, int(payload["exp"]) - int(time.time()))
        else:
            remaining_abs = abs_max_age
        cookie_max_age = min(remaining_abs, idle_ttl) if idle_ttl > 0 else remaining_abs

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        max_age=cookie_max_age,
        httponly=True,
        samesite="lax",
        secure=should_set_secure_cookie(request),
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    """Clear the HttpOnly session cookie cleanly."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=should_set_secure_cookie(request),
    )


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter keyed by arbitrary string (IP or email)."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 900) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._events[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check_allowed(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        bucket = self._prune(key, now)
        if len(bucket) >= self.max_attempts:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
            return False, retry_after
        return True, 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        bucket = self._prune(key, now)
        bucket.append(now)

    def record_event(self, key: str) -> None:
        self.record_failure(key)

    def record_success(self, key: str) -> None:
        self._events.pop(key, None)

    def reset(self) -> None:
        self._events.clear()


# Backward-compatible name kept for existing tests & imports.
LoginRateLimiter = SlidingWindowRateLimiter

login_rate_limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=900)
otp_request_ip_limiter = SlidingWindowRateLimiter(max_attempts=10, window_seconds=900)
otp_request_email_hourly_limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=3600)
otp_request_email_cooldown_limiter = SlidingWindowRateLimiter(max_attempts=1, window_seconds=60)


def reset_all_rate_limiters() -> None:
    login_rate_limiter.reset()
    otp_request_ip_limiter.reset()
    otp_request_email_hourly_limiter.reset()
    otp_request_email_cooldown_limiter.reset()


def _load_owner_user() -> CurrentUser:
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, email, display_name, role FROM users WHERE id = ?",
            (OWNER_USER_ID,),
        ).fetchone()
    if row:
        return CurrentUser(
            id=str(row["id"]),
            email=str(row["email"]),
            display_name=str(row["display_name"] or ""),
            role=str(row["role"]),
        )
    return CurrentUser(
        id=OWNER_USER_ID,
        email=settings.owner_email.strip().lower() or DEFAULT_OWNER_EMAIL,
        display_name="Owner",
        role="admin",
    )


def get_misconfigured_message() -> str:
    if settings.email_otp_enabled:
        return (
            "Outbound email delivery is required for Email Passcode login. "
            "Set SPENDING_BREVO_API_KEY (recommended on Railway Hobby), SPENDING_RESEND_API_KEY, "
            "or SPENDING_SMTP_HOST + SMTP credentials in your environment variables."
        )
    return (
        "Authentication is required in production mode. "
        "Set SPENDING_OWNER_EMAIL + email delivery credentials (recommended) or SPENDING_ACCESS_TOKEN_HASH."
    )


def resolve_authenticated_user(request: Request) -> CurrentUser | None:
    """Resolve the currently signed-in user from the request cookie & device binding, or None."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if settings.auth_mode == "email_otp":
        return verify_user_session_token(token, request=request)

    # Legacy single-user token/password mode
    session = verify_session_token(token, request=request)
    if not session:
        return None
    return _load_owner_user()


def get_current_user(request: Request) -> CurrentUser:
    """FastAPI dependency protecting all financial API routes and returning the active CurrentUser."""
    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=get_misconfigured_message(),
        )
    if not settings.auth_enabled:
        return _load_owner_user()

    user = resolve_authenticated_user(request)
    if not user:
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if is_token_idle_expired(raw_cookie):
            detail = format_idle_expired_message()
        else:
            detail = (
                "Please sign in with your registered email and passcode."
                if settings.auth_mode == "email_otp"
                else "Authentication required. Please unlock with your access token."
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
        )
    request.state.authenticated_session_valid = True
    return user


def require_auth(request: Request) -> CurrentUser:
    """Alias for get_current_user."""
    return get_current_user(request)


def require_admin(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """FastAPI dependency restricting admin routes to active admin users."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin permissions are required for this action.",
        )
    return current_user


def _cli() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.security",
        description="Generate SpendLedger deployment secrets, access tokens, and password hashes.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_multi = sub.add_parser(
        "generate-multiuser-env",
        help="Generate Railway / Docker environment variables for multi-user Email + Passcode mode.",
    )
    p_multi.add_argument("--email", required=True, help="Primary owner/admin email address.")

    p_tok = sub.add_parser(
        "generate-token-env",
        help="Generate a legacy single-user random access token and Railway / Docker env vars.",
    )
    p_tok.add_argument("--token", help="Optional custom access token (omit to auto-generate).")

    p_hash = sub.add_parser("hash-password", help="Generate a scrypt password/token hash.")
    p_hash.add_argument("--password", help="Secret to hash (omit to prompt securely).")

    p_env = sub.add_parser(
        "generate-env",
        help="Generate password-mode Railway / Docker auth & encryption environment variables.",
    )
    p_env.add_argument("--password", help="Password to hash (omit to prompt securely).")

    args = parser.parse_args()
    if args.command == "generate-multiuser-env":
        owner = normalize_email(args.email)
        if not is_valid_email(owner):
            print("Error: please supply a valid email address.", file=sys.stderr)
            sys.exit(1)
        print("# Paste these variables into Railway -> Variables (fill in your Gmail App Password):")
        print("SPENDING_AUTH_REQUIRED=true")
        print(f"SPENDING_OWNER_EMAIL={owner}")
        print("SPENDING_SMTP_HOST=smtp.gmail.com")
        print("SPENDING_SMTP_PORT=587")
        print(f"SPENDING_SMTP_USERNAME={owner}")
        print("SPENDING_SMTP_PASSWORD=<your-16-char-gmail-app-password>")
        print(f"SPENDING_SMTP_FROM_EMAIL={owner}")
        print("SPENDING_SMTP_FROM_NAME=SpendLedger")
        print(f"SPENDING_SESSION_SECRET={secrets.token_urlsafe(48)}")
        print(f"SPENDING_ENCRYPTION_KEY={Fernet.generate_key().decode('ascii')}")
        return

    if args.command == "generate-token-env":
        raw_token = args.token.strip() if args.token else generate_access_token()
        token_hash = hash_password(raw_token)
        print("# Save this personal access token in your password manager (paste into SpendLedger login):")
        print(f"ACCESS_TOKEN={raw_token}")
        print()
        print("# Paste these variables into Railway -> Variables:")
        print("SPENDING_AUTH_REQUIRED=true")
        print(f"SPENDING_ACCESS_TOKEN_HASH={token_hash}")
        print(f"SPENDING_SESSION_SECRET={secrets.token_urlsafe(48)}")
        print(f"SPENDING_ENCRYPTION_KEY={Fernet.generate_key().decode('ascii')}")
        return

    pw = args.password
    if not pw:
        pw = getpass.getpass("Enter SpendLedger password: ")
        confirm = getpass.getpass("Confirm password: ")
        if pw != confirm:
            print("Error: passwords do not match.", file=sys.stderr)
            sys.exit(1)
    if len(pw) < 8:
        print("Warning: consider using a secret of at least 12 characters.", file=sys.stderr)

    pw_hash = hash_password(pw)
    if args.command == "hash-password":
        print(pw_hash)
    elif args.command == "generate-env":
        print("SPENDING_AUTH_REQUIRED=true")
        print(f"SPENDING_AUTH_PASSWORD_HASH={pw_hash}")
        print(f"SPENDING_SESSION_SECRET={secrets.token_urlsafe(48)}")
        print(f"SPENDING_ENCRYPTION_KEY={Fernet.generate_key().decode('ascii')}")


if __name__ == "__main__":
    _cli()
