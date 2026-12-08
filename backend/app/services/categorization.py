import json
import re
import sqlite3
from datetime import datetime, timezone

from app.models import CategoryBadge

MAX_SWIPE_HISTORY = 50

# Plausible fallback affinity rankings based on bank category labels, payment channels, and merchant clues.
AFFINITY_HINTS: list[tuple[tuple[str, ...], list[str]]] = [
    (("superstore", "costco", "target", "walmart"), ["Groceries", "Shopping", "Home", "Other"]),
    (("amazon", "amzn", "marketplace", "online_marketplace"), ["Shopping", "Home", "Groceries", "Other"]),
    (("venmo", "zelle", "p2p"), ["Restaurants", "Home", "Shopping", "Travel", "Other", "Groceries"]),
    (("check", "chk-debit"), ["Home", "Other", "Shopping", "Travel", "Restaurants"]),
    (("coffee", "bakery", "cafe", "fast_food", "restaurant"), ["Restaurants", "Groceries", "Travel", "Other"]),
    (("grocery", "groceries", "market", "5411"), ["Groceries", "Home", "Restaurants", "Shopping", "Other"]),
    (("hardware", "home_improvement", "rent", "utilities", "5200", "6513"), ["Home", "Shopping", "Other"]),
    (("travel", "flight", "lodging", "ride_share", "lyft", "uber", "airport"), ["Travel", "Restaurants", "Other", "Shopping"]),
    (("clothing", "electronics", "apple", "uniqlo", "5651", "5732"), ["Shopping", "Home", "Travel", "Other"]),
    (("fitness", "gym", "entertainment", "tv_and_movies", "subscription"), ["Other", "Shopping", "Home", "Travel"]),
]


def normalize_merchant_key(merchant_name: str | None) -> str:
    """Normalize merchant names consistently for same-merchant matching and rules."""
    return re.sub(r"\s+", " ", (merchant_name or "").strip().lower())


def parse_rejected_ids(raw_json: str | None) -> list[str]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except json.JSONDecodeError:
        pass
    return []


def compute_initial_confidence(
    provider_confidence: int | None,
    payment_channel: str,
    bank_category_code: str,
    matched_provider_hint: bool,
    matched_keyword: bool,
) -> int:
    """Return an initial reliability score between 0 and 99 (100 is reserved for user confirmation)."""
    if provider_confidence is not None:
        return max(0, min(99, int(provider_confidence)))

    if payment_channel in ("zelle", "venmo", "check"):
        return 25 if matched_keyword else 15
    if matched_provider_hint and bank_category_code:
        return 82
    if matched_keyword:
        return 65
    return 30


def rank_plausible_categories(
    tx_row: sqlite3.Row,
    all_categories: list[sqlite3.Row],
    excluded_ids: set[str],
) -> list[CategoryBadge]:
    """Rank remaining non-excluded categories from most plausible to least plausible."""
    candidates = [c for c in all_categories if c["id"] not in excluded_ids]
    if not candidates:
        return []

    haystack = " ".join(
        [
            str(tx_row["merchant_name"] or ""),
            str(tx_row["raw_description"] or ""),
            str(tx_row["bank_category_code"] or ""),
            str(tx_row["bank_category_label"] or ""),
            str(tx_row["payment_channel"] or ""),
        ]
    ).lower()

    priority_names: list[str] = []
    for keywords, cat_names in AFFINITY_HINTS:
        if any(kw in haystack for kw in keywords):
            for name in cat_names:
                lower = name.lower()
                if lower not in priority_names:
                    priority_names.append(lower)

    def sort_key(cat: sqlite3.Row) -> tuple[int, int, str]:
        name_lower = str(cat["name"]).lower()
        try:
            affinity_idx = priority_names.index(name_lower)
        except ValueError:
            affinity_idx = len(priority_names) + 100
        return (affinity_idx, int(cat["sort_order"]), name_lower)

    ranked = sorted(candidates, key=sort_key)
    return [CategoryBadge(id=c["id"], name=c["name"], color=c["color"]) for c in ranked]


def get_next_plausible_category(
    tx_row: sqlite3.Row,
    all_categories: list[sqlite3.Row],
) -> tuple[CategoryBadge | None, int]:
    """Return (next_plausible_category, count_of_other_unrejected_candidates)."""
    rejected = set(parse_rejected_ids(tx_row["rejected_category_ids"]))
    excluded = rejected | {str(tx_row["category_id"])}
    ranked = rank_plausible_categories(tx_row, all_categories, excluded)
    if not ranked:
        return None, 0
    return ranked[0], len(ranked)


def get_swipe_history_count(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS cnt FROM swipe_history").fetchone()
    return int(row["cnt"]) if row else 0


def _snapshot_tx(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": str(row["id"]),
        "category_id": str(row["category_id"]),
        "category_confidence": int(row["category_confidence"]),
        "rejected_category_ids": str(row["rejected_category_ids"] or "[]"),
        "last_reviewed_at": row["last_reviewed_at"],
    }


def _record_swipe_history(
    conn: sqlite3.Connection,
    tx_id: str,
    direction: str,
    merchant_key: str,
    snapshots: list[dict[str, object]],
    previous_rule_category_id: str | None,
    now_iso: str,
) -> None:
    conn.execute(
        """
        INSERT INTO swipe_history (
            tx_id, direction, merchant_key, affected_snapshots, previous_rule_category_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            tx_id,
            direction,
            merchant_key,
            json.dumps(snapshots),
            previous_rule_category_id,
            now_iso,
        ),
    )
    # Keep only the latest MAX_SWIPE_HISTORY undo entries.
    conn.execute(
        """
        DELETE FROM swipe_history
        WHERE id NOT IN (
            SELECT id FROM swipe_history ORDER BY id DESC LIMIT ?
        )
        """,
        (MAX_SWIPE_HISTORY,),
    )


def _find_unverified_same_merchant_siblings(
    conn: sqlite3.Connection,
    primary_tx_id: str,
    merchant_key: str,
) -> list[sqlite3.Row]:
    if not merchant_key:
        return []
    candidates = conn.execute(
        """
        SELECT id, merchant_name, category_id, category_confidence, rejected_category_ids, last_reviewed_at
        FROM transactions
        WHERE id != ?
          AND is_transfer = 0
          AND category_confidence < 100
        """,
        (primary_tx_id,),
    ).fetchall()
    return [r for r in candidates if normalize_merchant_key(r["merchant_name"]) == merchant_key]


def apply_swipe_decision(
    conn: sqlite3.Connection,
    tx_id: str,
    direction: str,
    presented_alternative_id: str | None = None,
) -> tuple[sqlite3.Row, CategoryBadge, list[str], bool, int]:
    """Apply Right / Left / Down swipe decision to a transaction in SQLite.

    - right: Confirm current category -> confidence = 100 for this transaction AND all other
             unverified transactions from the same merchant, plus save merchant rule for future syncs.
    - left:  Switch to next plausible category -> confidence = 100 for this transaction AND all
             other unverified transactions from the same merchant, plus save merchant rule.
    - down:  Mark both presented categories wrong for this transaction only, assign next plausible
             remaining category, KEEP existing confidence score, and stamp last_reviewed_at.
    """
    tx = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if not tx:
        raise KeyError("Transaction not found.")

    all_cats = conn.execute(
        "SELECT id, name, color, sort_order FROM categories ORDER BY sort_order ASC, name ASC"
    ).fetchall()
    cat_by_id = {c["id"]: c for c in all_cats}

    current_cat_id = str(tx["category_id"])
    rejected = parse_rejected_ids(tx["rejected_category_ids"])
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    merchant_key = normalize_merchant_key(tx["merchant_name"])
    cycle_reset = False

    # Determine the alternative category that was presented on the left of the card.
    alt_badge: CategoryBadge | None = None
    if presented_alternative_id and presented_alternative_id in cat_by_id and presented_alternative_id != current_cat_id:
        alt_row = cat_by_id[presented_alternative_id]
        alt_badge = CategoryBadge(id=alt_row["id"], name=alt_row["name"], color=alt_row["color"])
    else:
        alt_badge, _ = get_next_plausible_category(tx, all_cats)

    if direction in ("right", "left"):
        if direction == "right":
            chosen_row = cat_by_id[current_cat_id]
            chosen_badge = CategoryBadge(
                id=chosen_row["id"], name=chosen_row["name"], color=chosen_row["color"]
            )
            cleaned_rejected = [cid for cid in rejected if cid != chosen_badge.id]
        else:
            if not alt_badge:
                raise ValueError("No alternative category is available to select.")
            chosen_badge = alt_badge
            cleaned_rejected = [cid for cid in rejected if cid != chosen_badge.id]

        siblings = _find_unverified_same_merchant_siblings(conn, tx_id, merchant_key)
        snapshots = [_snapshot_tx(tx)] + [_snapshot_tx(s) for s in siblings]

        prev_rule_cat: str | None = None
        if merchant_key:
            rule_row = conn.execute(
                "SELECT category_id FROM merchant_rules WHERE merchant_key = ?",
                (merchant_key,),
            ).fetchone()
            if rule_row:
                prev_rule_cat = str(rule_row["category_id"])

        # Update primary transaction.
        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, category_confidence = 100,
                rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (chosen_badge.id, json.dumps(cleaned_rejected), now_iso, tx_id),
        )

        # Propagate 100% confidence & chosen category to all unverified same-merchant transactions.
        for sibling in siblings:
            conn.execute(
                """
                UPDATE transactions
                SET category_id = ?, category_confidence = 100,
                    rejected_category_ids = '[]', last_reviewed_at = ?
                WHERE id = ?
                """,
                (chosen_badge.id, now_iso, sibling["id"]),
            )

        # Persist merchant rule so future synced transactions arrive at 100% confidence.
        if merchant_key:
            conn.execute(
                """
                INSERT INTO merchant_rules (merchant_key, category_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(merchant_key) DO UPDATE SET
                    category_id = excluded.category_id,
                    updated_at = excluded.updated_at
                """,
                (merchant_key, chosen_badge.id, now_iso),
            )

        _record_swipe_history(
            conn=conn,
            tx_id=tx_id,
            direction=direction,
            merchant_key=merchant_key,
            snapshots=snapshots,
            previous_rule_category_id=prev_rule_cat,
            now_iso=now_iso,
        )

        return (
            conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone(),
            chosen_badge,
            cleaned_rejected,
            False,
            len(snapshots),
        )

    if direction == "down":
        # Mark BOTH presented categories wrong for this transaction only.
        snapshots = [_snapshot_tx(tx)]
        new_rejected = list(rejected)
        if current_cat_id not in new_rejected:
            new_rejected.append(current_cat_id)
        if alt_badge and alt_badge.id not in new_rejected:
            new_rejected.append(alt_badge.id)

        remaining = rank_plausible_categories(tx, all_cats, set(new_rejected))
        if remaining:
            next_assigned = remaining[0]
        else:
            # All categories were marked wrong — reset rejection cycle so the user isn't stuck,
            # assigning the top plausible category that differs from the current one.
            cycle_reset = True
            new_rejected = []
            fallback_ranked = rank_plausible_categories(tx, all_cats, {current_cat_id})
            if fallback_ranked:
                next_assigned = fallback_ranked[0]
            else:
                cur_row = cat_by_id[current_cat_id]
                next_assigned = CategoryBadge(
                    id=cur_row["id"], name=cur_row["name"], color=cur_row["color"]
                )

        # Keep category_confidence unchanged and stamp last_reviewed_at so it queues for later.
        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (next_assigned.id, json.dumps(new_rejected), now_iso, tx_id),
        )

        _record_swipe_history(
            conn=conn,
            tx_id=tx_id,
            direction="down",
            merchant_key="",
            snapshots=snapshots,
            previous_rule_category_id=None,
            now_iso=now_iso,
        )

        return (
            conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone(),
            next_assigned,
            new_rejected,
            cycle_reset,
            1,
        )

    raise ValueError(f"Unsupported swipe direction: {direction}")


def recover_last_swipe(conn: sqlite3.Connection) -> tuple[str, str, int]:
    """Undo the most recent swipe, restoring all affected transactions and merchant rules."""
    entry = conn.execute(
        "SELECT * FROM swipe_history ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not entry:
        raise LookupError("No swipe to recover.")

    valid_cat_ids = {
        str(r["id"]) for r in conn.execute("SELECT id FROM categories").fetchall()
    }
    fallback_cat_id = (
        "cat_other"
        if "cat_other" in valid_cat_ids
        else (next(iter(valid_cat_ids)) if valid_cat_ids else "cat_other")
    )

    try:
        snapshots = json.loads(entry["affected_snapshots"])
    except json.JSONDecodeError:
        snapshots = []

    restored_count = 0
    for snap in snapshots:
        snap_tx_id = str(snap["id"])
        cat_id = str(snap["category_id"])
        if cat_id not in valid_cat_ids:
            cat_id = fallback_cat_id
        cur = conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, category_confidence = ?,
                rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (
                cat_id,
                int(snap["category_confidence"]),
                str(snap.get("rejected_category_ids") or "[]"),
                snap.get("last_reviewed_at"),
                snap_tx_id,
            ),
        )
        if cur.rowcount > 0:
            restored_count += 1

    direction = str(entry["direction"])
    merchant_key = str(entry["merchant_key"] or "")
    prev_rule_cat = entry["previous_rule_category_id"]

    if direction in ("right", "left") and merchant_key:
        if prev_rule_cat and str(prev_rule_cat) in valid_cat_ids:
            now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            conn.execute(
                """
                INSERT INTO merchant_rules (merchant_key, category_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(merchant_key) DO UPDATE SET
                    category_id = excluded.category_id,
                    updated_at = excluded.updated_at
                """,
                (merchant_key, str(prev_rule_cat), now_iso),
            )
        else:
            conn.execute(
                "DELETE FROM merchant_rules WHERE merchant_key = ?",
                (merchant_key,),
            )

    conn.execute("DELETE FROM swipe_history WHERE id = ?", (entry["id"],))
    return str(entry["tx_id"]), direction, restored_count
