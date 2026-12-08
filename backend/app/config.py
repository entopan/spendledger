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

    # Single-user access token authentication (and future user/password support)
    access_token_hash: str = ""  # Recommended: scrypt$... hash from `python -m app.security generate-token-env`
    access_token: str = ""  # Optional plaintext access token fallback
    auth_username: str = ""  # Optional; for future user/password mode
    auth_password_hash: str = ""  # Optional legacy/future password hash
    auth_password: str = ""  # Optional legacy/future plaintext password
    auth_required: bool = False  # Set true in cloud hosting to fail closed if no token is configured
    session_secret: str = ""  # HMAC signing secret for session cookies
    session_max_age_days: int = 30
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
    def auth_secret_configured(self) -> bool:
        return bool(
            self.access_token_hash.strip()
            or self.access_token.strip()
            or self.auth_password_hash.strip()
            or self.auth_password.strip()
        )

    @property
    def auth_mode(self) -> str:
        if self.access_token_hash.strip() or self.access_token.strip():
            return "token"
        if self.auth_password_hash.strip() or self.auth_password.strip():
            return "password"
        return "token"

    @property
    def auth_enforced(self) -> bool:
        return self.auth_required or self.plaid_env.lower() == "production"

    @property
    def auth_enabled(self) -> bool:
        return self.auth_secret_configured or self.auth_enforced

    @property
    def auth_misconfigured(self) -> bool:
        return self.auth_enforced and not self.auth_secret_configured


settings = Settings()
