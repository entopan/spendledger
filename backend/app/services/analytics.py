import sqlite3
from datetime import date, timedelta

from app.models import (
    AccountSummaryItem,
    CategorySummaryItem,
    IncomeSourceSummaryItem,
    MonthlyTrendItem,
    SummaryResponse,
)
from app.services.income import get_income_source_color, get_income_source_label

MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    if month == 12:
        end = date(year, 12, 31)
    else:
        end = date(year, month + 1, 1) - timedelta(days=1)
    return start, end


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def resolve_period_dates(
    period: str,
    today: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[date, date, date, date]:
    """Return (start_date, end_date, prev_start, prev_end) for a named or custom period."""
    ref = today or date.today()

    if period == "custom":
        if start_date is None and end_date is None:
            raise ValueError("start_date or end_date is required when period is 'custom'.")
        start = start_date or date(2000, 1, 1)
        end = end_date or max(ref, start)
        if start > end:
            raise ValueError("start_date must be on or before end_date.")

        if start_date is None:
            p_start, p_end = date(1999, 1, 1), date(1999, 12, 31)
        elif start == date(start.year, 1, 1) and end == date(start.year, 12, 31):
            p_start = date(start.year - 1, 1, 1)
            p_end = date(start.year - 1, 12, 31)
        elif (
            start.year == end.year
            and start.month == end.month
            and start.day == 1
            and end == _month_bounds(start.year, start.month)[1]
        ):
            py, pm = _shift_month(start.year, start.month, -1)
            p_start, p_end = _month_bounds(py, pm)
        else:
            span_days = (end - start).days + 1
            p_end = start - timedelta(days=1)
            p_start = p_end - timedelta(days=span_days - 1)
        return start, end, p_start, p_end

    if period == "last_month":
        y, m = _shift_month(ref.year, ref.month, -1)
        start, end = _month_bounds(y, m)
        py, pm = _shift_month(y, m, -1)
        p_start, p_end = _month_bounds(py, pm)
        return start, end, p_start, p_end

    if period == "last_3_months":
        y, m = _shift_month(ref.year, ref.month, -2)
        start = date(y, m, 1)
        end = ref
        py, pm = _shift_month(y, m, -3)
        p_start = date(py, pm, 1)
        p_end = start - timedelta(days=1)
        return start, end, p_start, p_end

    if period == "ytd":
        start = date(ref.year, 1, 1)
        end = ref
        p_start = date(ref.year - 1, 1, 1)
        p_end = date(ref.year - 1, ref.month, min(ref.day, 28))
        return start, end, p_start, p_end

    if period == "all":
        start = date(2000, 1, 1)
        end = ref
        return start, end, date(1999, 1, 1), date(1999, 12, 31)

    # Default: this_month
    start = date(ref.year, ref.month, 1)
    end = ref
    py, pm = _shift_month(ref.year, ref.month, -1)
    p_start, p_month_end = _month_bounds(py, pm)
    # Compare against the same elapsed day-of-month in the prior month for fair pacing.
    p_end = date(py, pm, min(ref.day, p_month_end.day))
    return start, end, p_start, p_end


def build_summary(
    conn: sqlite3.Connection,
    user_id: str,
    period: str = "this_month",
    account_type: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    as_of: date | None = None,
) -> SummaryResponse:
    today = as_of or date.today()
    start, end, prev_start, prev_end = resolve_period_dates(
        period,
        today=today,
        start_date=start_date,
        end_date=end_date,
    )

    linked_account_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM accounts WHERE user_id = ? AND is_active = 1",
        (user_id,),
    ).fetchone()["cnt"]

    type_clause = ""
    base_params: list[object] = [user_id, start.isoformat(), end.isoformat()]
    prev_params: list[object] = [user_id, prev_start.isoformat(), prev_end.isoformat()]

    if account_type in ("credit", "depository"):
        type_clause = " AND a.type = ?"
        base_params.append(account_type)
        prev_params.append(account_type)

    totals_row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN t.is_income = 0 THEN t.amount ELSE 0.0 END), 0.0) AS total_spend,
            COALESCE(SUM(CASE WHEN t.is_income = 0 AND a.type = 'credit' THEN t.amount ELSE 0.0 END), 0.0) AS credit_spend,
            COALESCE(SUM(CASE WHEN t.is_income = 0 AND a.type = 'depository' THEN t.amount ELSE 0.0 END), 0.0) AS checking_spend,
            COUNT(CASE WHEN t.is_income = 0 THEN t.id END) AS tx_count,
            COALESCE(SUM(CASE WHEN t.is_income = 1 THEN -t.amount ELSE 0.0 END), 0.0) AS total_income,
            COUNT(CASE WHEN t.is_income = 1 THEN t.id END) AS income_count
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        """,
        base_params,
    ).fetchone()

    prev_row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN t.is_income = 0 THEN t.amount ELSE 0.0 END), 0.0) AS prev_spend,
            COALESCE(SUM(CASE WHEN t.is_income = 1 THEN -t.amount ELSE 0.0 END), 0.0) AS prev_income
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        """,
        prev_params,
    ).fetchone()

    total_spend = round(float(totals_row["total_spend"]), 2)
    prev_spend = round(float(prev_row["prev_spend"]), 2)
    credit_spend = round(float(totals_row["credit_spend"]), 2)
    checking_spend = round(float(totals_row["checking_spend"]), 2)
    tx_count = int(totals_row["tx_count"])
    total_income = round(float(totals_row["total_income"]), 2)
    prev_income = round(float(prev_row["prev_income"]), 2)
    income_count = int(totals_row["income_count"])
    net_cash_flow = round(total_income - total_spend, 2)

    delta_percent: float | None = None
    if prev_spend > 0:
        delta_percent = round(((total_spend - prev_spend) / prev_spend) * 100.0, 1)

    income_delta_percent: float | None = None
    if prev_income > 0:
        income_delta_percent = round(((total_income - prev_income) / prev_income) * 100.0, 1)

    savings_rate: float | None = None
    if total_income > 0:
        savings_rate = round(((total_income - total_spend) / total_income) * 100.0, 1)

    cat_rows = conn.execute(
        f"""
        SELECT
            c.id AS category_id,
            c.name AS category_name,
            c.color AS color,
            COALESCE(SUM(t.amount), 0.0) AS total,
            COUNT(t.id) AS tx_count
        FROM categories c
        JOIN transactions t ON t.category_id = c.id
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND c.user_id = t.user_id
          AND t.is_transfer = 0
          AND t.is_income = 0
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        GROUP BY c.id, c.name, c.color
        HAVING total > 0
        ORDER BY total DESC
        """,
        base_params,
    ).fetchall()

    positive_cat_total = sum(float(r["total"]) for r in cat_rows)
    by_category = [
        CategorySummaryItem(
            category_id=r["category_id"],
            category_name=r["category_name"],
            color=r["color"],
            total=round(float(r["total"]), 2),
            percentage=round((float(r["total"]) / positive_cat_total) * 100.0, 1)
            if positive_cat_total > 0
            else 0.0,
            transaction_count=int(r["tx_count"]),
        )
        for r in cat_rows
    ]

    inc_rows = conn.execute(
        f"""
        SELECT
            CASE WHEN t.income_source != '' THEN t.income_source ELSE 'other_income' END AS source,
            COALESCE(SUM(-t.amount), 0.0) AS total,
            COUNT(t.id) AS tx_count
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.is_income = 1
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        GROUP BY source
        HAVING total > 0
        ORDER BY total DESC
        """,
        base_params,
    ).fetchall()

    positive_inc_total = sum(float(r["total"]) for r in inc_rows)
    by_income_source = [
        IncomeSourceSummaryItem(
            source=r["source"],
            label=get_income_source_label(r["source"]),
            color=get_income_source_color(r["source"]),
            total=round(float(r["total"]), 2),
            percentage=round((float(r["total"]) / positive_inc_total) * 100.0, 1)
            if positive_inc_total > 0
            else 0.0,
            transaction_count=int(r["tx_count"]),
        )
        for r in inc_rows
    ]

    acc_rows = conn.execute(
        f"""
        SELECT
            a.id AS account_id,
            a.name AS account_name,
            a.mask AS account_mask,
            a.type AS account_type,
            i.name AS institution_name,
            COALESCE(SUM(t.amount), 0.0) AS total,
            COUNT(t.id) AS tx_count
        FROM accounts a
        JOIN institutions i ON i.id = a.institution_id
        JOIN transactions t ON t.account_id = a.id
        WHERE t.user_id = ?
          AND a.user_id = t.user_id
          AND t.is_transfer = 0
          AND t.is_income = 0
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        GROUP BY a.id, a.name, a.mask, a.type, i.name
        HAVING total > 0
        ORDER BY total DESC
        """,
        base_params,
    ).fetchall()

    positive_acc_total = sum(float(r["total"]) for r in acc_rows)
    by_account = [
        AccountSummaryItem(
            account_id=r["account_id"],
            account_name=r["account_name"],
            account_mask=r["account_mask"],
            account_type=r["account_type"],
            institution_name=r["institution_name"],
            total=round(float(r["total"]), 2),
            percentage=round((float(r["total"]) / positive_acc_total) * 100.0, 1)
            if positive_acc_total > 0
            else 0.0,
            transaction_count=int(r["tx_count"]),
        )
        for r in acc_rows
    ]

    # Build 6-month calendar trend (oldest -> anchor month; anchored to custom end date when custom).
    trend_anchor = end if period == "custom" else today
    trend_months: list[tuple[int, int]] = [
        _shift_month(trend_anchor.year, trend_anchor.month, -offset) for offset in range(5, -1, -1)
    ]
    trend_start = date(trend_months[0][0], trend_months[0][1], 1).isoformat()
    trend_params: list[object] = [user_id, trend_start, trend_anchor.isoformat()]
    if account_type in ("credit", "depository"):
        trend_params.append(account_type)

    trend_rows = conn.execute(
        f"""
        SELECT
            substr(t.date, 1, 7) AS ym,
            COALESCE(SUM(CASE WHEN t.is_income = 0 THEN t.amount ELSE 0.0 END), 0.0) AS total,
            COALESCE(SUM(CASE WHEN t.is_income = 0 AND a.type = 'credit' THEN t.amount ELSE 0.0 END), 0.0) AS credit_total,
            COALESCE(SUM(CASE WHEN t.is_income = 0 AND a.type = 'depository' THEN t.amount ELSE 0.0 END), 0.0) AS checking_total,
            COALESCE(SUM(CASE WHEN t.is_income = 1 THEN -t.amount ELSE 0.0 END), 0.0) AS income_total
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.user_id = ?
          AND t.is_transfer = 0
          AND t.date >= ? AND t.date <= ?
          {type_clause}
        GROUP BY ym
        """,
        trend_params,
    ).fetchall()
    trend_map = {r["ym"]: r for r in trend_rows}

    monthly_trend: list[MonthlyTrendItem] = []
    for y, m in trend_months:
        ym = f"{y:04d}-{m:02d}"
        row = trend_map.get(ym)
        monthly_trend.append(
            MonthlyTrendItem(
                month=ym,
                label=MONTH_ABBR[m - 1],
                total=round(float(row["total"]), 2) if row else 0.0,
                credit_total=round(float(row["credit_total"]), 2) if row else 0.0,
                checking_total=round(float(row["checking_total"]), 2) if row else 0.0,
                income_total=round(float(row["income_total"]), 2) if row else 0.0,
            )
        )

    return SummaryResponse(
        period=period,
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        total_spend=total_spend,
        previous_period_spend=prev_spend,
        delta_percent=delta_percent,
        credit_card_spend=credit_spend,
        checking_spend=checking_spend,
        transaction_count=tx_count,
        linked_account_count=linked_account_count,
        total_income=total_income,
        previous_period_income=prev_income,
        income_delta_percent=income_delta_percent,
        income_count=income_count,
        net_cash_flow=net_cash_flow,
        savings_rate=savings_rate,
        by_category=by_category,
        by_income_source=by_income_source,
        by_account=by_account,
        monthly_trend=monthly_trend,
    )
