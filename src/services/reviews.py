from typing import Any

import psycopg
from psycopg import errors as pg_errors

from src.errors import AppError
from src.repositories import reviews as reviews_repo
from src.schemas.reviews import ReviewCreate
from src.utils.pagination import build_pagination


def _active_product_rating_count(conn: psycopg.Connection, product_id: int) -> int:
    row = conn.execute(
        "SELECT rating_count FROM products WHERE id = %s AND is_active = TRUE",
        (product_id,),
    ).fetchone()
    if row is None:
        raise AppError(404, "PRODUCT_NOT_FOUND", "محصول پیدا نشد.")
    return row["rating_count"]


def create_review(
    conn: psycopg.Connection,
    user: dict[str, Any],
    product_id: int,
    data: ReviewCreate,
) -> dict[str, Any]:
    _active_product_rating_count(conn, product_id)  # 404 اگر محصول نیست یا غیرفعال است
    verified = reviews_repo.has_delivered_purchase(conn, user["id"], product_id)
    try:
        review = reviews_repo.create_review(
            conn,
            product_id=product_id,
            user_id=user["id"],
            rating=data.rating,
            comment=data.comment,
            verified=verified,
        )
    except pg_errors.UniqueViolation as exc:  # ایندکس یکتای (product_id, user_id)
        conn.rollback()
        raise AppError(409, "REVIEW_ALREADY_EXISTS", "برای این محصول قبلاً نظر ثبت کرده‌اید.") from exc
    # در همان ترنزکشن: نظر و امتیاز محصول با هم ثبت می‌شوند یا هیچ‌کدام
    reviews_repo.add_rating_to_product(conn, product_id, data.rating)
    conn.commit()
    return review


def list_reviews(
    conn: psycopg.Connection, product_id: int, page: int, limit: int
) -> dict[str, Any]:
    # تعداد نظرها از خود محصول خوانده می‌شود (rating_count)؛ نیازی به count(*) روی reviews نیست
    total = _active_product_rating_count(conn, product_id)
    items = reviews_repo.list_reviews(conn, product_id, limit, (page - 1) * limit)
    return {"items": items, "pagination": build_pagination(total, page, limit)}
