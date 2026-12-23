"""کوئری‌های آمار فروش (تجمیعی). «فروش» یعنی سفارش paid، shipping یا delivered."""
from typing import Any

import psycopg

Row = dict[str, Any]

_SOLD = "o.status IN ('paid', 'shipping', 'delivered')"


def _since(days: int | None, params: list[Any]) -> str:
    """فیلتر «N روز اخیر»؛ بدون days یعنی از ابتدا."""
    if days is None:
        return ""
    params.append(days)
    return " AND o.created_at >= now() - make_interval(days => %s)"


def shop_status_totals(
    conn: psycopg.Connection, shop_id: int, days: int | None
) -> list[Row]:
    params: list[Any] = [shop_id]
    since = _since(days, params)
    return conn.execute(
        f"""
        SELECT o.status::text AS status, count(*) AS orders_count,
               coalesce(sum(o.total_price), 0)::bigint AS total
        FROM orders o
        WHERE o.shop_id = %s{since}
        GROUP BY o.status
        """,
        params,
    ).fetchall()


def shop_top_products(
    conn: psycopg.Connection, shop_id: int, days: int | None, limit: int
) -> list[Row]:
    params: list[Any] = [shop_id]
    since = _since(days, params)
    return conn.execute(
        f"""
        WITH sold AS (
            SELECT oi.product_id, sum(oi.quantity)::bigint AS units_sold,
                   sum(oi.quantity * oi.price_at_purchase)::bigint AS revenue
            FROM orders o JOIN order_items oi ON oi.order_id = o.id
            WHERE o.shop_id = %s AND {_SOLD}{since}
            GROUP BY oi.product_id
            ORDER BY units_sold DESC, oi.product_id
            LIMIT %s
        )
        SELECT sold.product_id, p.title, sold.units_sold, sold.revenue
        FROM sold JOIN products p ON p.id = sold.product_id
        ORDER BY sold.units_sold DESC, sold.product_id
        """,
        [*params, limit],
    ).fetchall()


def platform_totals(conn: psycopg.Connection, days: int | None) -> Row:
    """سبد = جمع سفارش‌های فروش‌رفته‌ی یک checkout (یک پرداخت ممکن است چند غرفه داشته باشد)."""
    params: list[Any] = []
    since = _since(days, params)
    return conn.execute(
        f"""
        WITH carts AS (
            SELECT o.checkout_id, sum(o.total_price) AS total, count(*) AS orders
            FROM orders o
            WHERE {_SOLD}{since}
            GROUP BY o.checkout_id
        )
        SELECT coalesce(sum(orders), 0)::bigint AS orders_count,
               count(*) AS checkouts_count,
               coalesce(sum(total), 0)::bigint AS total_sales,
               coalesce(round(avg(total)), 0)::bigint AS average_cart_value
        FROM carts
        """,
        params,
    ).fetchone()


def top_products(
    conn: psycopg.Connection, days: int | None, limit: int
) -> list[Row]:
    """از order_items حساب می‌شود (نه products.sold_count) تا بازه‌ی زمانی داشته باشد."""
    params: list[Any] = []
    since = _since(days, params)
    return conn.execute(
        f"""
        WITH sold AS (
            SELECT oi.product_id, sum(oi.quantity)::bigint AS units_sold
            FROM orders o JOIN order_items oi ON oi.order_id = o.id
            WHERE {_SOLD}{since}
            GROUP BY oi.product_id
        )
        SELECT p.id AS product_id, p.title, sold.units_sold
        FROM sold JOIN products p ON p.id = sold.product_id
        WHERE p.is_active
        ORDER BY sold.units_sold DESC, p.id
        LIMIT %s
        """,
        [*params, limit],
    ).fetchall()


def category_sales(conn: psycopg.Connection, days: int | None) -> list[Row]:
    params: list[Any] = []
    since = _since(days, params)
    return conn.execute(
        f"""
        WITH sold AS (
            SELECT p.category_id, sum(oi.quantity)::bigint AS units_sold,
                   count(DISTINCT o.id) AS orders_count
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            JOIN products p ON p.id = oi.product_id
            WHERE {_SOLD}{since}
            GROUP BY p.category_id
        )
        SELECT c.id AS category_id, c.name,
               coalesce(sold.units_sold, 0) AS units_sold,
               coalesce(sold.orders_count, 0) AS orders_count
        FROM categories c LEFT JOIN sold ON sold.category_id = c.id
        ORDER BY units_sold DESC, c.id
        """,
        params,
    ).fetchall()
