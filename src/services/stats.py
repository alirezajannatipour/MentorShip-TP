from typing import Any

import psycopg

from src.errors import AppError
from src.repositories import shops as shops_repo
from src.repositories import stats as stats_repo

_SOLD_STATUSES = ("paid", "shipping", "delivered")
_ALL_STATUSES = ("pending", "paid", "shipping", "delivered", "cancelled")
_SHOP_TOP_LIMIT = 5


def shop_stats(
    conn: psycopg.Connection, user: dict[str, Any], shop_id: int, days: int | None
) -> dict[str, Any]:
    shop = shops_repo.get_shop(conn, shop_id)
    if shop is None:
        raise AppError(404, "SHOP_NOT_FOUND", "غرفه پیدا نشد.")
    if shop["owner_id"] != user["id"]:
        raise AppError(403, "NOT_SHOP_OWNER", "شما مالک این غرفه نیستید.")

    rows = {r["status"]: r for r in stats_repo.shop_status_totals(conn, shop_id, days)}
    sold = [rows[s] for s in _SOLD_STATUSES if s in rows]
    count = sum(r["orders_count"] for r in sold)
    total = sum(r["total"] for r in sold)
    return {
        "shop_id": shop_id,
        "days": days,
        "orders_count": count,
        "total_sales": total,
        # گرد کردن نیم رو به بالا، مثل round در PostgreSQL
        "average_order_value": (total + count // 2) // count if count else 0,
        "orders_by_status": {
            s: rows[s]["orders_count"] if s in rows else 0 for s in _ALL_STATUSES
        },
        "top_products": stats_repo.shop_top_products(
            conn, shop_id, days, _SHOP_TOP_LIMIT
        ),
    }


def platform_overview(conn: psycopg.Connection, days: int | None) -> dict[str, Any]:
    return {"days": days, **stats_repo.platform_totals(conn, days)}


def top_products(
    conn: psycopg.Connection, days: int | None, limit: int
) -> dict[str, Any]:
    return {"days": days, "items": stats_repo.top_products(conn, days, limit)}


def category_sales(conn: psycopg.Connection, days: int | None) -> dict[str, Any]:
    return {"days": days, "items": stats_repo.category_sales(conn, days)}
