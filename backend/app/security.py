"""Single-user authentication, signed cookie sessions, rate limiting, and at-rest secret encryption."""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, status

from app.config import settings

SESSION_COOKIE_NAME = "spendledger_session"
ENCRYPTED_PREFIX = "enc:v1:"

SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024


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


def _timing_safe_eq(a: str, b: str) -> bool:
    da = hashlib.sha256(a.encode("utf-8")).digest()
    db = hashlib.sha256(b.encode("utf-8")).digest()
    return hmac.compare_digest(da, db)


def verify_credentials(token: str = "", username: str = "", password: str = "") -> bool:
    """Validate access token (primary) or optional user/password credentials in constant time."""
    supplied_secret = (token or password).strip()
    if not supplied_secret:
        return False

    # 1. Access token mode (primary)
    if settings.access_token_hash.strip():
        return verify_scrypt_hash(supplied_secret, settings.access_token_hash)
    if settings.access_token.strip():
        return _timing_safe_eq(supplied_secret, settings.access_token.strip())

    # 2. Password mode (backward-compatible / future user+password support)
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
    """Short fingerprint of active credentials so rotating the token invalidates old cookies."""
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


def create_session_token(username: str) -> str:
    """Create a signed stateless session token valid for `session_max_age_days`."""
    now = int(time.time())
    max_age = max(1, settings.session_max_age_days) * 86400
    payload = {
        "sub": username or settings.auth_username.strip() or "owner",
        "iat": now,
        "exp": now + max_age,
        "fp": credential_fingerprint(),
    }
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_session_token(token: str | None) -> dict | None:
    """Return decoded session payload if valid, unexpired, and matching active credentials."""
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

    if not isinstance(payload, dict):
        return None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return None
    if not hmac.compare_digest(str(payload.get("fp", "")), credential_fingerprint()):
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


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class LoginRateLimiter:
    """In-memory sliding-window brute-force limiter per client IP."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 900) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, ip: str, now: float) -> deque[float]:
        bucket = self._failures[ip]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check_allowed(self, ip: str) -> tuple[bool, int]:
        now = time.monotonic()
        bucket = self._prune(ip, now)
        if len(bucket) >= self.max_attempts:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
            return False, retry_after
        return True, 0

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        bucket = self._prune(ip, now)
        bucket.append(now)

    def record_success(self, ip: str) -> None:
        self._failures.pop(ip, None)

    def reset(self) -> None:
        self._failures.clear()


login_rate_limiter = LoginRateLimiter()


def require_auth(request: Request) -> dict | None:
    """FastAPI dependency protecting all financial API routes."""
    if settings.auth_misconfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "An access token is required in production mode. "
                "Set SPENDING_ACCESS_TOKEN_HASH (or SPENDING_ACCESS_TOKEN) before starting the server."
            ),
        )
    if not settings.auth_enabled:
        return None

    token = request.cookies.get(SESSION_COOKIE_NAME)
    session = verify_session_token(token)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please unlock with your access token.",
        )
    return session


def _cli() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.security",
        description="Generate SpendLedger access tokens, password hashes, and deployment secrets.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_tok = sub.add_parser(
        "generate-token-env",
        help="Generate a random access token and ready-to-paste Railway / Docker environment variables.",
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
    if args.command == "generate-token-env":
        raw_token = args.token.strip() if args.token else generate_access_token()
        token_hash = hash_password(raw_token)
        print(f"# Save this personal access token in your password manager (paste into SpendLedger login):")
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
