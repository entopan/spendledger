import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import settings

# Starter categories approved by user: Groceries, Restaurants, Travel, Home, Shopping, Other.
DEFAULT_CATEGORIES = [
    ("cat_groceries", "Groceries", "#2D6A4F", 1),
    ("cat_restaurants", "Restaurants", "#C86D51", 2),
    ("cat_travel", "Travel", "#3B6E8C", 3),
    ("cat_home", "Home", "#B07D3B", 4),
    ("cat_shopping", "Shopping", "#5A6B8C", 5),
    ("cat_other", "Other", "#64748B", 6),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS institutions (
    id TEXT PRIMARY KEY,
    provider_item_id TEXT UNIQUE NOT NULL,
    provider_institution_id TEXT NOT NULL,
    name TEXT NOT NULL,
    provider_type TEXT NOT NULL DEFAULT 'mock',
    provider_access_token TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'connected',
    error_message TEXT NOT NULL DEFAULT '',
    sync_cursor TEXT,
    last_synced_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_link_sessions (
    link_token TEXT PRIMARY KEY,
    hosted_link_url TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'new',     -- 'new' | 'update'
    institution_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    institution_id TEXT NOT NULL,
    provider_account_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    mask TEXT NOT NULL,
    type TEXT NOT NULL,          -- 'credit' | 'depository'
    subtype TEXT NOT NULL,       -- 'credit card' | 'checking' | 'savings'
    current_balance REAL NOT NULL DEFAULT 0.0,
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (institution_id) REFERENCES institutions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    color TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    provider_tx_id TEXT UNIQUE NOT NULL,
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
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id)
);

CREATE TABLE IF NOT EXISTS merchant_rules (
    merchant_key TEXT PRIMARY KEY,
    category_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS swipe_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    merchant_key TEXT NOT NULL DEFAULT '',
    affected_snapshots TEXT NOT NULL,
    previous_rule_category_id TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_account ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category_id);
CREATE INDEX IF NOT EXISTS idx_tx_confidence ON transactions(category_confidence);
"""

# Backward-compatible migrations for existing SQLite databases.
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
]


def get_db_path() -> Path:
    path = Path(settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def get_db(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    target = Path(db_path) if db_path else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    """Initialize tables, migrate new columns if needed, and seed starter categories."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)

        existing_inst_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(institutions)").fetchall()
        }
        for col_name, col_def in INST_MIGRATION_COLUMNS:
            if col_name not in existing_inst_cols:
                conn.execute(f"ALTER TABLE institutions ADD COLUMN {col_name} {col_def}")

        existing_tx_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(transactions)").fetchall()
        }
        for col_name, col_def in TX_MIGRATION_COLUMNS:
            if col_name not in existing_tx_cols:
                conn.execute(f"ALTER TABLE transactions ADD COLUMN {col_name} {col_def}")

        for cat_id, name, color, sort_order in DEFAULT_CATEGORIES:
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (id, name, color, sort_order)
                VALUES (?, ?, ?, ?)
                """,
                (cat_id, name, color, sort_order),
            )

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
