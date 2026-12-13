from typing import Any

import psycopg

Row = dict[str, Any]


def has_delivered_purchase(conn: psycopg.Connection, user_id: int, product_id: int) -> bool:
    """آیا کاربر سفارشِ تحویل‌شده‌ای شامل این محصول دارد؟ (برای نشان «خرید تأییدشده»)"""
    row = conn.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            JOIN checkouts c ON c.id = o.checkout_id
            WHERE oi.product_id = %s AND c.user_id = %s AND o.status = 'delivered'
        ) AS purchased
        """,
        (product_id, user_id),
    ).fetchone()
    return row["purchased"]


def create_review(
    conn: psycopg.Connection,
    *,
    product_id: int,
    user_id: int,
    rating: int,
    comment: str | None,
    verified: bool,
) -> Row:
    return conn.execute(
        """
        WITH ins AS (
            INSERT INTO reviews (product_id, user_id, rating, comment, is_verified_purchase)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, user_id, rating, comment, is_verified_purchase, created_at
        )
        SELECT ins.id, u.username, ins.rating, ins.comment,
               ins.is_verified_purchase, ins.created_at
        FROM ins JOIN users u ON u.id = ins.user_id
        """,
        (product_id, user_id, rating, comment, verified),
    ).fetchone()


def add_rating_to_product(conn: psycopg.Connection, product_id: int, rating: int) -> None:
    """جمع و تعداد را اتمیک زیاد می‌کند؛ میانگین (rating_avg) خودش از روی آن‌ها حساب می‌شود."""
    conn.execute(
        """
        UPDATE products
        SET rating_sum = rating_sum + %s, rating_count = rating_count + 1
        WHERE id = %s
        """,
        (rating, product_id),
    )


def list_reviews(
    conn: psycopg.Connection, product_id: int, limit: int, offset: int
) -> list[Row]:
    return conn.execute(
        """
        SELECT r.id, u.username, r.rating, r.comment, r.is_verified_purchase, r.created_at
        FROM reviews r JOIN users u ON u.id = r.user_id
        WHERE r.product_id = %s
        ORDER BY r.id DESC
        LIMIT %s OFFSET %s
        """,
        (product_id, limit, offset),
    ).fetchall()
