import json
import sqlite3
from datetime import datetime, timezone

from app.models import CategoryBadge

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


def apply_swipe_decision(
    conn: sqlite3.Connection,
    tx_id: str,
    direction: str,
    presented_alternative_id: str | None = None,
) -> tuple[sqlite3.Row, CategoryBadge, list[str], bool]:
    """Apply Right / Left / Down swipe decision to a transaction in SQLite.

    - right: Confirm current category -> confidence = 100.
    - left:  Switch to next plausible category -> confidence = 100.
    - down:  Mark both presented categories wrong, assign next plausible remaining
             category, KEEP existing confidence score, and stamp last_reviewed_at
             so the transaction moves to the back of the queue for later review.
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
    cycle_reset = False

    # Determine the alternative category that was presented on the left of the card.
    alt_badge: CategoryBadge | None = None
    if presented_alternative_id and presented_alternative_id in cat_by_id and presented_alternative_id != current_cat_id:
        alt_row = cat_by_id[presented_alternative_id]
        alt_badge = CategoryBadge(id=alt_row["id"], name=alt_row["name"], color=alt_row["color"])
    else:
        alt_badge, _ = get_next_plausible_category(tx, all_cats)

    if direction == "right":
        # Current category is correct -> 100% confidence.
        conn.execute(
            """
            UPDATE transactions
            SET category_confidence = 100, last_reviewed_at = ?
            WHERE id = ?
            """,
            (now_iso, tx_id),
        )
        chosen = cat_by_id[current_cat_id]
        return (
            conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone(),
            CategoryBadge(id=chosen["id"], name=chosen["name"], color=chosen["color"]),
            rejected,
            False,
        )

    if direction == "left":
        if not alt_badge:
            raise ValueError("No alternative category is available to select.")
        new_cat_id = alt_badge.id
        # Remove newly chosen category from rejected list if somehow present.
        cleaned_rejected = [cid for cid in rejected if cid != new_cat_id]
        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, category_confidence = 100,
                rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (new_cat_id, json.dumps(cleaned_rejected), now_iso, tx_id),
        )
        return (
            conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone(),
            alt_badge,
            cleaned_rejected,
            False,
        )

    if direction == "down":
        # Mark BOTH presented categories wrong for this transaction.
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
                next_assigned = CategoryBadge(id=cur_row["id"], name=cur_row["name"], color=cur_row["color"])

        # Keep category_confidence unchanged and stamp last_reviewed_at so it queues for later.
        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (next_assigned.id, json.dumps(new_rejected), now_iso, tx_id),
        )
        return (
            conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone(),
            next_assigned,
            new_rejected,
            cycle_reset,
        )

    raise ValueError(f"Unsupported swipe direction: {direction}")
