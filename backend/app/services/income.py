"""Income auto-detection, labeling, and reconciliation service.

Rules:
- All internal transfers / paired offsets (`is_transfer = 1`) are ALWAYS excluded from income.
- Auto-detection classifies unpaired checking/savings inflows (`account_type == 'depository'`
  and `amount < 0`) that match income signals (payroll/wages, bonus, interest/dividends,
  tax refunds/reimbursements, side income, or non-transfer bank deposits), while keeping:
    * Credit card refunds & partial card perks (`account_type == 'credit'`) as expense offsets.
    * Credit card bill payment descriptions (`ONLINE PAYMENT - THANK YOU`, `CREDIT_CARD_PAYMENT`)
      excluded from income even when unpaired.
    * Explicit bank-to-bank transfer or merchant-refund descriptions excluded from income.
- Manual overrides (`income_locked = 1`) on ANY transaction are always respected by future syncs.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.services.transfers import unpair_transaction

INCOME_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("salary", "Salary / Payroll", "#34C759"),
    ("bonus", "Bonus", "#30B0C7"),
    ("interest", "Interest & Dividends", "#007AFF"),
    ("side_income", "Side Income", "#AF52DE"),
    ("reimbursement", "Reimbursement", "#FF9500"),
    ("other_income", "Other Income", "#5AC8FA"),
)

INCOME_SOURCE_LABELS: dict[str, str] = {slug: label for slug, label, _ in INCOME_SOURCES}
INCOME_SOURCE_COLORS: dict[str, str] = {slug: color for slug, _, color in INCOME_SOURCES}
VALID_INCOME_SOURCES: frozenset[str] = frozenset(INCOME_SOURCE_LABELS.keys())

_SALARY_PHRASES: tuple[str, ...] = (
    "payroll",
    "direct dep",
    "dir dep",
    "direct deposit",
    "salary",
    "wages",
    "paycheck",
    "adp ",
    "adp payroll",
    "gusto",
    "paychex",
    "workday",
    "rippling",
    "trinet",
    "justworks",
    "paylocity",
    "zenefits",
    "intuit payroll",
    "insperity",
)

_BONUS_PHRASES: tuple[str, ...] = (
    "bonus",
    "commission",
    "rsu",
    "espp",
    "equity payout",
    "incentive pay",
    "performance award",
)

_INTEREST_PHRASES: tuple[str, ...] = (
    "interest paid",
    "interest earned",
    "interest credit",
    "interest payment",
    "apy interest",
    "savings interest",
    "checking interest",
    "money market int",
    "dividend",
    "capital gain",
    "yield payout",
    "treasury int",
)

_REIMBURSEMENT_PHRASES: tuple[str, ...] = (
    "tax refund",
    "irs treas",
    "franchise tax",
    "state tax ref",
    "treasury tax",
    "reimbursement",
    "expense reimb",
    "expensify",
    "concur",
    "ramp reimb",
    "brex reimb",
    "navan reimb",
    "insurance claim",
    "fsa claim",
    "hsa reimb",
)

_SIDE_INCOME_PHRASES: tuple[str, ...] = (
    "stripe payout",
    "shopify payout",
    "upwork",
    "fiverr",
    "airbnb payout",
    "uber driver",
    "lyft driver",
    "doordash",
    "etsy payout",
    "patreon",
    "substack",
    "freelance",
    "consulting",
    "royalty",
    "rental income",
    "contractor pay",
)

# Phrases on checking inflows that indicate an internal account transfer (not earned income).
_EXCLUDED_TRANSFER_INFLOW_PHRASES: tuple[str, ...] = (
    "internal transfer",
    "online transfer",
    "account transfer",
    "transfer from",
    "xfer from",
    "trnsfr from",
    "savings transfer",
    "checking transfer",
    "ach transfer from",
    "sweep from",
    "brokerage transfer",
    "fidelity transfer",
    "schwab transfer",
    "vanguard transfer",
)

# Phrases on checking inflows that indicate a merchant return/reversal (expense offset, not income).
_EXCLUDED_REFUND_INFLOW_PHRASES: tuple[str, ...] = (
    "reversal",
    "reversed",
    "chargeback",
    "nsf ",
    "returned check",
    "bounced",
    "merchant refund",
    "return credit",
    "purchase return",
)

_DEPOSIT_INCOME_PHRASES: tuple[str, ...] = (
    "deposit",
    "ach credit",
    "direct cr",
    "mobile deposit",
    "check deposit",
    "wire credit",
    "incoming wire",
    "payout",
    "distribution",
    "pension",
    "annuity",
    "social security",
    "ssa treas",
)


def get_income_source_label(source: str) -> str:
    return INCOME_SOURCE_LABELS.get(source, "Other Income" if source else "")


def get_income_source_color(source: str) -> str:
    return INCOME_SOURCE_COLORS.get(source, "#34C759")


def normalize_income_source(source: str | None, fallback: str = "other_income") -> str:
    if source and source.strip().lower() in VALID_INCOME_SOURCES:
        return source.strip().lower()
    return fallback


def _is_bill_payment_text(merchant_name: str, raw_description: str, code: str, label: str) -> bool:
    code_u = (code or "").upper()
    label_u = (label or "").upper()
    if "CREDIT_CARD_PAYMENT" in code_u or "CREDIT_CARD_PAYMENT" in label_u:
        return True
    haystack = f"{merchant_name} {raw_description}".lower()
    return any(
        phrase in haystack
        for phrase in (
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
        )
    )


def infer_income_source(
    merchant_name: str,
    raw_description: str,
    bank_category_code: str = "",
    bank_category_label: str = "",
) -> str:
    """Infer the most specific income source slug for a transaction."""
    haystack = f"{merchant_name} {raw_description}".lower()
    code_u = (bank_category_code or "").upper()
    label_u = (bank_category_label or "").upper()

    # 1. Bonus / equity compensation
    if any(p in haystack for p in _BONUS_PHRASES):
        return "bonus"

    # 2. Salary / payroll / wages
    if (
        "WAGES" in label_u
        or "PAYROLL" in label_u
        or "SALARY" in label_u
        or any(p in haystack for p in _SALARY_PHRASES)
    ):
        return "salary"

    # 3. Interest & dividends
    if (
        "INTEREST" in label_u
        or "DIVIDEND" in label_u
        or any(p in haystack for p in _INTEREST_PHRASES)
    ):
        return "interest"

    # 4. Tax refunds & expense reimbursements
    if "TAX_REFUND" in label_u or any(p in haystack for p in _REIMBURSEMENT_PHRASES):
        return "reimbursement"

    # 5. Side income / freelance / payouts
    if any(p in haystack for p in _SIDE_INCOME_PHRASES):
        return "side_income"

    # 6. Fallback general income
    _ = code_u
    return "other_income"


def classify_auto_income(
    *,
    account_type: str,
    amount: float,
    is_transfer: bool,
    merchant_name: str,
    raw_description: str,
    bank_category_code: str = "",
    bank_category_label: str = "",
) -> tuple[bool, str]:
    """Determine if an unlocked transaction should be auto-labeled as Income.

    Returns `(is_income, income_source)`.
    """
    # Internal transfers and paired offsets are ALWAYS excluded from income.
    if is_transfer:
        return False, ""

    # Only inflows (negative amount in Plaid convention) can be auto-detected as income.
    if amount >= 0:
        return False, ""

    # Credit card inflows (refunds, statement credits, partial perks) stay expense offsets.
    if account_type != "depository":
        return False, ""

    # Never label credit card bill payments as income.
    if _is_bill_payment_text(merchant_name, raw_description, bank_category_code, bank_category_label):
        return False, ""

    haystack = f"{merchant_name} {raw_description}".lower()
    code_u = (bank_category_code or "").upper()
    label_u = (bank_category_label or "").upper()

    # Check explicit tax refund / reimbursement BEFORE merchant-refund exclusions.
    if "TAX_REFUND" in label_u or any(p in haystack for p in _REIMBURSEMENT_PHRASES):
        return True, "reimbursement"

    # Exclude explicit internal transfer descriptions or account reversals/merchant refunds.
    if any(p in haystack for p in _EXCLUDED_TRANSFER_INFLOW_PHRASES):
        return False, ""
    if any(p in haystack for p in _EXCLUDED_REFUND_INFLOW_PHRASES):
        return False, ""
    if "ACCOUNT_TRANSFER" in label_u or "INTERNAL_ACCOUNT_TRANSFER" in label_u:
        return False, ""

    # Explicit Plaid INCOME category or strong income keywords.
    if code_u == "INCOME" or label_u.startswith("INCOME"):
        return True, infer_income_source(
            merchant_name, raw_description, bank_category_code, bank_category_label
        )

    if any(p in haystack for p in _BONUS_PHRASES):
        return True, "bonus"
    if any(p in haystack for p in _SALARY_PHRASES):
        return True, "salary"
    if any(p in haystack for p in _INTEREST_PHRASES):
        return True, "interest"
    if any(p in haystack for p in _SIDE_INCOME_PHRASES):
        return True, "side_income"

    # Non-transfer checking deposits (mobile deposit, ACH credit, direct credit, wire credit, etc.)
    if any(p in haystack for p in _DEPOSIT_INCOME_PHRASES) and "refund" not in haystack:
        return True, "other_income"

    return False, ""


def reconcile_income_labels(conn: sqlite3.Connection, user_id: str) -> dict[str, int]:
    """Re-evaluate income labels across a user's transactions.

    - Guarantees `is_transfer = 1` rows NEVER carry `is_income = 1`.
    - Auto-classifies unlocked non-transfer rows (`income_locked = 0`).
    - Leaves manually locked non-transfer rows (`income_locked = 1`) untouched.
    """
    # Hard rule: internal transfers are always excluded from income.
    cleared_cur = conn.execute(
        """
        UPDATE transactions
        SET is_income = 0,
            income_source = ''
        WHERE user_id = ?
          AND is_transfer = 1
          AND (is_income != 0 OR income_source != '')
        """,
        (user_id,),
    )
    cleared_from_transfers = int(cleared_cur.rowcount or 0)

    rows = conn.execute(
        """
        SELECT
            t.id, t.amount, t.merchant_name, t.raw_description,
            t.bank_category_code, t.bank_category_label,
            t.is_transfer, t.is_income, t.income_source,
            a.type AS account_type
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.income_locked = 0
        """,
        (user_id,),
    ).fetchall()

    marked_income = 0
    unmarked_income = 0

    for r in rows:
        should_be_income, source = classify_auto_income(
            account_type=r["account_type"],
            amount=float(r["amount"]),
            is_transfer=bool(r["is_transfer"]),
            merchant_name=r["merchant_name"] or "",
            raw_description=r["raw_description"] or "",
            bank_category_code=r["bank_category_code"] or "",
            bank_category_label=r["bank_category_label"] or "",
        )
        new_flag = 1 if should_be_income else 0
        if int(r["is_income"]) != new_flag or (r["income_source"] or "") != source:
            conn.execute(
                """
                UPDATE transactions
                SET is_income = ?,
                    income_source = ?
                WHERE id = ? AND user_id = ?
                """,
                (new_flag, source, r["id"], user_id),
            )
            if new_flag == 1:
                marked_income += 1
            else:
                unmarked_income += 1

    return {
        "marked_income": marked_income,
        "unmarked_income": unmarked_income,
        "cleared_from_transfers": cleared_from_transfers,
    }


def set_manual_income_label(
    conn: sqlite3.Connection,
    user_id: str,
    tx_id: str,
    *,
    is_income: bool,
    income_source: str | None = None,
) -> None:
    """Manually mark or unmark a transaction as Income and lock it against auto-reclassification.

    If marking a paired/transfer transaction as Income, symmetrically unpairs it first so a
    transaction is never simultaneously an internal transfer and income.
    """
    row = conn.execute(
        """
        SELECT id, merchant_name, raw_description, bank_category_code, bank_category_label,
               is_transfer, transfer_pair_id, is_income, income_source
        FROM transactions
        WHERE id = ? AND user_id = ?
        """,
        (tx_id, user_id),
    ).fetchone()
    if not row:
        raise KeyError("Transaction not found.")

    if not is_income:
        conn.execute(
            """
            UPDATE transactions
            SET is_income = 0,
                income_source = '',
                income_locked = 1
            WHERE id = ? AND user_id = ?
            """,
            (tx_id, user_id),
        )
        return

    # Mutual exclusion: if it was a transfer or paired, unpair symmetrically first.
    if row["is_transfer"] or row["transfer_pair_id"]:
        unpair_transaction(conn, user_id, tx_id, lock=True)

    if income_source is not None and income_source.strip():
        cleaned = income_source.strip().lower()
        if cleaned not in VALID_INCOME_SOURCES:
            raise ValueError(
                f"Invalid income source '{income_source}'. Allowed: {', '.join(sorted(VALID_INCOME_SOURCES))}."
            )
        resolved_source = cleaned
    elif row["income_source"] and row["income_source"] in VALID_INCOME_SOURCES:
        resolved_source = row["income_source"]
    else:
        resolved_source = infer_income_source(
            row["merchant_name"] or "",
            row["raw_description"] or "",
            row["bank_category_code"] or "",
            row["bank_category_label"] or "",
        )

    conn.execute(
        """
        UPDATE transactions
        SET is_income = 1,
            income_source = ?,
            income_locked = 1,
            category_confidence = 100
        WHERE id = ? AND user_id = ?
        """,
        (resolved_source, tx_id, user_id),
    )


def list_income_source_options() -> list[dict[str, Any]]:
    return [
        {"slug": slug, "label": label, "color": color}
        for slug, label, color in INCOME_SOURCES
    ]
