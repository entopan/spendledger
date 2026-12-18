import sqlite3
import uuid
from fastapi import APIRouter, Depends, HTTPException

from app.database import get_db
from app.models import CategoryCreate, CategoryOut, CategoryUpdate
from app.security import CurrentUser, get_current_user

router = APIRouter(prefix="/api/categories", tags=["categories"])


@router.get("", response_model=list[CategoryOut])
def list_categories(current_user: CurrentUser = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT
                c.id,
                c.name,
                c.color,
                c.sort_order,
                COUNT(CASE WHEN t.is_transfer = 0 AND t.is_income = 0 THEN t.id END) AS tx_count,
                COALESCE(SUM(CASE WHEN t.is_transfer = 0 AND t.is_income = 0 THEN t.amount ELSE 0.0 END), 0.0) AS total_spend
            FROM categories c
            LEFT JOIN transactions t
              ON t.category_id = c.id AND t.user_id = c.user_id
            WHERE c.user_id = ?
            GROUP BY c.id, c.name, c.color, c.sort_order
            ORDER BY c.sort_order ASC, c.name ASC
            """,
            (current_user.id,),
        ).fetchall()

    return [
        CategoryOut(
            id=r["id"],
            name=r["name"],
            color=r["color"],
            sort_order=int(r["sort_order"]),
            transaction_count=int(r["tx_count"]),
            total_spend=round(float(r["total_spend"]), 2),
        )
        for r in rows
    ]


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(
    payload: CategoryCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    cat_id = f"cat_{uuid.uuid4().hex[:8]}"
    name = payload.name.strip()
    with get_db() as conn:
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS m FROM categories WHERE user_id = ?",
            (current_user.id,),
        ).fetchone()["m"]
        try:
            conn.execute(
                """
                INSERT INTO categories (id, user_id, name, color, sort_order, is_default_other)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (cat_id, current_user.id, name, payload.color, int(max_order) + 1),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Category '{name}' already exists.") from exc

    return CategoryOut(id=cat_id, name=name, color=payload.color, sort_order=int(max_order) + 1)


@router.patch("/{category_id}", response_model=CategoryOut)
def update_category(
    category_id: str,
    payload: CategoryUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        existing = conn.execute(
            "SELECT * FROM categories WHERE id = ? AND user_id = ?",
            (category_id, current_user.id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Category not found.")

        new_name = payload.name.strip() if payload.name is not None else existing["name"]
        new_color = payload.color if payload.color is not None else existing["color"]
        try:
            conn.execute(
                "UPDATE categories SET name = ?, color = ? WHERE id = ? AND user_id = ?",
                (new_name, new_color, category_id, current_user.id),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=f"Category '{new_name}' already exists.") from exc

        stats = conn.execute(
            """
            SELECT
                COUNT(CASE WHEN is_transfer = 0 AND is_income = 0 THEN id END) AS tx_count,
                COALESCE(SUM(CASE WHEN is_transfer = 0 AND is_income = 0 THEN amount ELSE 0.0 END), 0.0) AS total_spend
            FROM transactions
            WHERE category_id = ? AND user_id = ?
            """,
            (category_id, current_user.id),
        ).fetchone()

    return CategoryOut(
        id=category_id,
        name=new_name,
        color=new_color,
        sort_order=int(existing["sort_order"]),
        transaction_count=int(stats["tx_count"]),
        total_spend=round(float(stats["total_spend"]), 2),
    )


@router.delete("/{category_id}", status_code=204)
def delete_category(
    category_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, is_default_other FROM categories WHERE id = ? AND user_id = ?",
            (category_id, current_user.id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Category not found.")

        if existing["is_default_other"]:
            raise HTTPException(
                status_code=400, detail="The default 'Other' category cannot be deleted."
            )

        # Safely reassign this user's transactions to their own 'Other' category before deleting.
        fallback = conn.execute(
            """
            SELECT id FROM categories
            WHERE user_id = ? AND (is_default_other = 1 OR LOWER(name) = 'other')
            LIMIT 1
            """,
            (current_user.id,),
        ).fetchone()
        if not fallback:
            fallback = conn.execute(
                "SELECT id FROM categories WHERE user_id = ? AND id != ? LIMIT 1",
                (current_user.id, category_id),
            ).fetchone()
        if not fallback:
            raise HTTPException(status_code=400, detail="Cannot delete the last remaining category.")

        conn.execute(
            "UPDATE transactions SET category_id = ? WHERE category_id = ? AND user_id = ?",
            (fallback["id"], category_id, current_user.id),
        )
        conn.execute(
            "DELETE FROM merchant_rules WHERE category_id = ? AND user_id = ?",
            (category_id, current_user.id),
        )
        conn.execute(
            "DELETE FROM categories WHERE id = ? AND user_id = ?",
            (category_id, current_user.id),
        )
