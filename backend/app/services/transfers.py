"""Rigid 1-to-1 paired internal transfer and same-card perk/refund offset engine.

Policy (Option B — 100% Pure Rigid Pairing):
- Never auto-mark any transaction `is_transfer = 1` unless its exact opposite-amount partner
  (`round(a.amount + b.amount, 2) == 0.00`) exists in SpendLedger for the same user.
- Pass 1 (`cross_account`, ±7 days): pairs transfers & credit card bill payments across two
  different accounts (e.g. Checking -> Credit Card payment, Checking <-> Savings).
- Pass 2 (`same_card_offset`, -2 to +30 days): pairs exact-offset statement credits / perks /
  full refunds on the same credit card (e.g. +$209 CLEAR <-> -$209 AMEX CLEAR CREDIT), while
  explicitly ignoring credit card bill payment descriptions so an unlinked checking payment
  never cancels out an unrelated purchase.
- Pass 3 (`same_account_offset`, -2 to +30 days): pairs exact reversals/refunds on the same
  depository account when merchant keywords overlap or an explicit reversal cue is present.
- Manual overrides (manual pair, manual unpair, or manual toggle) set `transfer_locked = 1`
  so future syncs and reconciliations respect the user's explicit choice.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

CROSS_ACCOUNT_WINDOW_DAYS = 7
SAME_ACCOUNT_MAX_BEFORE_DAYS = 2
SAME_ACCOUNT_MAX_AFTER_DAYS = 30
MANUAL_CANDIDATE_WINDOW_DAYS = 45

_TOKEN_RE = re.compile(r"[a-z]{3,}")

_STOP_TOKENS: frozenset[str] = frozenset(
    {
        "amex",
        "american",
        "express",
        "card",
        "credit",
        "debit",
        "statement",
        "platinum",
        "gold",
        "chase",
        "bilt",
        "visa",
        "mastercard",
        "purchase",
        "payment",
        "online",
        "mobile",
        "pos",
        "ach",
        "www",
        "com",
        "inc",
        "llc",
        "corp",
        "usa",
        "the",
        "and",
        "for",
        "from",
        "with",
        "fee",
        "reimbursement",
        "refund",
        "return",
        "returned",
        "reversal",
        "reversed",
        "adjustment",
        "reward",
        "rewards",
        "benefit",
        "perk",
        "offer",
        "member",
        "membership",
        "annual",
        "monthly",
        "check",
        "checking",
        "savings",
        "bank",
        "account",
        "transfer",
        "auto",
        "autopay",
        "thank",
        "you",
        "bill",
        "pay",
        "store",
        "shop",
        "total",
        "everyday",
        "demo",
        "fake",
        "financial",
        "reserve",
        "direct",
        "deposit",
        "withdrawal",
        "electronic",
        "digital",
        "service",
        "services",
    }
)

_CARD_BILL_PAYMENT_PHRASES: tuple[str, ...] = (
    "automatic payment",
    "autopay",
    "online payment",
    "mobile payment",
    "payment - thank",
    "payment thank you",
    "electronic payment",
    "epayment",
    "e-payment",
    "bill pay",
    "billpay",
    "payment received",
    "ach payment",
    "ach pmt",
    "card payment",
    "credit crd",
    "credit card pay",
    "pay by phone",
    "web payment",
    "phone payment",
)

_PERK_OR_REFUND_PHRASES: tuple[str, ...] = (
    "reimbursement",
    "refund",
    "reversal",
    "returned",
    "statement credit",
    "perk",
    "cashback",
    "cash back",
    "reward",
    "offer credit",
    "clear credit",
    "airline credit",
    "hotel credit",
    "digital entertainment",
    "saks",
    "uber cash",
    "resy credit",
    "walmart+ credit",
    "amex credit",
    "platinum credit",
    "credit adjustment",
)

_BANK_TRANSFER_PHRASES: tuple[str, ...] = (
    "transfer",
    "trnsfr",
    "xfer",
    "internal",
    "savings",
    "checking",
    "online banking",
    "sweep",
    "wire",
    "amex epayment",
    "american express",
    "chase card",
    "bilt card",
    "citi card",
    "capital one",
    "discover card",
    "apple card",
    "barclays",
    "wells fargo card",
    "bank of america",
)

_DEPOSITORY_REVERSAL_PHRASES: tuple[str, ...] = (
    "reversal",
    "reversed",
    "refund",
    "return",
    "returned",
    "nsf",
    "bounced",
    "rejected",
    "cancelled",
    "canceled",
    "void",
    "adjustment",
    "reimbursement",
    "chargeback",
)

_INSTITUTION_ALIASES: dict[str, tuple[str, ...]] = {
    "american express": ("amex", "american express"),
    "bank of america": ("bofa", "boa", "bank of america"),
    "wells fargo": ("wells fargo", "wellsfargo"),
    "capital one": ("capital one", "capone"),
    "jpmorgan": ("chase", "jpmorgan"),
    "chase": ("chase",),
    "bilt": ("bilt",),
    "citibank": ("citi", "citibank"),
    "citi": ("citi",),
    "discover": ("discover",),
    "schwab": ("schwab",),
    "fidelity": ("fidelity",),
    "ally": ("ally",),
    "sofi": ("sofi",),
    "marcus": ("marcus",),
}


@dataclass(frozen=True)
class _TxNode:
    id: str
    account_id: str
    account_type: str
    account_name: str
    institution_name: str
    tx_date: date
    cents: int
    payment_channel: str
    merchant_name: str
    raw_description: str
    bank_category_code: str
    bank_category_label: str
    haystack: str
    keywords: frozenset[str]
    is_transfer: int
    transfer_pair_id: str | None
    transfer_match_type: str


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _extract_keywords(text: str) -> frozenset[str]:
    return frozenset(tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOP_TOKENS)


def _is_card_bill_payment(tx: _TxNode) -> bool:
    code = tx.bank_category_code.upper()
    label = tx.bank_category_label.upper()
    if "CREDIT_CARD_PAYMENT" in code or "CREDIT_CARD_PAYMENT" in label:
        return True
    return any(phrase in tx.haystack for phrase in _CARD_BILL_PAYMENT_PHRASES)


def _looks_like_perk_or_refund(tx: _TxNode) -> bool:
    if _is_card_bill_payment(tx):
        return False
    if any(phrase in tx.haystack for phrase in _PERK_OR_REFUND_PHRASES):
        return True
    if (
        tx.cents < 0
        and "credit" in tx.haystack
        and "credit card" not in tx.haystack
        and "credit crd" not in tx.haystack
        and "payment" not in tx.haystack
        and "transfer" not in tx.haystack
    ):
        return True
    return False


def _has_bank_transfer_cue(tx: _TxNode) -> bool:
    if _is_card_bill_payment(tx):
        return True
    code = tx.bank_category_code.upper()
    label = tx.bank_category_label.upper()
    if any(
        tag in code or tag in label
        for tag in (
            "TRANSFER_OUT",
            "TRANSFER_IN",
            "LOAN_PAYMENTS",
            "ACCOUNT_TRANSFER",
            "CREDIT_CARD_PAYMENT",
            "INTERNAL_ACCOUNT_TRANSFER",
        )
    ):
        return True
    return any(phrase in tx.haystack for phrase in _BANK_TRANSFER_PHRASES)


def _mentions_partner_institution(tx: _TxNode, partner: _TxNode) -> bool:
    partner_inst_lower = partner.institution_name.lower()
    for key, aliases in _INSTITUTION_ALIASES.items():
        if key in partner_inst_lower and any(alias in tx.haystack for alias in aliases):
            return True
    partner_tokens = _extract_keywords(f"{partner.institution_name} {partner.account_name}")
    if not partner_tokens:
        return False
    tx_tokens = frozenset(_TOKEN_RE.findall(tx.haystack))
    return bool(partner_tokens & tx_tokens)


def _shared_keywords(a: _TxNode, b: _TxNode) -> frozenset[str]:
    return a.keywords & b.keywords


def _has_same_depository_reversal_cue(debit: _TxNode, credit: _TxNode) -> bool:
    if _shared_keywords(debit, credit):
        return True
    return any(phrase in credit.haystack for phrase in _DEPOSITORY_REVERSAL_PHRASES)


def _is_eligible_cross_account(debit: _TxNode, credit: _TxNode) -> bool:
    """Return True if a cross-account opposite-amount pair is a legitimate transfer/payment."""
    if debit.account_id == credit.account_id:
        return False

    # Case 1: Checking/Savings outflow paying a Credit Card bill
    if debit.account_type == "depository" and credit.account_type == "credit":
        if debit.payment_channel in ("zelle", "venmo"):
            return False
        if _looks_like_perk_or_refund(credit):
            return False
        return (
            _is_card_bill_payment(debit)
            or _is_card_bill_payment(credit)
            or _has_bank_transfer_cue(debit)
            or _mentions_partner_institution(debit, credit)
            or _mentions_partner_institution(credit, debit)
        )

    # Case 2: Rare credit-balance refund from Credit Card back to Checking/Savings
    if debit.account_type == "credit" and credit.account_type == "depository":
        if _looks_like_perk_or_refund(debit):
            return False
        return (
            _is_card_bill_payment(debit)
            or _is_card_bill_payment(credit)
            or _mentions_partner_institution(debit, credit)
            or _mentions_partner_institution(credit, debit)
            or (_has_bank_transfer_cue(debit) and _has_bank_transfer_cue(credit))
        )

    # Case 3: Bank-to-bank transfer (Checking <-> Checking / Savings)
    if debit.account_type == "depository" and credit.account_type == "depository":
        return bool(
            _has_bank_transfer_cue(debit)
            or _has_bank_transfer_cue(credit)
            or _mentions_partner_institution(debit, credit)
            or _mentions_partner_institution(credit, debit)
            or _shared_keywords(debit, credit)
        )

    # Case 4: Credit <-> Credit (balance transfer only when explicitly cued)
    if debit.account_type == "credit" and credit.account_type == "credit":
        if _looks_like_perk_or_refund(credit):
            return False
        return (
            _is_card_bill_payment(debit)
            or _is_card_bill_payment(credit)
            or _mentions_partner_institution(debit, credit)
            or _mentions_partner_institution(credit, debit)
        )

    return False


class TransferPairConflictError(RuntimeError):
    """Raised when attempting to pair a transaction that is already paired with another one."""


def _cleanup_broken_pairs(conn: sqlite3.Connection, user_id: str) -> int:
    """Clear any self-pairs, duplicate transfer_pair_id pointers, or asymmetric/broken pairs."""
    rows = conn.execute(
        """
        SELECT t.id, t.transfer_pair_id, t.transfer_locked,
               p.id AS partner_exists, p.transfer_pair_id AS partner_back_ref,
               p.transfer_locked AS partner_locked
        FROM transactions t
        LEFT JOIN transactions p
          ON p.id = t.transfer_pair_id AND p.user_id = t.user_id
        WHERE t.user_id = ?
          AND t.transfer_pair_id IS NOT NULL
        """,
        (user_id,),
    ).fetchall()

    # Count how many rows reference each transfer_pair_id (defensive check for legacy/corrupt data).
    ref_counts: dict[str, int] = defaultdict(int)
    for r in rows:
        ref_counts[r["transfer_pair_id"]] += 1

    cleaned = 0
    for r in rows:
        is_self_pair = r["transfer_pair_id"] == r["id"]
        is_duplicate_target = ref_counts[r["transfer_pair_id"]] > 1
        is_broken_symmetry = r["partner_exists"] is None or r["partner_back_ref"] != r["id"]
        if is_self_pair or is_duplicate_target or is_broken_symmetry:
            conn.execute(
                """
                UPDATE transactions
                SET is_transfer = 0,
                    transfer_pair_id = NULL,
                    transfer_match_type = '',
                    transfer_locked = 0
                WHERE id = ? AND user_id = ?
                """,
                (r["id"], user_id),
            )
            cleaned += 1
        elif bool(r["transfer_locked"]) != bool(r["partner_locked"]):
            # Keep pair lock state strictly symmetric so neither half can be re-paired alone.
            conn.execute(
                """
                UPDATE transactions
                SET transfer_locked = 1
                WHERE user_id = ? AND id IN (?, ?)
                """,
                (user_id, r["id"], r["transfer_pair_id"]),
            )
    return cleaned


def reconcile_transfer_pairs(conn: sqlite3.Connection, user_id: str) -> dict[str, int]:
    """Recompute rigid 1-to-1 transfer & offset pairs for all unlocked transactions of a user.

    Guarantees every transaction participates in at most ONE symmetric pair (no duplicate pairing).
    Returns counts of matched pairs by type and rows cleared.
    """
    broken_cleared = _cleanup_broken_pairs(conn, user_id)

    # Any transaction locked by the user (or paired with a locked transaction) is off-limits.
    locked_rows = conn.execute(
        """
        SELECT id, transfer_pair_id
        FROM transactions
        WHERE user_id = ? AND transfer_locked = 1
        """,
        (user_id,),
    ).fetchall()
    reserved_ids: set[str] = set()
    for lr in locked_rows:
        reserved_ids.add(lr["id"])
        if lr["transfer_pair_id"]:
            reserved_ids.add(lr["transfer_pair_id"])

    rows = conn.execute(
        """
        SELECT
            t.id, t.account_id, t.date, t.amount, t.payment_channel,
            t.merchant_name, t.raw_description,
            t.bank_category_code, t.bank_category_label,
            t.is_transfer, t.transfer_pair_id, t.transfer_match_type,
            a.type AS account_type, a.name AS account_name,
            i.name AS institution_name
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        JOIN institutions i ON i.id = a.institution_id
        WHERE t.user_id = ?
          AND t.transfer_locked = 0
        """,
        (user_id,),
    ).fetchall()

    nodes: list[_TxNode] = []
    debits_by_abs: dict[int, list[_TxNode]] = defaultdict(list)
    credits_by_abs: dict[int, list[_TxNode]] = defaultdict(list)
    unparseable_ids: list[str] = []

    for r in rows:
        if r["id"] in reserved_ids:
            continue
        cents = round(float(r["amount"]) * 100)
        tx_date = _parse_iso_date(r["date"])
        if cents == 0 or tx_date is None:
            if r["is_transfer"] or r["transfer_pair_id"] or r["transfer_match_type"]:
                unparseable_ids.append(r["id"])
            continue

        haystack = f"{r['merchant_name']} {r['raw_description']}".lower()
        node = _TxNode(
            id=r["id"],
            account_id=r["account_id"],
            account_type=r["account_type"],
            account_name=r["account_name"],
            institution_name=r["institution_name"],
            tx_date=tx_date,
            cents=cents,
            payment_channel=r["payment_channel"] or "",
            merchant_name=r["merchant_name"] or "",
            raw_description=r["raw_description"] or "",
            bank_category_code=r["bank_category_code"] or "",
            bank_category_label=r["bank_category_label"] or "",
            haystack=haystack,
            keywords=_extract_keywords(haystack),
            is_transfer=int(r["is_transfer"]),
            transfer_pair_id=r["transfer_pair_id"],
            transfer_match_type=r["transfer_match_type"] or "",
        )
        nodes.append(node)
        if cents > 0:
            debits_by_abs[cents].append(node)
        else:
            credits_by_abs[-cents].append(node)

    # Strict 1-to-1 allocation: once an ID enters `used_ids`, it can NEVER be paired again.
    used_ids: set[str] = set(reserved_ids)
    # Map tx_id -> (partner_id, match_type)
    matched: dict[str, tuple[str, str]] = {}
    counts = {
        "cross_account_pairs": 0,
        "same_card_offset_pairs": 0,
        "same_account_offset_pairs": 0,
        "cleared": broken_cleared,
    }

    def _run_pass(
        match_type: str,
        count_key: str,
        edges: list[tuple[tuple[Any, ...], str, str]],
    ) -> None:
        edges.sort(key=lambda item: item[0])
        for _score, d_id, c_id in edges:
            if d_id == c_id or d_id in used_ids or c_id in used_ids:
                continue
            used_ids.add(d_id)
            used_ids.add(c_id)
            matched[d_id] = (c_id, match_type)
            matched[c_id] = (d_id, match_type)
            counts[count_key] += 1

    # --- Pass 1: Cross-account transfers & credit card payments (±7 days) ---
    pass1_edges: list[tuple[tuple[Any, ...], str, str]] = []
    for abs_cents, debits in debits_by_abs.items():
        credits = credits_by_abs.get(abs_cents)
        if not credits:
            continue
        for d in debits:
            for c in credits:
                if d.account_id == c.account_id:
                    continue
                delta = (c.tx_date - d.tx_date).days
                if abs(delta) > CROSS_ACCOUNT_WINDOW_DAYS:
                    continue
                if not _is_eligible_cross_account(d, c):
                    continue
                strong_cue = (
                    0
                    if (
                        _is_card_bill_payment(d)
                        or _is_card_bill_payment(c)
                        or _mentions_partner_institution(d, c)
                        or _mentions_partner_institution(c, d)
                    )
                    else 1
                )
                both_cue = 0 if (_has_bank_transfer_cue(d) and _has_bank_transfer_cue(c)) else 1
                order_penalty = 0 if delta >= 0 else 1
                score = (strong_cue, both_cue, abs(delta), order_penalty, d.id, c.id)
                pass1_edges.append((score, d.id, c.id))
    _run_pass("cross_account", "cross_account_pairs", pass1_edges)

    # --- Pass 2: Same-card offsets (perks & full refunds, -2 to +30 days) ---
    pass2_edges: list[tuple[tuple[Any, ...], str, str]] = []
    for abs_cents, debits in debits_by_abs.items():
        credits = credits_by_abs.get(abs_cents)
        if not credits:
            continue
        for d in debits:
            if d.id in used_ids or d.account_type != "credit":
                continue
            if _is_card_bill_payment(d):
                continue
            for c in credits:
                if c.id in used_ids or c.account_id != d.account_id:
                    continue
                if _is_card_bill_payment(c):
                    continue
                delta = (c.tx_date - d.tx_date).days
                if delta < -SAME_ACCOUNT_MAX_BEFORE_DAYS or delta > SAME_ACCOUNT_MAX_AFTER_DAYS:
                    continue
                has_kw = 0 if _shared_keywords(d, c) else 1
                order_penalty = 0 if delta >= 0 else 1
                score = (has_kw, order_penalty, abs(delta), d.id, c.id)
                pass2_edges.append((score, d.id, c.id))
    _run_pass("same_card_offset", "same_card_offset_pairs", pass2_edges)

    # --- Pass 3: Same-depository offsets (explicit reversals/refunds, -2 to +30 days) ---
    pass3_edges: list[tuple[tuple[Any, ...], str, str]] = []
    for abs_cents, debits in debits_by_abs.items():
        credits = credits_by_abs.get(abs_cents)
        if not credits:
            continue
        for d in debits:
            if d.id in used_ids or d.account_type != "depository":
                continue
            for c in credits:
                if c.id in used_ids or c.account_id != d.account_id:
                    continue
                delta = (c.tx_date - d.tx_date).days
                if delta < -SAME_ACCOUNT_MAX_BEFORE_DAYS or delta > SAME_ACCOUNT_MAX_AFTER_DAYS:
                    continue
                if not _has_same_depository_reversal_cue(d, c):
                    continue
                has_kw = 0 if _shared_keywords(d, c) else 1
                order_penalty = 0 if delta >= 0 else 1
                score = (has_kw, order_penalty, abs(delta), d.id, c.id)
                pass3_edges.append((score, d.id, c.id))
    _run_pass("same_account_offset", "same_account_offset_pairs", pass3_edges)

    # Two-phase persistence so the UNIQUE(user_id, transfer_pair_id) index is NEVER violated
    # even transiently when pairs swap partners after a new transaction arrives.
    # Phase A: Clear unmatched rows and any paired row whose partner is changing.
    for node in nodes:
        pair_info = matched.get(node.id)
        if pair_info is None:
            if node.is_transfer != 0 or node.transfer_pair_id is not None or node.transfer_match_type != "":
                conn.execute(
                    """
                    UPDATE transactions
                    SET is_transfer = 0,
                        transfer_pair_id = NULL,
                        transfer_match_type = ''
                    WHERE id = ? AND user_id = ?
                    """,
                    (node.id, user_id),
                )
                counts["cleared"] += 1
        else:
            partner_id, _match_type = pair_info
            if node.transfer_pair_id is not None and node.transfer_pair_id != partner_id:
                conn.execute(
                    """
                    UPDATE transactions
                    SET transfer_pair_id = NULL
                    WHERE id = ? AND user_id = ?
                    """,
                    (node.id, user_id),
                )

    for tid in unparseable_ids:
        conn.execute(
            """
            UPDATE transactions
            SET is_transfer = 0,
                transfer_pair_id = NULL,
                transfer_match_type = ''
            WHERE id = ? AND user_id = ?
            """,
            (tid, user_id),
        )
        counts["cleared"] += 1

    # Phase B: Write new or updated symmetric 1-to-1 pairs (always excluded from income).
    for node in nodes:
        pair_info = matched.get(node.id)
        if pair_info is None:
            continue
        partner_id, match_type = pair_info
        if (
            node.is_transfer != 1
            or node.transfer_pair_id != partner_id
            or node.transfer_match_type != match_type
        ):
            conn.execute(
                """
                UPDATE transactions
                SET is_transfer = 1,
                    transfer_pair_id = ?,
                    transfer_match_type = ?,
                    is_income = 0,
                    income_source = ''
                WHERE id = ? AND user_id = ?
                """,
                (partner_id, match_type, node.id, user_id),
            )

    counts["total_pairs"] = (
        counts["cross_account_pairs"]
        + counts["same_card_offset_pairs"]
        + counts["same_account_offset_pairs"]
    )
    return counts


def pair_transactions_manually(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    partner_tx_id: str,
) -> None:
    """Manually link two unpaired transactions owned by `user_id` into a locked 1-to-1 pair.

    Raises `TransferPairConflictError` if either transaction is already paired with another
    transaction (strict no-duplicate-pairing rule: unpair first before re-pairing).
    """
    if tx_id == partner_tx_id:
        raise ValueError("Cannot pair a transaction with itself.")

    rows = conn.execute(
        """
        SELECT id, transfer_pair_id, transfer_match_type, transfer_locked
        FROM transactions
        WHERE user_id = ? AND id IN (?, ?)
        """,
        (user_id, tx_id, partner_tx_id),
    ).fetchall()
    by_id = {r["id"]: r for r in rows}
    if tx_id not in by_id or partner_tx_id not in by_id:
        raise KeyError("Transaction not found.")

    a_row = by_id[tx_id]
    b_row = by_id[partner_tx_id]

    # Idempotent if these exact two transactions are already symmetrically paired together.
    if a_row["transfer_pair_id"] == partner_tx_id and b_row["transfer_pair_id"] == tx_id:
        conn.execute(
            """
            UPDATE transactions
            SET is_transfer = 1, transfer_locked = 1, is_income = 0, income_source = ''
            WHERE user_id = ? AND id IN (?, ?)
            """,
            (user_id, tx_id, partner_tx_id),
        )
        return

    # Strict 1-to-1 rule: reject if either transaction is already paired with another transaction.
    if a_row["transfer_pair_id"] is not None or b_row["transfer_pair_id"] is not None:
        raise TransferPairConflictError(
            "One of these transactions is already paired with another transaction. "
            "Unpair it first before creating a new pair."
        )

    # Also verify no third transaction points to either tx_id or partner_tx_id.
    existing_ref = conn.execute(
        """
        SELECT id FROM transactions
        WHERE user_id = ?
          AND transfer_pair_id IN (?, ?)
          AND id NOT IN (?, ?)
        LIMIT 1
        """,
        (user_id, tx_id, partner_tx_id, tx_id, partner_tx_id),
    ).fetchone()
    if existing_ref is not None:
        raise TransferPairConflictError(
            "One of these transactions is already paired with another transaction. "
            "Unpair it first before creating a new pair."
        )

    conn.execute(
        """
        UPDATE transactions
        SET is_transfer = 1,
            transfer_pair_id = ?,
            transfer_match_type = 'manual',
            transfer_locked = 1,
            is_income = 0,
            income_source = ''
        WHERE id = ? AND user_id = ?
        """,
        (partner_tx_id, tx_id, user_id),
    )
    conn.execute(
        """
        UPDATE transactions
        SET is_transfer = 1,
            transfer_pair_id = ?,
            transfer_match_type = 'manual',
            transfer_locked = 1,
            is_income = 0,
            income_source = ''
        WHERE id = ? AND user_id = ?
        """,
        (tx_id, partner_tx_id, user_id),
    )


def unpair_transaction(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    *,
    lock: bool = True,
) -> list[str]:
    """Unpair `tx_id` and its partner symmetrically, locking both as non-transfers by default."""
    row = conn.execute(
        "SELECT id, transfer_pair_id FROM transactions WHERE id = ? AND user_id = ?",
        (tx_id, user_id),
    ).fetchone()
    if not row:
        raise KeyError("Transaction not found.")

    affected: list[str] = [tx_id]
    partner_id = row["transfer_pair_id"]
    if partner_id and partner_id != tx_id:
        affected.append(partner_id)

    reverse_rows = conn.execute(
        "SELECT id FROM transactions WHERE user_id = ? AND transfer_pair_id = ?",
        (user_id, tx_id),
    ).fetchall()
    for rev in reverse_rows:
        if rev["id"] not in affected:
            affected.append(rev["id"])

    lock_val = 1 if lock else 0
    placeholders = ",".join("?" for _ in affected)
    conn.execute(
        f"""
        UPDATE transactions
        SET is_transfer = 0,
            transfer_pair_id = NULL,
            transfer_match_type = '',
            transfer_locked = ?
        WHERE user_id = ? AND id IN ({placeholders})
        """,
        [lock_val, user_id, *affected],
    )
    return affected


def set_manual_transfer_flag(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    is_transfer: bool,
) -> None:
    """Handle explicit checkbox toggling of `is_transfer` while keeping pairs strictly symmetric."""
    if not is_transfer:
        unpair_transaction(conn, user_id, tx_id, lock=True)
        return

    row = conn.execute(
        """
        SELECT id, transfer_pair_id, transfer_match_type
        FROM transactions
        WHERE id = ? AND user_id = ?
        """,
        (tx_id, user_id),
    ).fetchone()
    if not row:
        raise KeyError("Transaction not found.")

    if row["transfer_pair_id"]:
        # Lock BOTH halves symmetrically and exclude both from income.
        conn.execute(
            """
            UPDATE transactions
            SET is_transfer = 1, transfer_locked = 1, is_income = 0, income_source = ''
            WHERE user_id = ? AND id IN (?, ?)
            """,
            (user_id, tx_id, row["transfer_pair_id"]),
        )
    else:
        conn.execute(
            """
            UPDATE transactions
            SET is_transfer = 1,
                transfer_pair_id = NULL,
                transfer_match_type = 'manual',
                transfer_locked = 1,
                is_income = 0,
                income_source = ''
            WHERE id = ? AND user_id = ?
            """,
            (tx_id, user_id),
        )


def find_pair_candidates(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Find best unpaired opposite-sign candidate transactions to pair with `tx_id`."""
    target = conn.execute(
        """
        SELECT t.id, t.account_id, t.date, t.amount, t.merchant_name, t.raw_description,
               t.transfer_pair_id,
               a.type AS account_type, a.name AS account_name, i.name AS institution_name
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        JOIN institutions i ON i.id = a.institution_id
        WHERE t.id = ? AND t.user_id = ?
        """,
        (tx_id, user_id),
    ).fetchone()
    if not target:
        raise KeyError("Transaction not found.")

    # Already-paired transactions cannot take a second partner until unpaired.
    if target["transfer_pair_id"] is not None:
        return []

    target_date = _parse_iso_date(target["date"])
    target_cents = round(float(target["amount"]) * 100)
    if target_date is None or target_cents == 0:
        return []

    start_bound = (target_date - timedelta(days=MANUAL_CANDIDATE_WINDOW_DAYS)).isoformat()
    end_bound = (target_date + timedelta(days=MANUAL_CANDIDATE_WINDOW_DAYS)).isoformat()
    sign_clause = "t.amount < 0" if target_cents > 0 else "t.amount > 0"

    rows = conn.execute(
        f"""
        SELECT
            t.id, t.account_id, t.date, t.merchant_name, t.raw_description, t.amount,
            t.transfer_pair_id,
            a.name AS account_name, a.mask AS account_mask, a.type AS account_type,
            i.name AS institution_name
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        JOIN institutions i ON i.id = a.institution_id
        WHERE t.user_id = ?
          AND t.id != ?
          AND {sign_clause}
          AND t.date >= ? AND t.date <= ?
          AND t.transfer_pair_id IS NULL
          AND t.is_transfer = 0
        """,
        (user_id, tx_id, start_bound, end_bound),
    ).fetchall()

    target_kw = _extract_keywords(f"{target['merchant_name']} {target['raw_description']}")
    scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    for r in rows:
        cand_date = _parse_iso_date(r["date"])
        if cand_date is None:
            continue
        cand_cents = round(float(r["amount"]) * 100)
        cents_diff = abs(target_cents + cand_cents)
        exact_match = cents_diff == 0
        days_apart = abs((cand_date - target_date).days)
        cand_kw = _extract_keywords(f"{r['merchant_name']} {r['raw_description']}")
        has_kw = 0 if (target_kw & cand_kw) else 1
        same_acc = 0 if r["account_id"] == target["account_id"] else 1

        score = (0 if exact_match else 1, cents_diff, has_kw, days_apart, same_acc, r["id"])
        scored.append(
            (
                score,
                {
                    "id": r["id"],
                    "date": r["date"],
                    "merchant_name": r["merchant_name"],
                    "amount": round(float(r["amount"]), 2),
                    "account_name": r["account_name"],
                    "account_mask": r["account_mask"],
                    "institution_name": r["institution_name"],
                    "exact_amount_match": exact_match,
                    "days_apart": days_apart,
                },
            )
        )

    scored.sort(key=lambda item: item[0])
    return [item[1] for item in scored[:limit]]
