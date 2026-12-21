"""کاربرهای مجازی برای endpointهای جدید: فیلتر قیمت، امتیاز و شهر، نظرات، جستجو در سفارش‌ها.

جدا از locustfile.py نوشته شده تا سناریوی اصلی دست‌نخورده بماند (مقایسه‌ی قبل و بعد روی همان
سناریو ممکن باشد). برای اجرای هر دو سناریو با هم، هر دو فایل را به locust بدهید:

  locust -f loadtest/locustfile.py,loadtest/locustfile_filters.py,loadtest/stages.py \\
         --host http://127.0.0.1:8000 --headless ...

نیاز به داده‌ای دارد که با `loadtest.seed` (نسخه‌ی جدید) ساخته شده باشد: شهر غرفه‌ها و نظرها.
"""

import base64
import json
import random
import time
from pathlib import Path

from locust import HttpUser, between, events, task

DATA = json.loads((Path(__file__).parent / "tokens.json").read_text(encoding="utf-8"))
PRODUCT_MIN, PRODUCT_MAX = DATA["product_min_id"], DATA["product_max_id"]
SHOP_IDS = DATA["shop_ids"]
BUYERS = DATA["buyers"]

# همان فهرست شهرهای seed.py
CITIES = [
    "تهران", "مشهد", "اصفهان", "شیراز", "تبریز", "کرج", "قم", "اهواز", "کرمانشاه", "ارومیه",
    "رشت", "زاهدان", "کرمان", "همدان", "یزد", "اردبیل", "بندرعباس", "اراک", "زنجان", "سنندج",
    "قزوین", "خرم‌آباد", "گرگان", "ساری", "بجنورد", "بیرجند", "ایلام", "شهرکرد", "یاسوج", "سمنان",
]
SORTS = ["price", "-price", "-sold_count", "-created_at"]
ORDER_TERMS = ["عسل", "کتاب", "کفش", "ساعت"]


class FilterBrowserUser(HttpUser):
    """مشتری‌ای که با فیلتر محصول پیدا می‌کند (بدون ورود)."""

    weight = 3
    wait_time = between(1, 3)

    @task(3)
    def price_and_rating(self):
        low = random.randint(50_000, 3_000_000)
        params = {
            "min_price": low,
            "max_price": low + random.choice([250_000, 1_000_000]),
            "sort": random.choice(SORTS),
        }
        if random.random() < 0.5:
            params["min_rating"] = random.choice([3, 4, 4.5])
        self.client.get("/v1/products", params=params, name="GET /v1/products?price&rating")

    @task(3)
    def city(self):
        self.client.get(
            "/v1/products",
            params={"city": random.choice(CITIES), "sort": random.choice(SORTS)},
            name="GET /v1/products?city",
        )

    @task(2)
    def shop_page_filtered(self):
        self.client.get(
            "/v1/products",
            params={"shop_id": random.choice(SHOP_IDS), "sort": "-sold_count", "min_price": 500_000},
            name="GET /v1/products?shop_id&filters",
        )

    @task(2)
    def reviews(self):
        pid = random.randint(PRODUCT_MIN, PRODUCT_MAX)
        self.client.get(f"/v1/products/{pid}/reviews", name="GET /v1/products/{id}/reviews")


class OrderSearchUser(HttpUser):
    """خریدار واردشده که در سفارش‌های خودش جستجو می‌کند."""

    weight = 1
    wait_time = between(2, 5)

    def on_start(self):
        buyer = random.choice(BUYERS)
        self.client.headers.update({"Authorization": f"Bearer {buyer['token']}"})

    @task
    def search_my_orders(self):
        self.client.get(
            "/v1/orders", params={"q": random.choice(ORDER_TERMS)}, name="GET /v1/orders?q="
        )


def _token_exp(token: str) -> float:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])


@events.test_start.add_listener
def stop_if_tokens_expired(environment, **_kwargs):
    """توکن‌های tokens.json فقط ۲۴ ساعت اعتبار دارند. با توکن منقضی همه‌ی درخواست‌های خریدار ۴۰۱
    می‌گیرند و نتیجه (خطای ۲۰٪ و نبودن checkout) بی‌معنی می‌شود؛ پس قبل از شروع متوقف می‌کنیم."""
    remaining = min(_token_exp(b["token"]) for b in BUYERS[:100]) - time.time()
    if remaining < 600:
        print(
            "\nخطا: توکن‌های خریدارها منقضی شده‌اند یا کمتر از ۱۰ دقیقه به انقضا مانده.\n"
            "اول این دستور را بزنید و بعد تست را دوباره اجرا کنید:\n"
            "  uv run --group loadtest python -m loadtest.seed --tokens-only\n"
        )
        environment.process_exit_code = 1
        environment.runner.quit()
