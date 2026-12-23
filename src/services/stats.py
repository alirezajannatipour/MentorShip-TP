from collections.abc import Callable
from typing import Any

import anyio
import psycopg

from src.connections.postgresql import db_connection
from src.errors import AppError
from src.repositories import shops as shops_repo
from src.repositories import stats as stats_repo
from src.services import stats_cache

_SOLD_STATUSES = ("paid", "shipping", "delivered")
_ALL_STATUSES = ("pending", "paid", "shipping", "delivered", "cancelled")
_SHOP_TOP_LIMIT = 5


def shop_stats(
    conn: psycopg.Connection, user: dict[str, Any], shop_id: int, days: int | None
) -> tuple[dict[str, Any], str]:
    # بررسی مالکیت همیشه قبل از کش است؛ وگرنه آمار کش‌شده به غیرمالک هم داده می‌شد
    shop = shops_repo.get_shop(conn, shop_id)
    if shop is None:
        raise AppError(404, "SHOP_NOT_FOUND", "غرفه پیدا نشد.")
    if shop["owner_id"] != user["id"]:
        raise AppError(403, "NOT_SHOP_OWNER", "شما مالک این غرفه نیستید.")

    key, value, state = stats_cache.lookup("shop", f"days={days}", shop_id=shop_id)
    if value is None:
        value = _compute_shop_stats(conn, shop_id, days)
        stats_cache.store(key, value)
    return value, state


def _compute_shop_stats(
    conn: psycopg.Connection, shop_id: int, days: int | None
) -> dict[str, Any]:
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


def platform_overview(
    conn: psycopg.Connection, days: int | None
) -> tuple[dict[str, Any], str]:
    key, value, state = stats_cache.lookup("overview", f"days={days}")
    if value is None:
        value = {"days": days, **stats_repo.platform_totals(conn, days)}
        stats_cache.store(key, value)
    return value, state


async def _cached_public(
    name: str, params: str, compute: Callable[[psycopg.Connection], Any]
) -> tuple[Any, str]:
    """برای endpointهای عمومی: کانکشن دیتابیس فقط وقتی گرفته می‌شود که در کش نباشد.

    اگر هر hit هم کانکشن می‌گرفت، پشت کوئری‌های سنگینِ missها در صف pool می‌ماند.
    """
    key, value, state = await anyio.to_thread.run_sync(stats_cache.lookup, name, params)
    if value is None:
        async with db_connection() as conn:
            value = await anyio.to_thread.run_sync(compute, conn)
        await anyio.to_thread.run_sync(stats_cache.store, key, value)
    return value, state


async def top_products(days: int | None, limit: int) -> tuple[dict[str, Any], str]:
    return await _cached_public(
        "top-products",
        f"days={days}:limit={limit}",
        lambda conn: {"days": days, "items": stats_repo.top_products(conn, days, limit)},
    )


async def category_sales(days: int | None) -> tuple[dict[str, Any], str]:
    return await _cached_public(
        "category-sales",
        f"days={days}",
        lambda conn: {"days": days, "items": stats_repo.category_sales(conn, days)},
    )
