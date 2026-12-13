from typing import Any

import psycopg

from src.config import settings
from src.errors import AppError
from src.repositories import categories as categories_repo
from src.repositories import products as products_repo
from src.repositories import shops as shops_repo
from src.schemas.products import ProductCreate
from src.utils.pagination import build_pagination, total_for_page
from src.utils.ttl_cache import TTLCache

# شمارش کل (count) روی صدها هزار ردیف گران است؛ برای فیلتر یکسان چند ثانیه نگه داشته می‌شود
_count_cache = TTLCache(settings.count_cache_seconds, settings.count_cache_max_entries)


def get_product(conn: psycopg.Connection, product_id: int) -> dict[str, Any]:
    row = products_repo.get_product_details(conn, product_id)
    if row is None:
        raise AppError(404, "PRODUCT_NOT_FOUND", "محصول پیدا نشد.")
    images = products_repo.get_product_images(conn, product_id)
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "price": row["price"],
        "stock": row["stock"],
        "sold_count": row["sold_count"],
        "created_at": row["created_at"],
        "images": images,
        "category": {"id": row["category_id"], "name": row["category_name"]},
        "shop": {
            "id": row["shop_id"],
            "name": row["shop_name"],
            "logo_url": row["shop_logo_url"],
        },
        "rating_summary": {"average": row["rating_avg"], "count": row["rating_count"]},
    }


def create_product(
    conn: psycopg.Connection, user: dict[str, Any], data: ProductCreate
) -> dict[str, Any]:
    shop = shops_repo.get_shop(conn, data.shop_id)
    if shop is None:
        raise AppError(422, "SHOP_NOT_FOUND", "غرفه‌ای با این شناسه وجود ندارد.")
    if shop["owner_id"] != user["id"]:
        raise AppError(403, "NOT_SHOP_OWNER", "شما مالک این غرفه نیستید.")
    if not categories_repo.category_exists(conn, data.category_id):
        raise AppError(422, "CATEGORY_NOT_FOUND", "دسته‌بندی‌ای با این شناسه وجود ندارد.")

    product_id = products_repo.create_product(
        conn,
        shop_id=data.shop_id,
        category_id=data.category_id,
        title=data.title,
        description=data.description,
        price=data.price,
        stock=data.stock,
    )
    products_repo.add_images(conn, product_id, data.images)
    conn.commit()
    return get_product(conn, product_id)


def list_products(
    conn: psycopg.Connection,
    *,
    q: str | None = None,
    category_id: int | None = None,
    shop_id: int | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    city: str | None = None,
    sort: str = "-created_at",
    page: int = 1,
    limit: int = 20,
) -> dict[str, Any]:
    if min_price is not None and max_price is not None and min_price > max_price:
        raise AppError(422, "INVALID_PRICE_RANGE", "min_price نباید از max_price بیشتر باشد.")
    filters = {
        "q": q,
        "category_id": category_id,
        "shop_id": shop_id,
        "min_price": min_price,
        "max_price": max_price,
        "min_rating": min_rating,
        "city": city,
    }
    offset = (page - 1) * limit
    items = products_repo.list_products(
        conn, **filters, sort=sort, limit=limit, offset=offset
    )
    total = total_for_page(
        shown=len(items),
        offset=offset,
        limit=limit,
        count=lambda: products_repo.count_products(conn, **filters),
        cache=_count_cache,
        key=tuple(filters.values()),
    )
    return {
        "items": items,
        "pagination": build_pagination(total, page, limit),
    }
