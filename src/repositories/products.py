from typing import Any

import psycopg

from src.utils.sql import escape_like

Row = dict[str, Any]

# مقدار sort از کاربر فقط کلید این دیکشنری است؛ خود SQL ثابت و امن است.
_SORT_SQL = {
    "price": "p.price ASC, p.id ASC",
    "-price": "p.price DESC, p.id DESC",
    "-sold_count": "p.sold_count DESC, p.id DESC",
    "-created_at": "p.created_at DESC, p.id DESC",
}


def _build_filters(
    q: str | None,
    category_id: int | None,
    shop_id: int | None,
    min_price: int | None,
    max_price: int | None,
    min_rating: float | None,
    city_shop_ids: list[int] | None,
) -> tuple[str, list[Any]]:
    conditions = ["p.is_active = TRUE"]
    params: list[Any] = []
    if q:
        conditions.append("p.title ILIKE %s")
        params.append(f"%{escape_like(q)}%")
    if category_id is not None:
        conditions.append("p.category_id = %s")
        params.append(category_id)
    if shop_id is not None:
        conditions.append("p.shop_id = %s")
        params.append(shop_id)
    if min_price is not None:
        conditions.append("p.price >= %s")
        params.append(min_price)
    if max_price is not None:
        conditions.append("p.price <= %s")
        params.append(max_price)
    if min_rating:  # ۰ یعنی «همه»؛ بدون محصول بی‌نظر
        # rating_count > 0 را عمداً می‌نویسیم تا PostgreSQL بفهمد ایندکس partial امتیاز قابل‌استفاده
        # است، و ::numeric تا مقدار float باعث cast شدن ستون و کنار رفتن ایندکس نشود.
        conditions.append("p.rating_count > 0 AND p.rating_avg >= %s::numeric")
        params.append(min_rating)
    if city_shop_ids is not None:
        # شهر قبلاً به فهرست شناسه‌ی غرفه‌ها تبدیل شده (بدون denormalize کردن شهر روی محصولات).
        # با زیرکوئری `IN (SELECT ... WHERE city = ...)` برای شهری که هیچ غرفه‌ای ندارد، PostgreSQL
        # فرض می‌کند «حدود یک غرفه» هست، ایندکس سراسری تاریخ را از اول تا آخر می‌خواند و هیچ
        # ردیفی پیدا نمی‌کند (۳۵۰ میلی‌ثانیه برای هر درخواست؛ زیر بار ۹۵٪ زمان پاسخ ۲٫۵ ثانیه شد).
        conditions.append("p.shop_id = ANY(%s::int[])")
        params.append(city_shop_ids)
    return " AND ".join(conditions), params


def _city_shop_ids(conn: psycopg.Connection, city: str | None) -> list[int] | None:
    """None یعنی فیلتر شهر نیست؛ فهرست خالی یعنی در آن شهر غرفه‌ای نیست (نتیجه قطعاً خالی است)."""
    if city is None:
        return None
    rows = conn.execute("SELECT id FROM shops WHERE city = %s ORDER BY id", (city,)).fetchall()
    return [r["id"] for r in rows]


def create_product(
    conn: psycopg.Connection,
    *,
    shop_id: int,
    category_id: int,
    title: str,
    description: str | None,
    price: int,
    stock: int,
) -> int:
    row = conn.execute(
        """
        INSERT INTO products (shop_id, category_id, title, description, price, stock)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (shop_id, category_id, title, description, price, stock),
    ).fetchone()
    return row["id"]


def add_images(conn: psycopg.Connection, product_id: int, urls: list[str]) -> None:
    if not urls:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO product_images (product_id, image_url, sort_order)
            VALUES (%s, %s, %s)
            """,
            [(product_id, url, index) for index, url in enumerate(urls)],
        )


def get_product_details(conn: psycopg.Connection, product_id: int) -> Row | None:
    return conn.execute(
        """
        SELECT p.id, p.title, p.description, p.price, p.stock, p.sold_count,
               p.created_at, p.rating_avg::float AS rating_avg, p.rating_count,
               c.id AS category_id, c.name AS category_name,
               s.id AS shop_id, s.name AS shop_name, s.logo_url AS shop_logo_url
        FROM products p
        JOIN categories c ON c.id = p.category_id
        JOIN shops s ON s.id = p.shop_id
        WHERE p.id = %s AND p.is_active = TRUE
        """,
        (product_id,),
    ).fetchone()


def get_product_images(conn: psycopg.Connection, product_id: int) -> list[Row]:
    return conn.execute(
        """
        SELECT image_url AS url, sort_order
        FROM product_images
        WHERE product_id = %s
        ORDER BY sort_order, id
        """,
        (product_id,),
    ).fetchall()


def count_products(
    conn: psycopg.Connection,
    *,
    q: str | None = None,
    category_id: int | None = None,
    shop_id: int | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    city: str | None = None,
) -> int:
    city_shop_ids = _city_shop_ids(conn, city)
    if city_shop_ids == []:
        return 0
    where, params = _build_filters(
        q, category_id, shop_id, min_price, max_price, min_rating, city_shop_ids
    )
    row = conn.execute(
        f"SELECT count(*) AS total FROM products p WHERE {where}", params
    ).fetchone()
    return row["total"]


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
    limit: int = 20,
    offset: int = 0,
) -> list[Row]:
    city_shop_ids = _city_shop_ids(conn, city)
    if city_shop_ids == []:
        return []
    where, params = _build_filters(
        q, category_id, shop_id, min_price, max_price, min_rating, city_shop_ids
    )
    order_by = _SORT_SQL[sort]
    # «join دیرهنگام»: اول فقط شناسه‌ی همین صفحه (۲۰ تا) پیدا می‌شود، بعد برای همان ۲۰ ردیف
    # جزئیات (غرفه، دسته، عکس) خوانده می‌شود. با OFFSET بزرگ، جزئیات برای ردیف‌های ردشده
    # محاسبه نمی‌شود (قبلاً صفحه‌ی ۵۰۰۰ حدود یک ثانیه طول می‌کشید).
    if q is None:
        matched_cte = ""
        source, page_where = "products p", where
    else:
        # جستجو: برنامه‌ریز PostgreSQL تعداد نتیجه‌ی ILIKE '%...%' را حدود ۱٪ جدول فرض می‌کند.
        # برای عبارت کمیاب (مثلاً ۱۸۹ نتیجه از ۴۷۵ هزار) به‌جای ایندکس جستجو، ایندکس تاریخ را
        # قدم‌به‌قدم می‌خواند و ده‌ها هزار ردیف را رد می‌کند (۵۵ms گرم، حدود ۳٫۵ ثانیه سرد).
        # MATERIALIZED یعنی اول با ایندکس trigram نتیجه‌ها پیدا شوند و بعد مرتب شوند؛ هزینه
        # متناسب با تعداد نتیجه‌هاست، نه اندازه‌ی کل جدول.
        matched_cte = f"""matched AS MATERIALIZED (
            SELECT p.id, p.created_at, p.price, p.sold_count
            FROM products p
            WHERE {where}
        ),
        """
        source, page_where = "matched p", "TRUE"
    return conn.execute(
        f"""
        WITH {matched_cte}page AS (
            SELECT p.id
            FROM {source}
            WHERE {page_where}
            ORDER BY {order_by}
            LIMIT %s OFFSET %s
        )
        SELECT p.id, p.title, p.price,
               (p.stock > 0) AS in_stock,
               (SELECT pi.image_url FROM product_images pi
                WHERE pi.product_id = p.id
                ORDER BY pi.sort_order, pi.id LIMIT 1) AS main_image_url,
               s.name AS shop_name,
               s.city AS shop_city,
               c.name AS category_name,
               p.rating_avg::float AS rating_avg,
               p.rating_count
        FROM page
        JOIN products p ON p.id = page.id
        JOIN shops s ON s.id = p.shop_id
        JOIN categories c ON c.id = p.category_id
        ORDER BY {order_by}
        """,
        [*params, limit, offset],
    ).fetchall()


def get_active_product_stock(conn: psycopg.Connection, product_id: int) -> Row | None:
    return conn.execute(
        "SELECT id, stock FROM products WHERE id = %s AND is_active = TRUE",
        (product_id,),
    ).fetchone()


def reserve_stock(conn: psycopg.Connection, product_id: int, quantity: int) -> bool:
    """اتمیک: فقط اگر موجودی کافی باشد کم می‌کند و sold_count را زیاد می‌کند."""
    row = conn.execute(
        """
        UPDATE products
        SET stock = stock - %s, sold_count = sold_count + %s
        WHERE id = %s AND stock >= %s
        RETURNING id
        """,
        (quantity, quantity, product_id, quantity),
    ).fetchone()
    return row is not None


def restore_stock(conn: psycopg.Connection, product_id: int, quantity: int) -> None:
    conn.execute(
        """
        UPDATE products
        SET stock = stock + %s, sold_count = GREATEST(sold_count - %s, 0)
        WHERE id = %s
        """,
        (quantity, quantity, product_id),
    )
