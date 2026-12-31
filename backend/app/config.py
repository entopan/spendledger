from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or defaults."""

    app_name: str = "SpendLedger API"
    db_path: str = str(Path(__file__).resolve().parent.parent / "data" / "spending.db")
    sync_provider: str = "auto"  # "auto" | "mock" | "plaid"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"

    # Plaid Direct API credentials
    plaid_client_id: str = ""
    plaid_secret: str = ""
    plaid_env: str = "sandbox"  # "sandbox" | "production"
    plaid_days_requested: int = 730

    # Multi-user Email + Passcode (OTP) authentication (primary when owner_email is set)
    owner_email: str = ""  # Admin email that owns migrated single-user data and enables email_otp mode
    otp_ttl_minutes: int = 10
    otp_resend_cooldown_seconds: int = 60
    otp_max_attempts: int = 5
    allow_console_otp: bool = False  # Non-production local testing only: log OTP to console if SMTP unset

    # Outbound email delivery:
    # - HTTPS APIs (work on Railway Free/Hobby plans where outbound SMTP ports 25/465/587 are blocked):
    brevo_api_key: str = ""  # Brevo free tier (300/day, single verified sender, no custom domain required)
    resend_api_key: str = ""  # Resend free tier (3,000/mo; onboarding@resend.dev for self or verified domain)
    email_from: str = ""  # Sender address (e.g. michaelbolu@gmail.com for Brevo, or onboarding@resend.dev)
    email_from_name: str = "SpendLedger"

    # - SMTP settings (works on Railway Pro+ or self-hosted servers where ports 587/465 are open):
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = "SpendLedger"
    smtp_use_tls: bool = True

    # Legacy single-user access token / password auth (used only when owner_email is NOT set)
    access_token_hash: str = ""  # Legacy: scrypt$... hash from `python -m app.security generate-token-env`
    access_token: str = ""  # Legacy plaintext access token fallback
    auth_username: str = ""  # Legacy password mode username
    auth_password_hash: str = ""  # Legacy password hash
    auth_password: str = ""  # Legacy plaintext password
    auth_required: bool = False  # Set true in cloud hosting to fail closed if auth/email is unconfigured
    session_secret: str = ""  # HMAC signing secret for session cookies & OTP hashes
    session_max_age_days: int = 30
    session_idle_timeout_seconds: int = 0  # Optional inactivity logout TTL in seconds (0 = disabled; device-bound until close/reboot)
    session_cookie_persistent: bool = False  # False = browser session-only cookie (cleared on app/browser close or reboot)
    cookie_secure: str = "auto"  # "auto" | "true" | "false"

    # Encryption at rest for Plaid access_tokens in SQLite
    encryption_key: str = ""

    # Built React SPA directory for single-container deployment (e.g. Railway)
    static_dir: str = ""

    model_config = SettingsConfigDict(env_prefix="SPENDING_", env_file=".env", extra="ignore")

    @property
    def plaid_configured(self) -> bool:
        return bool(self.plaid_client_id.strip() and self.plaid_secret.strip())

    @property
    def active_provider_mode(self) -> str:
        if self.sync_provider == "mock":
            return "mock"
        if self.sync_provider == "plaid":
            return "plaid"
        return "plaid" if self.plaid_configured else "mock"

    @property
    def is_production(self) -> bool:
        return self.plaid_env.strip().lower() == "production"

    @property
    def email_otp_enabled(self) -> bool:
        return bool(self.owner_email.strip())

    @property
    def resolved_from_email(self) -> str:
        return (
            self.email_from.strip()
            or self.smtp_from_email.strip()
            or self.smtp_username.strip()
            or self.owner_email.strip()
        )

    @property
    def resolved_from_name(self) -> str:
        return self.email_from_name.strip() or self.smtp_from_name.strip() or "SpendLedger"

    @property
    def brevo_configured(self) -> bool:
        return bool(self.brevo_api_key.strip() and self.resolved_from_email)

    @property
    def resend_configured(self) -> bool:
        return bool(self.resend_api_key.strip())

    @property
    def smtp_configured(self) -> bool:
        sender = self.smtp_from_email.strip() or self.email_from.strip() or self.smtp_username.strip()
        return bool(self.smtp_host.strip() and sender)

    @property
    def email_delivery_configured(self) -> bool:
        return self.brevo_configured or self.resend_configured or self.smtp_configured

    @property
    def console_otp_allowed(self) -> bool:
        if self.is_production or self.email_delivery_configured:
            return False
        return self.allow_console_otp or not self.auth_enforced

    @property
    def auth_secret_configured(self) -> bool:
        if self.email_otp_enabled:
            return True
        return bool(
            self.access_token_hash.strip()
            or self.access_token.strip()
            or self.auth_password_hash.strip()
            or self.auth_password.strip()
        )

    @property
    def auth_mode(self) -> str:
        if self.email_otp_enabled:
            return "email_otp"
        if self.access_token_hash.strip() or self.access_token.strip():
            return "token"
        if self.auth_password_hash.strip() or self.auth_password.strip():
            return "password"
        return "token"

    @property
    def auth_enforced(self) -> bool:
        return self.auth_required or self.is_production

    @property
    def auth_enabled(self) -> bool:
        return self.auth_secret_configured or self.auth_enforced

    @property
    def auth_misconfigured(self) -> bool:
        if self.email_otp_enabled:
            if not self.email_delivery_configured and not self.console_otp_allowed:
                return True
            return False
        return self.auth_enforced and not self.auth_secret_configured


settings = Settings()
