"""سناریوی تست بار endpointهای آمار، برای مقایسه‌ی «قبل و بعد از کش» (روی ecommerce_big).

دو نوع کاربر مجازی:
  StatsReader  : داشبورد فروشنده، پرفروش‌ها، فروش دسته‌ها و آمار کلی (ادمین)
  OrderWriter  : همیشه ۲ کاربر؛ خرید واقعی انجام می‌دهد تا آمار در حین تست عوض شود
                 (برای سنجیدن invalidation لازم است)

سرور و Locust باید DATABASE_URL و JWT_SECRET یکسان داشته باشند و ADMIN_USER_IDS تنظیم باشد.
توکن‌ها هنگام شروع ساخته می‌شوند؛ tokens.json و seed --tokens-only لازم نیست.

  uv run --group loadtest locust -f loadtest/locustfile_stats.py --host http://127.0.0.1:8000 \\
      --headless -u 22 -r 5 -t 3m --csv loadtest/results/cache/before/locust --csv-full-history \\
      --html loadtest/results/cache/before/report.html
"""

import random
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg  # noqa: E402
from locust import HttpUser, between, task  # noqa: E402

from src.config import settings  # noqa: E402
from src.utils.security import create_access_token  # noqa: E402


def token(user_id: int) -> str:
    return create_access_token(user_id, expires_minutes=24 * 60)


def auth(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(user_id)}"}


with psycopg.connect(settings.database_url) as db:
    # غرفه‌ها به همراه مالک و تعداد سفارش: غرفه‌ی پرفروش‌تر، بازدید بیشتر
    SHOPS = db.execute(
        """SELECT s.id, s.owner_id, count(o.id)
           FROM shops s JOIN orders o ON o.shop_id = s.id
           GROUP BY s.id ORDER BY s.id"""
    ).fetchall()
    BUYERS = db.execute(
        """SELECT u.id, min(a.id) FROM users u JOIN addresses a ON a.user_id = u.id
           WHERE u.email LIKE 'lt\\_buyer%@loadtest.example'
           GROUP BY u.id ORDER BY u.id"""
    ).fetchall()
    PRODUCT_MIN, PRODUCT_MAX = db.execute("SELECT min(id), max(id) FROM products").fetchone()
    ADMIN_ID = min(settings.admin_ids, default=None)
    admin_exists = db.execute("SELECT 1 FROM users WHERE id = %s", (ADMIN_ID,)).fetchone()
    DB_NAME = db.execute("SELECT current_database()").fetchone()[0]

if not SHOPS or not BUYERS:
    sys.exit(f"database {DB_NAME} has no load-test data; set DATABASE_URL to ecommerce_big")
if ADMIN_ID is None or not admin_exists:
    sys.exit('set ADMIN_USER_IDS to an existing user id, e.g.  $env:ADMIN_USER_IDS = "1"')
SHOP_WEIGHTS = [orders for _, _, orders in SHOPS]
print(f"database={DB_NAME} shops={len(SHOPS)} buyers={len(BUYERS)} admin_user_id={ADMIN_ID}")


def days_params() -> dict[str, int]:
    days = random.choices([None, 30, 7], weights=[2, 2, 1])[0]
    return {} if days is None else {"days": days}


class StatsReader(HttpUser):
    wait_time = between(0.1, 0.5)

    def on_start(self):
        self.admin_headers = auth(ADMIN_ID)
        self.owner_headers = {owner: auth(owner) for _, owner, _ in SHOPS}

    @task(5)
    def shop_stats(self):
        shop_id, owner_id, _ = random.choices(SHOPS, weights=SHOP_WEIGHTS)[0]
        self.client.get(
            f"/v1/shops/{shop_id}/stats",
            params=days_params(),
            headers=self.owner_headers[owner_id],
            name="GET /v1/shops/{id}/stats",
        )

    @task(3)
    def top_products(self):
        self.client.get(
            "/v1/stats/top-products", params=days_params(), name="GET /v1/stats/top-products"
        )

    @task(2)
    def category_sales(self):
        self.client.get(
            "/v1/stats/category-sales", params=days_params(), name="GET /v1/stats/category-sales"
        )

    @task(1)
    def overview(self):
        self.client.get(
            "/v1/stats/overview",
            params=days_params(),
            headers=self.admin_headers,
            name="GET /v1/stats/overview",
        )


class OrderWriter(HttpUser):
    fixed_count = 2  # ثابت، تا نرخ سفارش جدید در اجرای قبل و بعد یکی باشد
    wait_time = between(3, 6)

    @task
    def purchase(self):
        buyer_id, address_id = random.choice(BUYERS)
        headers = auth(buyer_id)
        with self.client.post(
            "/v1/cart/items",
            json={"product_id": random.randint(PRODUCT_MIN, PRODUCT_MAX), "quantity": 1},
            headers=headers,
            name="POST /v1/cart/items",
            catch_response=True,
        ) as r:
            # تمام‌شدن موجودی یا محصول غیرفعال خطای تجاری است، نه مشکل سرویس
            if r.status_code in (409, 422):
                r.success()
        cart = self.client.get("/v1/cart", headers=headers, name="GET /v1/cart")
        if cart.status_code != 200 or not cart.json()["items"]:
            return
        with self.client.post(
            "/v1/checkouts",
            json={
                "address_id": address_id,
                "receiver_name": "load test",
                "receiver_phone": "09123456789",
                "expected_total_price": cart.json()["total_price"],
            },
            headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            name="POST /v1/checkouts",
            catch_response=True,
        ) as r:
            if r.status_code in (409, 422):
                r.success()
