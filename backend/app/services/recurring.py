"""Recurring bills, subscriptions, and price-increase detection service."""

from __future__ import annotations

import calendar
import re
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from app.models import (
    RecurringCadence,
    RecurringChargePoint,
    RecurringItemOut,
    RecurringKind,
    RecurringStatus,
    RecurringSummaryResponse,
)
from app.services.categorization import clean_zelle_merchant_name, normalize_merchant_key


@dataclass(frozen=True)
class CadenceSpec:
    name: RecurringCadence
    label: str
    target_days: float
    min_median: float
    max_median: float
    tolerance_days: int
    min_charges: int
    grace_days: int
    monthly_multiplier: float
    annual_multiplier: float


CADENCE_SPECS: tuple[CadenceSpec, ...] = (
    CadenceSpec(
        name="weekly",
        label="Weekly",
        target_days=7.0,
        min_median=6.0,
        max_median=8.5,
        tolerance_days=2,
        min_charges=3,
        grace_days=10,
        monthly_multiplier=52.0 / 12.0,
        annual_multiplier=52.0,
    ),
    CadenceSpec(
        name="biweekly",
        label="Biweekly",
        target_days=14.0,
        min_median=12.0,
        max_median=16.5,
        tolerance_days=3,
        min_charges=3,
        grace_days=12,
        monthly_multiplier=26.0 / 12.0,
        annual_multiplier=26.0,
    ),
    CadenceSpec(
        name="monthly",
        label="Monthly",
        target_days=30.4375,
        min_median=26.0,
        max_median=35.5,
        tolerance_days=5,
        min_charges=2,
        grace_days=16,
        monthly_multiplier=1.0,
        annual_multiplier=12.0,
    ),
    CadenceSpec(
        name="quarterly",
        label="Quarterly",
        target_days=91.3125,
        min_median=80.0,
        max_median=104.0,
        tolerance_days=12,
        min_charges=2,
        grace_days=25,
        monthly_multiplier=1.0 / 3.0,
        annual_multiplier=4.0,
    ),
    CadenceSpec(
        name="annual",
        label="Annual",
        target_days=365.25,
        min_median=350.0,
        max_median=380.0,
        tolerance_days=15,
        min_charges=2,
        grace_days=35,
        monthly_multiplier=1.0 / 12.0,
        annual_multiplier=1.0,
    ),
)

CADENCE_BY_NAME: dict[str, CadenceSpec] = {c.name: c for c in CADENCE_SPECS}

IGNORED_PAYMENT_KEYWORDS = (
    "automatic payment",
    "autopay",
    "payment - thank",
    "payment thank you",
    "credit card payment",
    "online payment",
    "card payment",
)

HOUSING_KEYWORDS = (
    "rent",
    "bilt",
    "apartments",
    "apartment",
    "mortgage",
    "hoa",
    "property",
    "leasing",
    "landlord",
    "residential",
    "avalon",
    "equity residential",
)

UTILITY_KEYWORDS = (
    "electric",
    "energy",
    "power",
    "gas",
    "water",
    "sewer",
    "trash",
    "waste",
    "pg&e",
    "pge",
    "con ed",
    "coned",
    "comcast",
    "xfinity",
    "verizon",
    "t-mobile",
    "tmobile",
    "at&t",
    "att ",
    "spectrum",
    "cox ",
    "sonic",
    "google fiber",
    "internet",
    "wireless",
    "telecom",
    "utility",
    "utilities",
    "insurance",
    "geico",
    "progressive",
    "state farm",
    "lemonade",
)

MEMBERSHIP_KEYWORDS = (
    "gym",
    "fitness",
    "climbing",
    "touchstone",
    "equinox",
    "peloton",
    "planet fitness",
    "24 hour",
    "ymca",
    "classpass",
    "yoga",
    "pilates",
    "club",
    "membership",
    "costco membership",
    "aaa ",
)

SUBSCRIPTION_KEYWORDS = (
    "netflix",
    "spotify",
    "hulu",
    "disney",
    "max ",
    "hbo",
    "youtube",
    "apple",
    "icloud",
    "amazon prime",
    "prime video",
    "chatgpt",
    "openai",
    "claude",
    "anthropic",
    "github",
    "cursor",
    "notion",
    "figma",
    "adobe",
    "microsoft",
    "google one",
    "google storage",
    "dropbox",
    "1password",
    "nytimes",
    "new york times",
    "wsj",
    "substack",
    "patreon",
    "audible",
    "kindle",
    "paramount",
    "peacock",
    "crunchyroll",
    "duolingo",
    "strava",
    "headspace",
    "calm",
    "dashpass",
    "uber one",
    "subscription",
)


def _add_months(dt: date, months: int) -> date:
    month_idx = dt.month - 1 + months
    year = dt.year + month_idx // 12
    month = month_idx % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _next_expected_date(last_date: date, cadence: RecurringCadence) -> date:
    if cadence == "weekly":
        return last_date + timedelta(days=7)
    if cadence == "biweekly":
        return last_date + timedelta(days=14)
    if cadence == "monthly":
        return _add_months(last_date, 1)
    if cadence == "quarterly":
        return _add_months(last_date, 3)
    return _add_months(last_date, 12)


def _has_keyword(haystack: str, keywords: tuple[str, ...]) -> bool:
    for kw in keywords:
        token = kw.strip()
        if not token:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", haystack):
            return True
    return False


def _classify_kind(merchant_name: str, raw_description: str, category_name: str, bank_label: str) -> RecurringKind:
    haystack = f"{merchant_name} {raw_description} {category_name} {bank_label}".lower()
    if _has_keyword(haystack, HOUSING_KEYWORDS):
        return "housing"
    if _has_keyword(haystack, UTILITY_KEYWORDS):
        return "utility"
    if _has_keyword(haystack, SUBSCRIPTION_KEYWORDS):
        return "subscription"
    if _has_keyword(haystack, MEMBERSHIP_KEYWORDS):
        return "membership"
    if "rent_and_utilities" in haystack or "utilities" in haystack:
        return "utility"
    return "recurring"


def _is_ignored_payment(merchant_name: str, raw_description: str) -> bool:
    haystack = f"{merchant_name} {raw_description}".lower()
    return any(kw in haystack for kw in IGNORED_PAYMENT_KEYWORDS)


def _match_cadence(gaps: list[int]) -> CadenceSpec | None:
    if not gaps:
        return None

    # Focus on recent gaps so an old pause doesn't distort an active subscription.
    recent_gaps = gaps[-6:]
    positive_gaps = [g for g in recent_gaps if g > 0]
    if not positive_gaps:
        return None

    med = statistics.median(positive_gaps)
    for spec in CADENCE_SPECS:
        if spec.min_median <= med <= spec.max_median:
            # Count total charges represented by recent gaps (+1)
            charge_count = len(gaps) + 1
            if charge_count < spec.min_charges:
                return None

            # Ignore single long pause gaps (> 1.8x cadence) when scoring regular billing consistency,
            # but still require the non-pause intervals to be highly consistent and include >= 1 recent hit.
            in_band = sum(
                1
                for g in recent_gaps
                if (spec.min_median - 2) <= g <= (spec.max_median + 2)
                or abs(g - spec.target_days) <= spec.tolerance_days
            )
            ratio = in_band / len(recent_gaps)
            if len(recent_gaps) == 1:
                if in_band == 1:
                    return spec
                return None
            if ratio >= 0.65 and in_band >= 1:
                # Require the most recent interval not to be a tiny 0-3 day burst
                if recent_gaps[-1] >= max(4, int(spec.min_median - 3)):
                    return spec
            return None
    return None


def _analyze_merchant_stream(
    merchant_key: str,
    rows: list[sqlite3.Row],
    today: date,
    override_status: str | None,
) -> RecurringItemOut | None:
    if len(rows) < 2:
        return None

    # Sort chronologically by date then id; deduplicate pending/posted duplicate within 1 day & exact same amount
    ordered = sorted(rows, key=lambda r: (str(r["date"]), str(r["id"])))
    deduped: list[sqlite3.Row] = []
    for row in ordered:
        if deduped:
            prev = deduped[-1]
            prev_dt = date.fromisoformat(str(prev["date"]))
            cur_dt = date.fromisoformat(str(row["date"]))
            if (
                abs((cur_dt - prev_dt).days) <= 1
                and abs(float(row["amount"]) - float(prev["amount"])) < 0.01
                and (bool(prev["is_pending"]) != bool(row["is_pending"]))
            ):
                # Prefer the posted row over the pending duplicate
                if not bool(row["is_pending"]):
                    deduped[-1] = row
                continue
        deduped.append(row)

    if len(deduped) < 2:
        return None

    latest = deduped[-1]
    raw_merchant_name = str(latest["merchant_name"])
    merchant_name = clean_zelle_merchant_name(raw_merchant_name) or raw_merchant_name
    raw_description = str(latest["raw_description"] or "")
    category_name = str(latest["category_name"] or "")
    bank_label = str(latest["bank_category_label"] or "")

    if _is_ignored_payment(merchant_name, raw_description) and override_status != "active":
        return None

    dates = [date.fromisoformat(str(r["date"])) for r in deduped]
    amounts = [round(float(r["amount"]), 2) for r in deduped]
    gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]

    spec = _match_cadence(gaps)
    if spec is None:
        return None

    kind = _classify_kind(merchant_name, raw_description, category_name, bank_label)
    known_recurring_kind = kind in ("subscription", "utility", "housing", "membership")

    # Amount stability analysis across consecutive charges
    recent_amounts = amounts[-6:]
    step_pcts: list[float] = []
    for i in range(1, len(recent_amounts)):
        prev_a = recent_amounts[i - 1]
        cur_a = recent_amounts[i]
        if prev_a > 0:
            step_pcts.append(abs(cur_a - prev_a) / prev_a)

    median_step_pct = statistics.median(step_pcts) if step_pcts else 0.0
    med_amount = statistics.median(recent_amounts)
    spread_pct = (
        (max(recent_amounts) - min(recent_amounts)) / med_amount if med_amount > 0 else 1.0
    )

    # Determine whether this is a fixed-price subscription or variable recurring bill
    # Notice: a single step-change price hike on a 3+ charge subscription keeps median_step_pct == 0!
    if len(recent_amounts) == 2:
        is_variable = (step_pcts[0] > 0.03) and (kind == "utility")
    else:
        stable_transitions = sum(1 for p in step_pcts if p <= 0.03)
        is_variable = (median_step_pct > 0.05) and (stable_transitions < len(step_pcts) / 2)

    # False-positive guards (unless explicitly confirmed active by the user)
    if override_status != "active":
        if len(deduped) == 2:
            # With only 2 occurrences, require tight amount stability (<= 25% diff) unless known utility/housing/sub
            two_diff = step_pcts[0] if step_pcts else 1.0
            if two_diff > 0.25 and not known_recurring_kind:
                return None
            if two_diff > 0.50:
                return None
        elif spec.name in ("weekly", "biweekly"):
            # Guard against regular weekly coffee/grocery/rideshare habits with noisy amounts
            if spread_pct > 0.15 and not known_recurring_kind:
                return None
            if spread_pct > 0.35:
                return None
        else:
            # Monthly / quarterly / annual with 3+ charges: allow wider variance for utilities/bills,
            # reject wildly random retail totals if not a known bill/utility category.
            max_allowed_spread = 0.75 if kind in ("utility", "housing") else 0.45
            if median_step_pct > 0.25 and spread_pct > max_allowed_spread and not known_recurring_kind:
                return None

    latest_amount = amounts[-1]
    previous_amount = amounts[-2] if len(amounts) >= 2 else None
    avg_window = amounts[-3:] if is_variable else amounts[-4:]
    average_amount = round(sum(avg_window) / len(avg_window), 2)

    # Price increase / decrease detection
    price_delta: float | None = None
    price_delta_percent: float | None = None
    price_increased = False
    price_decreased = False

    if previous_amount is not None and previous_amount > 0:
        delta = round(latest_amount - previous_amount, 2)
        delta_pct = round((delta / previous_amount) * 100.0, 1)
        price_delta = delta
        price_delta_percent = delta_pct

        if is_variable:
            # Avoid noisy alerts on minor electric/water fluctuations; flag noticeable jumps (>= 15% and >= $5)
            if delta >= 5.0 and delta_pct >= 15.0:
                price_increased = True
            elif delta <= -5.0 and delta_pct <= -15.0:
                price_decreased = True
        else:
            # Fixed subscriptions/rent/memberships: flag real price hikes (>= $0.50 and >= 3%)
            if delta >= 0.50 and delta_pct >= 3.0:
                price_increased = True
            elif delta <= -0.50 and delta_pct <= -3.0:
                price_decreased = True

    # Monthly & annual run-rate cost
    baseline_cost = average_amount if is_variable else latest_amount
    monthly_cost = round(baseline_cost * spec.monthly_multiplier, 2)
    annual_cost = round(baseline_cost * spec.annual_multiplier, 2)

    last_date = dates[-1]
    next_date = _next_expected_date(last_date, spec.name)
    days_until_next = (next_date - today).days

    # Active vs possibly ended vs dismissed
    if override_status == "dismissed":
        status: RecurringStatus = "dismissed"
    elif override_status == "active":
        status = "active"
    else:
        overdue_days = (today - next_date).days
        status = "possibly_ended" if overdue_days > spec.grace_days else "active"

    recent_charges = [
        RecurringChargePoint(
            id=str(r["id"]),
            date=str(r["date"]),
            amount=round(float(r["amount"]), 2),
            account_name=str(r["account_name"]),
            account_mask=str(r["account_mask"]),
        )
        for r in reversed(deduped[-6:])
    ]

    return RecurringItemOut(
        merchant_key=merchant_key,
        merchant_name=merchant_name,
        kind=kind,
        cadence=spec.name,
        cadence_label=spec.label,
        status=status,
        is_variable=is_variable,
        latest_amount=latest_amount,
        previous_amount=previous_amount,
        average_amount=average_amount,
        monthly_cost=monthly_cost,
        annual_cost=annual_cost,
        price_increased=price_increased,
        price_decreased=price_decreased,
        price_delta=price_delta,
        price_delta_percent=price_delta_percent,
        last_charged_date=last_date.isoformat(),
        next_expected_date=next_date.isoformat(),
        days_until_next=days_until_next,
        charge_count=len(deduped),
        category_id=str(latest["category_id"]),
        category_name=str(latest["category_name"]),
        category_color=str(latest["category_color"]),
        account_id=str(latest["account_id"]),
        account_name=str(latest["account_name"]),
        account_mask=str(latest["account_mask"]),
        institution_name=str(latest["institution_name"]),
        recent_charges=recent_charges,
    )


def build_recurring_summary(
    conn: sqlite3.Connection,
    user_id: str,
    today: date | None = None,
) -> RecurringSummaryResponse:
    """Detect active, possibly ended, and dismissed recurring bills for a single user."""
    ref_today = today or datetime.now(timezone.utc).date()

    override_rows = conn.execute(
        "SELECT merchant_key, status FROM recurring_overrides WHERE user_id = ? ORDER BY updated_at ASC",
        (user_id,),
    ).fetchall()
    overrides = {
        normalize_merchant_key(str(r["merchant_key"])): str(r["status"])
        for r in override_rows
        if normalize_merchant_key(str(r["merchant_key"]))
    }

    tx_rows = conn.execute(
        """
        SELECT
            t.id,
            t.account_id,
            t.date,
            t.merchant_name,
            t.raw_description,
            t.amount,
            t.bank_category_label,
            t.category_id,
            t.is_pending,
            c.name AS category_name,
            c.color AS category_color,
            a.name AS account_name,
            a.mask AS account_mask,
            i.name AS institution_name
        FROM transactions t
        JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        JOIN accounts a ON a.id = t.account_id AND a.user_id = t.user_id
        JOIN institutions i ON i.id = a.institution_id AND i.user_id = t.user_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.is_income = 0
          AND t.amount > 0
        ORDER BY t.date ASC, t.id ASC
        """,
        (user_id,),
    ).fetchall()

    grouped: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in tx_rows:
        mkey = normalize_merchant_key(str(row["merchant_name"]))
        if mkey:
            grouped[mkey].append(row)

    active_items: list[RecurringItemOut] = []
    inactive_items: list[RecurringItemOut] = []
    dismissed_items: list[RecurringItemOut] = []

    for mkey, rows in grouped.items():
        item = _analyze_merchant_stream(
            merchant_key=mkey,
            rows=rows,
            today=ref_today,
            override_status=overrides.get(mkey),
        )
        if item is None:
            continue
        if item.status == "active":
            active_items.append(item)
        elif item.status == "possibly_ended":
            inactive_items.append(item)
        else:
            dismissed_items.append(item)

    # Sort active items: price increases first? No, default sort by soonest due date (then highest monthly cost)
    active_items.sort(key=lambda it: (it.days_until_next, -it.monthly_cost, it.merchant_name.lower()))
    inactive_items.sort(key=lambda it: (it.last_charged_date, it.monthly_cost), reverse=True)
    dismissed_items.sort(key=lambda it: (-it.monthly_cost, it.merchant_name.lower()))

    monthly_total = round(sum(it.monthly_cost for it in active_items), 2)
    annual_total = round(sum(it.annual_cost for it in active_items), 2)
    price_increase_count = sum(1 for it in active_items if it.price_increased)

    # Upcoming 30 days: items expected between 0 and 30 days from today (plus due today / slightly overdue <= 3d)
    upcoming_items = [it for it in active_items if -3 <= it.days_until_next <= 30]
    upcoming_30d_total = round(sum(it.latest_amount for it in upcoming_items), 2)

    return RecurringSummaryResponse(
        monthly_total=monthly_total,
        annual_total=annual_total,
        active_count=len(active_items),
        price_increase_count=price_increase_count,
        upcoming_30d_total=upcoming_30d_total,
        upcoming_count=len(upcoming_items),
        items=active_items,
        inactive_items=inactive_items,
        dismissed_items=dismissed_items,
    )


def set_recurring_override(
    conn: sqlite3.Connection,
    user_id: str,
    merchant_key: str,
    status: str,
) -> None:
    """Persist or remove a user's active/dismissed recurring override."""
    normalized = normalize_merchant_key(merchant_key)
    if not normalized:
        return

    if status == "auto":
        conn.execute(
            "DELETE FROM recurring_overrides WHERE user_id = ? AND merchant_key = ?",
            (user_id, normalized),
        )
        return

    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn.execute(
        """
        INSERT INTO recurring_overrides (user_id, merchant_key, status, cadence_override, updated_at)
        VALUES (?, ?, ?, NULL, ?)
        ON CONFLICT(user_id, merchant_key)
        DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
        """,
        (user_id, normalized, status, now_iso),
    )
