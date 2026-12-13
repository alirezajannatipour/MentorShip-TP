"""دیتابیس تستی را با حجم واقعی‌تر پر می‌کند (کاربر، غرفه، محصول، عکس، آدرس، کیف پول).

حتماً روی یک دیتابیس جدا اجرا کنید (مثلاً ecommerce_load)، نه دیتابیس اصلی:

    1) DATABASE_URL را در .env روی دیتابیس تستی بگذارید
    2) python -m src.data.migrate
    3) python -m loadtest.seed

خروجی: loadtest/tokens.json (توکن خریدارها برای Locust؛ داخل گیت نمی‌رود)
"""

import argparse
import json
import sys
from pathlib import Path

import psycopg

from src.config import settings
from src.utils.security import create_access_token, hash_password

TOKENS_FILE = Path(__file__).parent / "tokens.json"
PASSWORD = "password123"


def load_ids(conn):
    buyers = conn.execute(
        """
        SELECT u.id, u.email, a.id AS address_id
        FROM users u JOIN addresses a ON a.user_id = u.id
        WHERE u.username LIKE 'lt_buyer%' ORDER BY u.id
        """
    ).fetchall()
    min_id, max_id = conn.execute("SELECT min(id), max(id) FROM products").fetchone()
    shop_ids = [r[0] for r in conn.execute("SELECT id FROM shops ORDER BY id")]
    return buyers, min_id, max_id, shop_ids


def write_tokens(buyers, min_id, max_id, shop_ids) -> None:
    TOKENS_FILE.write_text(
        json.dumps(
            {
                "password": PASSWORD,
                "product_min_id": min_id,
                "product_max_id": max_id,
                "shop_ids": shop_ids,
                "buyers": [
                    {
                        "user_id": uid,
                        "email": email,
                        "address_id": address_id,
                        "token": create_access_token(uid, expires_minutes=24 * 60),
                    }
                    for uid, email, address_id in buyers
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def seed_reviews(conn, n: int) -> None:
    """حداکثر n نظر با امتیاز بیشتر بالا (مثل واقعیت) و بعد جمع و تعداد امتیاز هر محصول."""
    conn.execute(
        """
        WITH b AS (SELECT array_agg(id ORDER BY id) AS ids FROM users WHERE username LIKE 'lt_buyer%%'),
             pa AS (SELECT array_agg(id ORDER BY id) AS ids FROM products)
        INSERT INTO reviews (product_id, user_id, rating, comment, created_at)
        SELECT pa.ids[1 + floor(power(random(), 2) * cardinality(pa.ids))::int],
               b.ids[1 + floor(random() * cardinality(b.ids))::int],
               LEAST(5, 1 + floor(power(random(), 0.4) * 5)::int),
               'نظر تست', now() - random() * interval '700 days'
        FROM b, pa, generate_series(1, %s) g
        ON CONFLICT DO NOTHING
        """,
        (n,),
    )
    conn.execute(
        """
        UPDATE products p SET rating_sum = r.s, rating_count = r.c
        FROM (SELECT product_id, sum(rating) AS s, count(*) AS c FROM reviews GROUP BY product_id) r
        WHERE r.product_id = p.id
        """
    )


def seed_orders(conn, n: int) -> None:
    """n پرداخت (هر کدام یک سفارش، دو آیتم و یک تراکنش purchase).

    توزیع عمداً نامتوازن است (مثل واقعیت): توان ۴ روی خریدار و توان ۳ روی غرفه باعث می‌شود
    چند خریدار و چند غرفه ده‌ها هزار سفارش داشته باشند و بیشتر آن‌ها چند تا؛ لیست سفارش‌ها
    فقط با این نوع داده گلوگاه خودش را نشان می‌دهد.
    """
    conn.execute(
        """
        CREATE TEMP TABLE tmp_orders ON COMMIT DROP AS
        WITH b AS (SELECT array_agg(id ORDER BY id) AS ids FROM users WHERE username LIKE 'lt_buyer%%'),
             sh AS (SELECT array_agg(id ORDER BY id) AS ids FROM shops)
        SELECT g,
               b.ids[1 + floor(power(random(), 4) * cardinality(b.ids))::int] AS buyer,
               sh.ids[1 + floor(power(random(), 3) * cardinality(sh.ids))::int] AS shop,
               (ARRAY['paid','paid','shipping','delivered','delivered','delivered',
                      'delivered','delivered','delivered','cancelled'])[1 + floor(random() * 10)::int] AS st,
               now() - random() * interval '730 days' AS ts
        FROM b, sh, generate_series(1, %s) g
        """,
        (n,),
    )
    conn.execute(
        """
        INSERT INTO checkouts (user_id, total_price, receiver_name, receiver_phone,
                               province, city, address_detail, postal_code, created_at)
        SELECT buyer, 100000 + g % 900000, 'گیرنده تست', '09130000000',
               'تهران', 'تهران', 'خیابان تست', '1234567890', ts
        FROM tmp_orders ORDER BY g
        """
    )
    conn.execute(
        """
        INSERT INTO orders (checkout_id, shop_id, total_price, status, created_at)
        SELECT c.id, t.shop, c.total_price, t.st::order_status, c.created_at
        FROM tmp_orders t
        JOIN (SELECT id, total_price, created_at, row_number() OVER (ORDER BY id) AS rn
              FROM checkouts) c ON c.rn = t.g
        ORDER BY t.g
        """
    )
    conn.execute(
        """
        INSERT INTO order_items (order_id, product_id, quantity, price_at_purchase)
        SELECT o.id,
               (SELECT min(id) FROM products)
                 + ((o.id::bigint * 7919 + k * 104729) % (SELECT count(*) FROM products))::int,
               1 + (o.id % 3), 100000
        FROM orders o, generate_series(1, 2) k
        """
    )
    conn.execute(
        """
        INSERT INTO transactions (user_id, amount, type, checkout_id, balance_after, created_at)
        SELECT user_id, total_price, 'purchase', id, 1000000, created_at FROM checkouts
        """
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--products", type=int, default=100_000)
    parser.add_argument("--buyers", type=int, default=2_000)
    parser.add_argument("--sellers", type=int, default=50)
    parser.add_argument(
        "--reviews",
        type=int,
        default=0,
        help="حداکثر تعداد نظر ساختگی (محصولات کم‌شماره پرنظرترند؛ نظرهای تکراری رد می‌شوند)",
    )
    parser.add_argument(
        "--orders",
        type=int,
        default=0,
        help="تعداد پرداخت و سفارش و تراکنش ساختگی (با توزیع نامتوازن: چند خریدار و غرفه‌ی پرسفارش)",
    )
    parser.add_argument(
        "--tokens-only",
        action="store_true",
        help="فقط tokens.json را دوباره بسازد (توکن‌ها ۲۴ ساعت اعتبار دارند؛ داده‌ها دست نمی‌خورند)",
    )
    args = parser.parse_args()

    if args.tokens_only:
        with psycopg.connect(settings.database_url) as conn:
            buyers, min_id, max_id, shop_ids = load_ids(conn)
        if not buyers:
            sys.exit("دیتابیس خریدار تستی ندارد؛ اول بدون --tokens-only اجرا کنید.")
        write_tokens(buyers, min_id, max_id, shop_ids)
        print(f"tokens refreshed for {len(buyers)} buyers -> {TOKENS_FILE}")
        return

    with psycopg.connect(settings.database_url) as conn:
        db_name = conn.execute("SELECT current_database()").fetchone()[0]
        users = conn.execute("SELECT count(*) FROM users").fetchone()[0]
        if users > 0:
            sys.exit(
                f"دیتابیس «{db_name}» از قبل کاربر دارد ({users}). برای جلوگیری از "
                "خراب شدن داده‌ی واقعی، seed فقط روی دیتابیس خالی اجرا می‌شود."
            )
        print(f"seeding database: {db_name}")

        password_hash = hash_password(PASSWORD)  # یک بار؛ همه‌ی کاربران یک رمز دارند

        conn.execute(
            """
            INSERT INTO users (username, email, phone_number, password_hash)
            SELECT 'lt_seller' || g, 'lt_seller' || g || '@loadtest.example',
                   '0912' || lpad(g::text, 7, '0'), %s
            FROM generate_series(1, %s) g
            """,
            (password_hash, args.sellers),
        )
        conn.execute(
            """
            INSERT INTO users (username, email, phone_number, password_hash, wallet_balance)
            SELECT 'lt_buyer' || g, 'lt_buyer' || g || '@loadtest.example',
                   '0913' || lpad(g::text, 7, '0'), %s, 1000000000
            FROM generate_series(1, %s) g
            """,
            (password_hash, args.buyers),
        )
        conn.execute(
            """
            INSERT INTO transactions (user_id, amount, type, balance_after)
            SELECT id, 1000000000, 'deposit', 1000000000
            FROM users WHERE username LIKE 'lt_buyer%'
            """
        )
        conn.execute(
            """
            -- شهر: ۳۰ شهر با توزیع نامتوازن (چند شهر بزرگ، چند شهر کوچک)
            INSERT INTO shops (owner_id, name, description, city)
            SELECT id, 'غرفه تست ' || id, 'غرفه‌ی ساختگی برای تست بار',
                   (ARRAY['تهران','مشهد','اصفهان','شیراز','تبریز','کرج','قم','اهواز','کرمانشاه','ارومیه','رشت','زاهدان','کرمان','همدان','یزد','اردبیل','بندرعباس','اراک','زنجان','سنندج','قزوین','خرم‌آباد','گرگان','ساری','بجنورد','بیرجند','ایلام','شهرکرد','یاسوج','سمنان'])[1 + floor(power(random(), 2) * 30)::int]
            FROM users WHERE username LIKE 'lt_seller%'
            """
        )
        print("users, shops: done")

        conn.execute(
            """
            WITH sh AS (SELECT array_agg(id ORDER BY id) AS ids FROM shops)
            INSERT INTO products
                (shop_id, category_id, title, description, price, stock, sold_count, created_at)
            SELECT sh.ids[1 + g %% cardinality(sh.ids)],
                   1 + g %% 5,
                   (ARRAY['گوشی','لپتاپ','کفش','کتاب','ساعت','کیف','هدفون','پیراهن','قابلمه','تلویزیون','عسل'])[1 + g %% 11]
                     || ' ' ||
                   (ARRAY['مدل الف','مدل ب','پرو','مینی','اسپرت','کلاسیک'])[1 + (g / 10) %% 6]
                     || ' ' || g,
                   'توضیحات محصول شماره ' || g,
                   50000 + (g * 37) %% 5000000,
                   1000000,
                   ((g::bigint * 7919) %% 500)::int,  -- bigint: با int4 از ۲۷۱ هزار محصول به بالا سرریز می‌شد
                   now() - random() * interval '365 days'
            FROM sh, generate_series(1, %s) g
            """,
            (args.products,),
        )
        conn.execute(
            """
            INSERT INTO product_images (product_id, image_url, sort_order)
            SELECT id, 'https://cdn.example.com/p/' || id || '.jpg', 0 FROM products
            """
        )
        conn.execute(
            """
            INSERT INTO product_images (product_id, image_url, sort_order)
            SELECT id, 'https://cdn.example.com/p/' || id || '_2.jpg', 1
            FROM products WHERE id % 3 = 0
            """
        )
        print("products, images: done")

        conn.execute(
            """
            INSERT INTO addresses (user_id, province, city, address_detail, postal_code)
            SELECT id, 'تهران', 'تهران', 'خیابان تست، پلاک ' || id, '1234567890'
            FROM users WHERE username LIKE 'lt_buyer%'
            """
        )
        if args.orders > 0:
            seed_orders(conn, args.orders)
            print("checkouts, orders, order_items, transactions: done")
        if args.reviews > 0:
            seed_reviews(conn, args.reviews)
            print("reviews and product ratings: done")
        conn.commit()

    # VACUUM داخل ترنزکشن اجرا نمی‌شود؛ بعد از بارگذاری انبوه لازم است تا index-only scan کار کند
    with psycopg.connect(settings.database_url, autocommit=True) as vacuum_conn:
        vacuum_conn.execute("VACUUM (ANALYZE)")

    with psycopg.connect(settings.database_url) as conn:
        buyers, min_id, max_id, shop_ids = load_ids(conn)
    write_tokens(buyers, min_id, max_id, shop_ids)
    print(
        f"done: {args.products} products, {len(buyers)} buyers, {len(shop_ids)} shops, "
        f"{args.orders} orders, up to {args.reviews} reviews "
        f"-> {TOKENS_FILE}"
    )


if __name__ == "__main__":
    main()
