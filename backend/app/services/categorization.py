import json
import re
import sqlite3
from datetime import datetime, timezone

from app.models import CategoryBadge
from app.services.income import (
    INCOME_SOURCE_COLORS,
    get_income_source_label,
    set_manual_income_label,
)

MAX_SWIPE_HISTORY = 50

MULTI_PURPOSE_MERCHANTS = ("amazon", "amzn", "target", "walmart", "costco", "sam's club")
AMBIGUOUS_PAYMENT_CHANNELS = ("zelle", "venmo", "check")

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

UserCategoryHistory = tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]


_ZELLE_WORD_RE = re.compile(r"\bzelle\b", re.IGNORECASE)

# Labeled confirmation/reference segments that appear either inline or at the end of Zelle descriptions,
# e.g. "Conf# 9f8e7d6c5;", "Confirmation #ABC123", "Ref #PP012345678", "Trace# 881234", "ID# 12345".
_ZELLE_LABELED_REF_RE = re.compile(
    r"(?:^|[\s,;:\-\(]+)"
    r"(?:"
    r"(?:conf(?:irmation)?|ref(?:erence)?|trace|txn|tx)\s*(?:#|no\.?|num(?:ber)?|:)?\s*[#:]?\s*[A-Za-z0-9][A-Za-z0-9\-_]{2,}"
    r"|"
    r"id\s*(?:[#:]\s*[A-Za-z0-9][A-Za-z0-9\-_]{2,}|\s+(?=[A-Za-z0-9\-_]*\d)[A-Za-z0-9\-_]{4,})"
    r")"
    r"(?:[\s,;:\)\-]+|$)",
    re.IGNORECASE,
)

# Trailing dates such as "on 08/19", "on 08/19/2026", "08/19", "2026-08-19".
_ZELLE_TRAILING_DATE_RE = re.compile(
    r"(?:[\s,\-]+(?:on\s+)?)?(?:\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{4}-\d{2}-\d{2})\s*$",
    re.IGNORECASE,
)

# Trailing confirmation token attached directly onto the final word via -, *, or # (e.g. "DOE-21495820193", "DOE#9a8b7c").
_ZELLE_ATTACHED_SUFFIX_RE = re.compile(r"(?<=[A-Za-z])([\-*#])([A-Za-z0-9]{4,})$")

_ORDINAL_TOKEN_RE = re.compile(r"^\d+(?:st|nd|rd|th)$", re.IGNORECASE)

_ZELLE_BOILERPLATE_TOKENS = frozenset({
    "quickpay",
    "with",
    "zelle",
    "payment",
    "payments",
    "transfer",
    "send",
    "sent",
    "received",
    "from",
    "to",
    "by",
    "via",
    "for",
    "on",
    "pay",
    "money",
    "p2p",
    "instant",
})

# Unambiguous bank / Zelle network FI confirmation prefixes (even if the random suffix has 0 digits by chance).
_ZELLE_BANK_CODE_PREFIXES = ("jpm", "wfct", "wfc", "ews", "pp0")


def _has_non_boilerplate_zelle_content(text: str) -> bool:
    """Ensure stripping a Zelle reference token never removes the only payee identifier."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return any(w not in _ZELLE_BOILERPLATE_TOKENS for w in words)


def _is_zelle_reference_token(token: str) -> bool:
    """Return True if a trailing Zelle token looks like a bank confirmation/reference ID rather than a payee name."""
    raw = token.strip().strip(".,;:")
    if not raw:
        return False

    if (raw.startswith("(") and raw.endswith(")")) or (raw.startswith("[") and raw.endswith("]")):
        raw = raw[1:-1].strip()
        if not raw:
            return False

    if raw[0] in ("#", "*"):
        body = raw[1:]
        return len(body) >= 3 and bool(re.fullmatch(r"[A-Za-z0-9\-_]+", body))

    compact = re.sub(r"[\-_]", "", raw)
    if not compact or not compact.isalnum():
        return False

    lower = compact.lower()
    if _ORDINAL_TOKEN_RE.match(lower):
        return False

    if compact.isdigit():
        return len(compact) >= 3

    if any(ch.isdigit() for ch in compact) and len(compact) >= 4:
        return True

    if len(lower) >= 7 and lower.startswith(_ZELLE_BANK_CODE_PREFIXES):
        return True

    if compact.isalpha():
        vowels = sum(1 for ch in lower if ch in "aeiouy")
        if len(lower) >= 7 and vowels == 0:
            return True
        if len(lower) >= 9 and vowels <= 1:
            return True

    return False


def clean_zelle_merchant_name(merchant_name: str | None) -> str:
    """Strip bank-appended confirmation/reference strings from Zelle descriptions while preserving the payee."""
    original = re.sub(r"\s+", " ", (merchant_name or "").strip())
    if not original or not _ZELLE_WORD_RE.search(original):
        return original

    cleaned = original

    without_labeled = re.sub(r"\s+", " ", _ZELLE_LABELED_REF_RE.sub(" ", cleaned)).strip(" -–—,:;/")
    if without_labeled and _has_non_boilerplate_zelle_content(without_labeled):
        cleaned = without_labeled

    for _ in range(4):
        prev = cleaned

        candidate = _ZELLE_TRAILING_DATE_RE.sub("", cleaned).strip(" -–—,:;/")
        if candidate != cleaned and candidate and _has_non_boilerplate_zelle_content(candidate):
            cleaned = candidate

        attached = _ZELLE_ATTACHED_SUFFIX_RE.search(cleaned)
        if attached:
            sep, suffix = attached.group(1), attached.group(2)
            if sep in ("#", "*") or _is_zelle_reference_token(suffix):
                candidate = cleaned[: attached.start()].strip(" -–—,:;/")
                if candidate and _has_non_boilerplate_zelle_content(candidate):
                    cleaned = candidate

        parts = cleaned.split()
        if len(parts) >= 2 and _is_zelle_reference_token(parts[-1]):
            candidate = " ".join(parts[:-1]).strip(" -–—,:;/")
            if candidate and _has_non_boilerplate_zelle_content(candidate):
                cleaned = candidate

        if cleaned == prev:
            break

    return re.sub(r"\s+", " ", cleaned).strip() or original


def normalize_merchant_key(merchant_name: str | None) -> str:
    """Normalize merchant names consistently for same-merchant matching, rules, and recurring grouping."""
    cleaned = clean_zelle_merchant_name(merchant_name)
    return re.sub(r"\s+", " ", cleaned.strip().lower())


def should_default_bulk_merchant(merchant_name: str | None, payment_channel: str | None) -> bool:
    """Return False for multi-purpose stores and P2P/check channels where one rule would misclassify."""
    channel = (payment_channel or "").strip().lower()
    if channel in AMBIGUOUS_PAYMENT_CHANNELS:
        return False
    merchant_key = normalize_merchant_key(merchant_name)
    if not merchant_key:
        return False
    if any(token in merchant_key for token in MULTI_PURPOSE_MERCHANTS):
        return False
    return True


def build_user_category_history(conn: sqlite3.Connection, user_id: str) -> UserCategoryHistory:
    """Aggregate a user's 100%-confirmed expenses by merchant and bank category code for smarter ranking."""
    rows = conn.execute(
        """
        SELECT merchant_name, bank_category_code, category_id
        FROM transactions
        WHERE user_id = ?
          AND is_transfer = 0
          AND is_income = 0
          AND category_confidence = 100
        """,
        (user_id,),
    ).fetchall()

    by_merchant: dict[str, dict[str, int]] = {}
    by_bank_code: dict[str, dict[str, int]] = {}
    for r in rows:
        cat_id = str(r["category_id"])
        m_key = normalize_merchant_key(r["merchant_name"])
        if m_key:
            bucket = by_merchant.setdefault(m_key, {})
            bucket[cat_id] = bucket.get(cat_id, 0) + 1
        code = str(r["bank_category_code"] or "").strip().lower()
        if code:
            c_bucket = by_bank_code.setdefault(code, {})
            c_bucket[cat_id] = c_bucket.get(cat_id, 0) + 1

    return by_merchant, by_bank_code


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
    history: UserCategoryHistory | None = None,
) -> list[CategoryBadge]:
    """Rank remaining non-excluded categories using confirmed user history first, then affinity hints."""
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

    merchant_key = normalize_merchant_key(tx_row["merchant_name"])
    bank_code = str(tx_row["bank_category_code"] or "").strip().lower()
    merchant_counts = history[0].get(merchant_key, {}) if (history and merchant_key) else {}
    code_counts = history[1].get(bank_code, {}) if (history and bank_code) else {}

    def sort_key(cat: sqlite3.Row) -> tuple[int, int, int, int, str]:
        cat_id = str(cat["id"])
        name_lower = str(cat["name"]).lower()
        m_hits = merchant_counts.get(cat_id, 0)
        c_hits = code_counts.get(cat_id, 0)
        try:
            affinity_idx = priority_names.index(name_lower)
        except ValueError:
            affinity_idx = len(priority_names) + 100

        if m_hits > 0:
            return (0, -m_hits, affinity_idx, int(cat["sort_order"]), name_lower)
        if c_hits > 0:
            return (1, -c_hits, affinity_idx, int(cat["sort_order"]), name_lower)
        if affinity_idx < len(priority_names):
            return (2, affinity_idx, 0, int(cat["sort_order"]), name_lower)
        return (3, 0, 0, int(cat["sort_order"]), name_lower)

    ranked = sorted(candidates, key=sort_key)
    return [CategoryBadge(id=c["id"], name=c["name"], color=c["color"]) for c in ranked]


def get_next_plausible_category(
    tx_row: sqlite3.Row,
    all_categories: list[sqlite3.Row],
    history: UserCategoryHistory | None = None,
) -> tuple[CategoryBadge | None, int]:
    """Return (next_plausible_category, count_of_other_unrejected_candidates)."""
    rejected = set(parse_rejected_ids(tx_row["rejected_category_ids"]))
    excluded = rejected | {str(tx_row["category_id"])}
    ranked = rank_plausible_categories(tx_row, all_categories, excluded, history=history)
    if not ranked:
        return None, 0
    return ranked[0], len(ranked)


def get_swipe_history_count(conn: sqlite3.Connection, user_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM swipe_history WHERE user_id = ?", (user_id,)
    ).fetchone()
    return int(row["cnt"]) if row else 0


def _snapshot_tx(row: sqlite3.Row) -> dict[str, object]:
    keys = set(row.keys())
    snap: dict[str, object] = {
        "id": str(row["id"]),
        "category_id": str(row["category_id"]),
        "category_confidence": int(row["category_confidence"]),
        "rejected_category_ids": str(row["rejected_category_ids"] or "[]"),
        "last_reviewed_at": row["last_reviewed_at"],
    }
    if "is_income" in keys:
        snap["is_income"] = int(row["is_income"])
        snap["income_source"] = str(row["income_source"] or "")
        snap["income_locked"] = int(row["income_locked"])
    return snap


def _record_swipe_history(
    conn: sqlite3.Connection,
    user_id: str,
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
            user_id, tx_id, direction, merchant_key, affected_snapshots, previous_rule_category_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            tx_id,
            direction,
            merchant_key,
            json.dumps(snapshots),
            previous_rule_category_id,
            now_iso,
        ),
    )
    # Keep only the latest MAX_SWIPE_HISTORY undo entries per user.
    conn.execute(
        """
        DELETE FROM swipe_history
        WHERE user_id = ?
          AND id NOT IN (
            SELECT id FROM swipe_history WHERE user_id = ? ORDER BY id DESC LIMIT ?
        )
        """,
        (user_id, user_id, MAX_SWIPE_HISTORY),
    )


def _find_unverified_same_merchant_siblings(
    conn: sqlite3.Connection,
    user_id: str,
    primary_tx_id: str,
    merchant_key: str,
) -> list[sqlite3.Row]:
    if not merchant_key:
        return []
    candidates = conn.execute(
        """
        SELECT id, merchant_name, category_id, category_confidence, rejected_category_ids, last_reviewed_at
        FROM transactions
        WHERE user_id = ?
          AND id != ?
          AND is_transfer = 0
          AND is_income = 0
          AND category_confidence < 100
        """,
        (user_id, primary_tx_id),
    ).fetchall()
    return [r for r in candidates if normalize_merchant_key(r["merchant_name"]) == merchant_key]


def apply_swipe_decision(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    direction: str,
    presented_alternative_id: str | None = None,
    apply_to_same_merchant: bool = True,
) -> tuple[sqlite3.Row, CategoryBadge, list[str], bool, int, list[str]]:
    """Apply Right / Left / Down swipe decision to a user's transaction in SQLite."""
    tx = conn.execute(
        "SELECT * FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id)
    ).fetchone()
    if not tx:
        raise KeyError("Transaction not found.")
    if bool(tx["is_transfer"]) or bool(tx["is_income"]):
        raise ValueError("Transfers and income transactions cannot be swiped.")

    all_cats = conn.execute(
        "SELECT id, name, color, sort_order FROM categories WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
        (user_id,),
    ).fetchall()
    cat_by_id = {c["id"]: c for c in all_cats}
    history = build_user_category_history(conn, user_id)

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
        alt_badge, _ = get_next_plausible_category(tx, all_cats, history=history)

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

        siblings = (
            _find_unverified_same_merchant_siblings(conn, user_id, tx_id, merchant_key)
            if apply_to_same_merchant
            else []
        )
        snapshots = [_snapshot_tx(tx)] + [_snapshot_tx(s) for s in siblings]
        affected_ids = [str(snap["id"]) for snap in snapshots]

        prev_rule_cat: str | None = None
        recorded_merchant_key = ""
        if apply_to_same_merchant and merchant_key:
            recorded_merchant_key = merchant_key
            rule_row = conn.execute(
                "SELECT category_id FROM merchant_rules WHERE user_id = ? AND merchant_key = ?",
                (user_id, merchant_key),
            ).fetchone()
            if rule_row:
                prev_rule_cat = str(rule_row["category_id"])

        # Update primary transaction.
        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, category_confidence = 100,
                rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (chosen_badge.id, json.dumps(cleaned_rejected), now_iso, tx_id, user_id),
        )

        # Propagate 100% confidence & chosen category to unverified same-merchant siblings when opted in.
        for sibling in siblings:
            conn.execute(
                """
                UPDATE transactions
                SET category_id = ?, category_confidence = 100,
                    rejected_category_ids = '[]', last_reviewed_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (chosen_badge.id, now_iso, sibling["id"], user_id),
            )

        # Persist per-user merchant rule when opted in so future synced transactions arrive at 100%.
        if apply_to_same_merchant and merchant_key:
            conn.execute(
                """
                INSERT INTO merchant_rules (user_id, merchant_key, category_id, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, merchant_key) DO UPDATE SET
                    category_id = excluded.category_id,
                    updated_at = excluded.updated_at
                """,
                (user_id, merchant_key, chosen_badge.id, now_iso),
            )

        _record_swipe_history(
            conn=conn,
            user_id=user_id,
            tx_id=tx_id,
            direction=direction,
            merchant_key=recorded_merchant_key,
            snapshots=snapshots,
            previous_rule_category_id=prev_rule_cat,
            now_iso=now_iso,
        )

        return (
            conn.execute(
                "SELECT * FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id)
            ).fetchone(),
            chosen_badge,
            cleaned_rejected,
            False,
            len(snapshots),
            affected_ids,
        )

    if direction == "down":
        # Mark BOTH presented categories wrong for this transaction only.
        snapshots = [_snapshot_tx(tx)]
        new_rejected = list(rejected)
        if current_cat_id not in new_rejected:
            new_rejected.append(current_cat_id)
        if alt_badge and alt_badge.id not in new_rejected:
            new_rejected.append(alt_badge.id)

        remaining = rank_plausible_categories(tx, all_cats, set(new_rejected), history=history)
        if remaining:
            next_assigned = remaining[0]
        else:
            cycle_reset = True
            new_rejected = []
            fallback_ranked = rank_plausible_categories(
                tx, all_cats, {current_cat_id}, history=history
            )
            if fallback_ranked:
                next_assigned = fallback_ranked[0]
            else:
                cur_row = cat_by_id[current_cat_id]
                next_assigned = CategoryBadge(
                    id=cur_row["id"], name=cur_row["name"], color=cur_row["color"]
                )

        conn.execute(
            """
            UPDATE transactions
            SET category_id = ?, rejected_category_ids = ?, last_reviewed_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (next_assigned.id, json.dumps(new_rejected), now_iso, tx_id, user_id),
        )

        _record_swipe_history(
            conn=conn,
            user_id=user_id,
            tx_id=tx_id,
            direction="down",
            merchant_key="",
            snapshots=snapshots,
            previous_rule_category_id=None,
            now_iso=now_iso,
        )

        return (
            conn.execute(
                "SELECT * FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id)
            ).fetchone(),
            next_assigned,
            new_rejected,
            cycle_reset,
            1,
            [tx_id],
        )

    if direction == "income":
        # Mark this single transaction as Income (auto-inferring income_source) and lock it.
        snapshots = [_snapshot_tx(tx)]
        set_manual_income_label(conn, user_id, tx_id, is_income=True)
        conn.execute(
            "UPDATE transactions SET last_reviewed_at = ? WHERE id = ? AND user_id = ?",
            (now_iso, tx_id, user_id),
        )
        _record_swipe_history(
            conn=conn,
            user_id=user_id,
            tx_id=tx_id,
            direction="income",
            merchant_key="",
            snapshots=snapshots,
            previous_rule_category_id=None,
            now_iso=now_iso,
        )
        updated_row = conn.execute(
            "SELECT * FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id)
        ).fetchone()
        resolved_source = str(updated_row["income_source"] or "other_income")
        income_badge = CategoryBadge(
            id=f"income:{resolved_source}",
            name=get_income_source_label(resolved_source) or "Income",
            color=INCOME_SOURCE_COLORS.get(resolved_source, "#34C759"),
        )
        return (
            updated_row,
            income_badge,
            rejected,
            False,
            1,
            [tx_id],
        )

    raise ValueError(f"Unsupported swipe direction: {direction}")


def recover_last_swipe(conn: sqlite3.Connection, user_id: str) -> tuple[str, str, int]:
    """Undo the most recent swipe for this user, restoring all affected transactions and merchant rules."""
    entry = conn.execute(
        "SELECT * FROM swipe_history WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    if not entry:
        raise LookupError("No swipe to recover.")

    user_cats = conn.execute(
        "SELECT id, name, is_default_other FROM categories WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    valid_cat_ids = {str(r["id"]) for r in user_cats}
    default_other = next(
        (str(r["id"]) for r in user_cats if r["is_default_other"] or str(r["name"]).lower() == "other"),
        None,
    )
    fallback_cat_id = default_other or (next(iter(valid_cat_ids)) if valid_cat_ids else "cat_other")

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
        if "is_income" in snap:
            cur = conn.execute(
                """
                UPDATE transactions
                SET category_id = ?, category_confidence = ?,
                    rejected_category_ids = ?, last_reviewed_at = ?,
                    is_income = ?, income_source = ?, income_locked = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    cat_id,
                    int(snap["category_confidence"]),
                    str(snap.get("rejected_category_ids") or "[]"),
                    snap.get("last_reviewed_at"),
                    int(snap["is_income"]),
                    str(snap.get("income_source") or ""),
                    int(snap.get("income_locked") or 0),
                    snap_tx_id,
                    user_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                UPDATE transactions
                SET category_id = ?, category_confidence = ?,
                    rejected_category_ids = ?, last_reviewed_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    cat_id,
                    int(snap["category_confidence"]),
                    str(snap.get("rejected_category_ids") or "[]"),
                    snap.get("last_reviewed_at"),
                    snap_tx_id,
                    user_id,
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
                INSERT INTO merchant_rules (user_id, merchant_key, category_id, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, merchant_key) DO UPDATE SET
                    category_id = excluded.category_id,
                    updated_at = excluded.updated_at
                """,
                (user_id, merchant_key, str(prev_rule_cat), now_iso),
            )
        else:
            conn.execute(
                "DELETE FROM merchant_rules WHERE user_id = ? AND merchant_key = ?",
                (user_id, merchant_key),
            )

    conn.execute(
        "DELETE FROM swipe_history WHERE id = ? AND user_id = ?", (entry["id"], user_id)
    )
    return str(entry["tx_id"]), direction, restored_count
