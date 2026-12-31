import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import settings

OWNER_USER_ID = "usr_owner"
DEFAULT_OWNER_EMAIL = "owner@spendledger.local"

# Starter categories approved by user: Groceries, Restaurants, Travel, Home, Shopping, Other.
DEFAULT_CATEGORIES = [
    ("groceries", "Groceries", "#2D6A4F", 1, 0),
    ("restaurants", "Restaurants", "#C86D51", 2, 0),
    ("travel", "Travel", "#3B6E8C", 3, 0),
    ("home", "Home", "#B07D3B", 4, 0),
    ("shopping", "Shopping", "#5A6B8C", 5, 0),
    ("other", "Other", "#64748B", 6, 1),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',   -- 'admin' | 'member'
    is_active INTEGER NOT NULL DEFAULT 1,
    session_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS email_passcodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    used_at TEXT,
    created_at TEXT NOT NULL,
    request_ip TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS institutions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    provider_item_id TEXT UNIQUE NOT NULL,
    provider_institution_id TEXT NOT NULL,
    name TEXT NOT NULL,
    provider_type TEXT NOT NULL DEFAULT 'mock',
    provider_access_token TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'connected',
    error_message TEXT NOT NULL DEFAULT '',
    sync_cursor TEXT,
    last_synced_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pending_link_sessions (
    link_token TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    hosted_link_url TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'new',     -- 'new' | 'update'
    institution_id TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    institution_id TEXT NOT NULL,
    provider_account_id TEXT NOT NULL,
    name TEXT NOT NULL,
    mask TEXT NOT NULL,
    type TEXT NOT NULL,          -- 'credit' | 'depository'
    subtype TEXT NOT NULL,       -- 'credit card' | 'checking' | 'savings'
    current_balance REAL NOT NULL DEFAULT 0.0,
    is_active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (institution_id, provider_account_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (institution_id) REFERENCES institutions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    color TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 100,
    is_default_other INTEGER NOT NULL DEFAULT 0,
    UNIQUE (user_id, name),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    provider_tx_id TEXT NOT NULL,
    date TEXT NOT NULL,          -- YYYY-MM-DD (transaction date)
    posted_date TEXT,            -- YYYY-MM-DD
    merchant_name TEXT NOT NULL,
    raw_description TEXT NOT NULL,
    amount REAL NOT NULL,        -- Positive = spending outflow, Negative = refund/inflow (Plaid convention)
    payment_channel TEXT NOT NULL DEFAULT 'card', -- 'card' | 'zelle' | 'venmo' | 'check' | 'ach' | 'other'
    bank_category_code TEXT NOT NULL DEFAULT '',  -- Original bank MCC or Plaid code
    bank_category_label TEXT NOT NULL DEFAULT '', -- Original bank/Plaid category label
    category_id TEXT NOT NULL,
    category_confidence INTEGER NOT NULL DEFAULT 50, -- 0..100 reliability score
    rejected_category_ids TEXT NOT NULL DEFAULT '[]', -- JSON list of rejected category IDs
    last_reviewed_at TEXT,       -- ISO timestamp when swiped down / reviewed (used to re-queue later)
    user_note TEXT NOT NULL DEFAULT '',
    is_pending INTEGER NOT NULL DEFAULT 0,
    is_transfer INTEGER NOT NULL DEFAULT 0,
    transfer_pair_id TEXT,
    transfer_match_type TEXT NOT NULL DEFAULT '',
    transfer_locked INTEGER NOT NULL DEFAULT 0,
    is_income INTEGER NOT NULL DEFAULT 0,
    income_source TEXT NOT NULL DEFAULT '',
    income_locked INTEGER NOT NULL DEFAULT 0,
    CHECK (transfer_pair_id IS NULL OR transfer_pair_id != id),
    UNIQUE (account_id, provider_tx_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id)
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merchant_rules (
    user_id TEXT NOT NULL,
    merchant_key TEXT NOT NULL,
    category_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, merchant_key),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS swipe_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    tx_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    merchant_key TEXT NOT NULL DEFAULT '',
    affected_snapshots TEXT NOT NULL,
    previous_rule_category_id TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recurring_overrides (
    user_id TEXT NOT NULL,
    merchant_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    cadence_override TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, merchant_key),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS card_perk_profiles (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    account_id TEXT,
    template_id TEXT NOT NULL DEFAULT 'custom',
    card_name TEXT NOT NULL,
    issuer TEXT NOT NULL DEFAULT '',
    annual_fee REAL NOT NULL DEFAULT 0.0,
    renewal_month INTEGER NOT NULL DEFAULT 1,
    renewal_day INTEGER NOT NULL DEFAULT 1,
    card_color TEXT NOT NULL DEFAULT '#1C1C1E',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS card_perks (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL,
    december_bonus_amount REAL NOT NULL DEFAULT 0.0,
    cadence TEXT NOT NULL, -- 'monthly' | 'quarterly' | 'semiannual' | 'annual_calendar' | 'annual_anniversary' | 'multi_year'
    multi_year_interval INTEGER NOT NULL DEFAULT 4,
    tracking_mode TEXT NOT NULL DEFAULT 'hybrid', -- 'hybrid' | 'manual'
    match_keywords TEXT NOT NULL DEFAULT '[]',    -- JSON array of lowercase keyword phrases
    match_sign TEXT NOT NULL DEFAULT 'credit',    -- 'credit' | 'charge' | 'any'
    is_active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (profile_id) REFERENCES card_perk_profiles(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS perk_usage_overrides (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    perk_id TEXT NOT NULL,
    period_key TEXT NOT NULL,
    manual_amount REAL,
    is_marked_used INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE (perk_id, period_key),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (perk_id) REFERENCES card_perks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id TEXT PRIMARY KEY,
    swipe_date_preset TEXT NOT NULL DEFAULT 'all',
    swipe_start_date TEXT,
    swipe_end_date TEXT,
    swipe_max_confidence INTEGER NOT NULL DEFAULT 99,
    swipe_sort_by TEXT NOT NULL DEFAULT 'confidence',
    swipe_hide_pending INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    device_id TEXT NOT NULL DEFAULT '',
    device_label TEXT NOT NULL DEFAULT '',
    binding_hash TEXT NOT NULL DEFAULT '',
    session_version INTEGER NOT NULL DEFAULT 1,
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_otp_email_created ON email_passcodes(email, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, revoked_at, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_inst_user ON institutions(user_id);
CREATE INDEX IF NOT EXISTS idx_pending_user ON pending_link_sessions(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_acc_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_cat_user ON categories(user_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_account ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category_id);
CREATE INDEX IF NOT EXISTS idx_tx_user_confidence ON transactions(user_id, category_confidence);
CREATE INDEX IF NOT EXISTS idx_tx_user_conf_date ON transactions(user_id, category_confidence, date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_user_income ON transactions(user_id, is_income, date DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tx_unique_transfer_pair
    ON transactions(user_id, transfer_pair_id)
    WHERE transfer_pair_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_swipe_user ON swipe_history(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_recurring_user ON recurring_overrides(user_id, status);
CREATE INDEX IF NOT EXISTS idx_perk_profiles_user ON card_perk_profiles(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_card_perks_profile ON card_perks(user_id, profile_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_perk_overrides_perk ON perk_usage_overrides(user_id, perk_id, period_key);
"""

# Backward-compatible legacy columns ensured prior to single-user -> multi-user migration.
INST_MIGRATION_COLUMNS = [
    ("provider_access_token", "TEXT NOT NULL DEFAULT ''"),
    ("error_message", "TEXT NOT NULL DEFAULT ''"),
]

TX_MIGRATION_COLUMNS = [
    ("bank_category_code", "TEXT NOT NULL DEFAULT ''"),
    ("bank_category_label", "TEXT NOT NULL DEFAULT ''"),
    ("category_confidence", "INTEGER NOT NULL DEFAULT 50"),
    ("rejected_category_ids", "TEXT NOT NULL DEFAULT '[]'"),
    ("last_reviewed_at", "TEXT"),
    ("transfer_pair_id", "TEXT"),
    ("transfer_match_type", "TEXT NOT NULL DEFAULT ''"),
    ("transfer_locked", "INTEGER NOT NULL DEFAULT 0"),
    ("is_income", "INTEGER NOT NULL DEFAULT 0"),
    ("income_source", "TEXT NOT NULL DEFAULT ''"),
    ("income_locked", "INTEGER NOT NULL DEFAULT 0"),
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db_path() -> Path:
    path = Path(settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _configure_connection(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")


@contextmanager
def get_db(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    target = Path(db_path) if db_path else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    _configure_connection(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def seed_default_categories_for_user(conn: sqlite3.Connection, user_id: str) -> None:
    """Seed the 6 starter categories for a user (idempotent)."""
    existing_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM categories WHERE user_id = ?", (user_id,)
    ).fetchone()["cnt"]
    if existing_count > 0:
        return

    for slug, name, color, sort_order, is_other in DEFAULT_CATEGORIES:
        cat_id = f"cat_{slug}" if user_id == OWNER_USER_ID else f"cat_{user_id}_{slug}"
        conn.execute(
            """
            INSERT OR IGNORE INTO categories (id, user_id, name, color, sort_order, is_default_other)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cat_id, user_id, name, color, sort_order, is_other),
        )


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    if not _table_exists(conn, table_name):
        return set()
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def _migrate_single_user_to_multi_user(target: Path) -> None:
    """Upgrade a legacy single-user SQLite DB to multi-user schema with zero data loss.

    Creates a pre-migration backup file before rebuilding tables atomically and assigning
    all existing institutions, accounts, transactions, categories, merchant rules, and
    swipe history to `usr_owner`.
    """
    if not target.exists():
        return

    check_conn = sqlite3.connect(str(target), check_same_thread=False)
    check_conn.row_factory = sqlite3.Row
    try:
        has_institutions = _table_exists(check_conn, "institutions")
        inst_cols = _table_columns(check_conn, "institutions")
        needs_migration = has_institutions and "user_id" not in inst_cols
    finally:
        check_conn.close()

    if not needs_migration:
        return

    # Write a safety backup alongside spending.db before altering any table.
    backup_path = target.with_name(f"{target.name}.pre_multiuser.bak")
    if not backup_path.exists():
        shutil.copy2(target, backup_path)

    owner_email = settings.owner_email.strip().lower() or DEFAULT_OWNER_EMAIL
    now = _utc_now_iso()

    # Use explicit autocommit mode so PRAGMA foreign_keys = OFF takes effect cleanly.
    conn = sqlite3.connect(str(target), check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute("BEGIN IMMEDIATE;")

        # Ensure any older pre-migration columns exist on legacy tables before copying.
        existing_inst_cols = _table_columns(conn, "institutions")
        for col_name, col_def in INST_MIGRATION_COLUMNS:
            if col_name not in existing_inst_cols:
                conn.execute(f"ALTER TABLE institutions ADD COLUMN {col_name} {col_def}")

        existing_tx_cols = _table_columns(conn, "transactions")
        for col_name, col_def in TX_MIGRATION_COLUMNS:
            if col_name not in existing_tx_cols:
                conn.execute(f"ALTER TABLE transactions ADD COLUMN {col_name} {col_def}")

        legacy_tables = [
            "institutions",
            "pending_link_sessions",
            "accounts",
            "categories",
            "transactions",
            "merchant_rules",
            "swipe_history",
        ]
        renamed: set[str] = set()
        for tbl in legacy_tables:
            if _table_exists(conn, tbl):
                conn.execute(f"ALTER TABLE {tbl} RENAME TO {tbl}_legacy")
                renamed.add(tbl)

        # Create the full multi-user schema + indexes.
        for stmt in SCHEMA_SQL.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                conn.execute(cleaned)

        # Seed the owner admin record so all existing data maps cleanly to usr_owner.
        conn.execute(
            """
            INSERT OR IGNORE INTO users (
                id, email, display_name, role, is_active, session_version, created_at, last_login_at
            )
            VALUES (?, ?, 'Owner', 'admin', 1, 1, ?, NULL)
            """,
            (OWNER_USER_ID, owner_email, now),
        )

        if "categories" in renamed:
            conn.execute(
                """
                INSERT INTO categories (id, user_id, name, color, sort_order, is_default_other)
                SELECT
                    id,
                    ?,
                    name,
                    color,
                    sort_order,
                    CASE WHEN id = 'cat_other' OR LOWER(name) = 'other' THEN 1 ELSE 0 END
                FROM categories_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "institutions" in renamed:
            conn.execute(
                """
                INSERT INTO institutions (
                    id, user_id, provider_item_id, provider_institution_id, name,
                    provider_type, provider_access_token, status, error_message,
                    sync_cursor, last_synced_at, created_at
                )
                SELECT
                    id, ?, provider_item_id, provider_institution_id, name,
                    provider_type, provider_access_token, status, error_message,
                    sync_cursor, last_synced_at, created_at
                FROM institutions_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "pending_link_sessions" in renamed:
            conn.execute(
                """
                INSERT INTO pending_link_sessions (
                    link_token, user_id, hosted_link_url, mode, institution_id, created_at
                )
                SELECT link_token, ?, hosted_link_url, mode, institution_id, created_at
                FROM pending_link_sessions_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "accounts" in renamed:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, user_id, institution_id, provider_account_id, name, mask,
                    type, subtype, current_balance, is_active
                )
                SELECT
                    id, ?, institution_id, provider_account_id, name, mask,
                    type, subtype, current_balance, is_active
                FROM accounts_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "transactions" in renamed:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    bank_category_code, bank_category_label,
                    category_id, category_confidence, rejected_category_ids,
                    last_reviewed_at, user_note, is_pending, is_transfer
                )
                SELECT
                    id, ?, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    bank_category_code, bank_category_label,
                    category_id, category_confidence, rejected_category_ids,
                    last_reviewed_at, user_note, is_pending, is_transfer
                FROM transactions_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "merchant_rules" in renamed:
            conn.execute(
                """
                INSERT INTO merchant_rules (user_id, merchant_key, category_id, updated_at)
                SELECT ?, merchant_key, category_id, updated_at
                FROM merchant_rules_legacy
                """,
                (OWNER_USER_ID,),
            )

        if "swipe_history" in renamed:
            conn.execute(
                """
                INSERT INTO swipe_history (
                    id, user_id, tx_id, direction, merchant_key,
                    affected_snapshots, previous_rule_category_id, created_at
                )
                SELECT
                    id, ?, tx_id, direction, merchant_key,
                    affected_snapshots, previous_rule_category_id, created_at
                FROM swipe_history_legacy
                """,
                (OWNER_USER_ID,),
            )

        # Drop legacy tables in reverse FK order.
        for tbl in reversed(legacy_tables):
            if tbl in renamed:
                conn.execute(f"DROP TABLE {tbl}_legacy")

        conn.execute("COMMIT;")
        conn.execute("PRAGMA foreign_keys = ON;")
        fk_errors = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_errors:
            raise RuntimeError(f"Foreign key integrity check failed after migration: {fk_errors}")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def ensure_owner_user(conn: sqlite3.Connection) -> None:
    """Ensure the primary owner/admin user exists, matches SPENDING_OWNER_EMAIL, and has starter categories."""
    configured_email = settings.owner_email.strip().lower()
    now = _utc_now_iso()

    owner_row = conn.execute(
        "SELECT id, email, role, is_active FROM users WHERE id = ?", (OWNER_USER_ID,)
    ).fetchone()

    if owner_row is None:
        # Check if configured_email already exists under a different ID.
        if configured_email:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ?", (configured_email,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET role = 'admin', is_active = 1 WHERE id = ?",
                    (existing["id"],),
                )
                seed_default_categories_for_user(conn, existing["id"])
                return

        email_to_use = configured_email or DEFAULT_OWNER_EMAIL
        conn.execute(
            """
            INSERT INTO users (
                id, email, display_name, role, is_active, session_version, created_at, last_login_at
            )
            VALUES (?, ?, 'Owner', 'admin', 1, 1, ?, NULL)
            """,
            (OWNER_USER_ID, email_to_use, now),
        )
        seed_default_categories_for_user(conn, OWNER_USER_ID)
        return

    if configured_email and owner_row["email"].lower() != configured_email:
        conflict = conn.execute(
            "SELECT id FROM users WHERE email = ? AND id != ?",
            (configured_email, OWNER_USER_ID),
        ).fetchone()
        if conflict:
            # Ensure the configured owner email always has active admin privileges.
            conn.execute(
                "UPDATE users SET role = 'admin', is_active = 1 WHERE id = ?",
                (conflict["id"],),
            )
        else:
            # Seamlessly re-bind usr_owner (and all migrated data) to the configured owner email.
            conn.execute(
                "UPDATE users SET email = ?, role = 'admin', is_active = 1 WHERE id = ?",
                (configured_email, OWNER_USER_ID),
            )
    else:
        if owner_row["role"] != "admin" or not owner_row["is_active"]:
            conn.execute(
                "UPDATE users SET role = 'admin', is_active = 1 WHERE id = ?",
                (OWNER_USER_ID,),
            )

    seed_default_categories_for_user(conn, OWNER_USER_ID)


def init_db(db_path: str | None = None) -> None:
    """Initialize multi-user tables, migrate legacy single-user DBs cleanly, and seed owner defaults."""
    target = Path(db_path) if db_path else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    # Upgrade any legacy single-user DB atomically before running normal startup tasks.
    _migrate_single_user_to_multi_user(target)

    with get_db(str(target)) as conn:
        # Ensure any newly added columns exist on existing tables BEFORE SCHEMA_SQL creates indexes on them.
        if _table_exists(conn, "institutions"):
            existing_inst_cols = _table_columns(conn, "institutions")
            for col_name, col_def in INST_MIGRATION_COLUMNS:
                if col_name not in existing_inst_cols:
                    conn.execute(f"ALTER TABLE institutions ADD COLUMN {col_name} {col_def}")

        if _table_exists(conn, "transactions"):
            existing_tx_cols = _table_columns(conn, "transactions")
            for col_name, col_def in TX_MIGRATION_COLUMNS:
                if col_name not in existing_tx_cols:
                    conn.execute(f"ALTER TABLE transactions ADD COLUMN {col_name} {col_def}")
            # Replace any legacy non-unique pair index and clear duplicate/self pointers
            # before SCHEMA_SQL creates the strict UNIQUE partial index.
            conn.execute("DROP INDEX IF EXISTS idx_tx_transfer_pair")
            conn.execute(
                """
                UPDATE transactions
                SET is_transfer = 0, transfer_pair_id = NULL, transfer_match_type = '', transfer_locked = 0
                WHERE transfer_pair_id IS NOT NULL
                  AND (
                    transfer_pair_id = id
                    OR (user_id, transfer_pair_id) IN (
                        SELECT user_id, transfer_pair_id
                        FROM transactions
                        WHERE transfer_pair_id IS NOT NULL
                        GROUP BY user_id, transfer_pair_id
                        HAVING COUNT(*) > 1
                    )
                  )
                """
            )

        conn.executescript(SCHEMA_SQL)
        ensure_owner_user(conn)

        # Encrypt any legacy plaintext Plaid access tokens at rest.
        from app.security import ENCRYPTED_PREFIX, encrypt_secret

        legacy_rows = conn.execute(
            """
            SELECT id, provider_access_token
            FROM institutions
            WHERE provider_type = 'plaid'
              AND provider_access_token != ''
              AND provider_access_token NOT LIKE ?
            """,
            (f"{ENCRYPTED_PREFIX}%",),
        ).fetchall()
        for row in legacy_rows:
            conn.execute(
                "UPDATE institutions SET provider_access_token = ? WHERE id = ?",
                (encrypt_secret(row["provider_access_token"]), row["id"]),
            )

        # One-time upgrade reconciliation: re-evaluate already-synced transactions under
        # Option B rigid paired internal transfers (cross-account ±7d & same-card offset 30d).
        migrated = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'rigid_transfer_pairing_v1'"
        ).fetchone()
        if migrated is None:
            from app.services.transfers import reconcile_transfer_pairs

            user_rows = conn.execute("SELECT id FROM users").fetchall()
            for u_row in user_rows:
                reconcile_transfer_pairs(conn, str(u_row["id"]))
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('rigid_transfer_pairing_v1', ?)",
                (_utc_now_iso(),),
            )

        # One-time upgrade classification: auto-label existing checking/savings income deposits
        # while strictly excluding all internal transfers.
        income_migrated = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'income_classification_v1'"
        ).fetchone()
        if income_migrated is None:
            from app.services.income import reconcile_income_labels

            user_rows = conn.execute("SELECT id FROM users").fetchall()
            for u_row in user_rows:
                reconcile_income_labels(conn, str(u_row["id"]))
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('income_classification_v1', ?)",
                (_utc_now_iso(),),
            )
