"""زمان پاسخ هر endpoint روی دیتابیس پر (بدون شبکه؛ خود برنامه و دیتابیس).

برای هر سناریو یک درخواست گرم‌کردن و بعد n درخواست پشت‌سرهم می‌فرستد و میانه و بدترین زمان را
چاپ می‌کند. این ابزار نشان می‌دهد «کدام endpoint با زیاد شدن داده کند می‌شود»؛ برای فشار همزمان
از Locust استفاده کنید.

حتماً روی دیتابیس تستی اجرا کنید (مثل ecommerce_load) که با seed پر شده، ترجیحاً با --orders:

    uv run --with httpx python -m loadtest.endpoint_bench before
    uv run --with httpx python -m loadtest.endpoint_bench after -n 15

آرگومان اول یک برچسب است (نامی که در JSON ذخیره می‌شود). خروجی در loadtest/results/ می‌رود.
نکته: شمارش total لیست محصولات چند ثانیه کش می‌شود (COUNT_CACHE_SECONDS)؛ برای دیدن هزینه‌ی
شمارش بدون کش، با COUNT_CACHE_SECONDS=0 اجرا کنید.
"""

import argparse
import json
import statistics
import sys
import time
import warnings
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient

from src.app import app
from src.config import settings
from src.utils.security import create_access_token

RESULTS = Path(__file__).parent / "results"


def token_header(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, expires_minutes=600)}"}


def discover(conn) -> dict:
    d = {}
    row = conn.execute(
        "SELECT user_id FROM checkouts GROUP BY user_id ORDER BY count(*) DESC LIMIT 1"
    ).fetchone()
    d["heavy_buyer"] = row[0] if row else None
    row = conn.execute(
        "SELECT shop_id FROM orders GROUP BY shop_id ORDER BY count(*) DESC LIMIT 1"
    ).fetchone()
    d["big_shop"] = row[0] if row else conn.execute("SELECT min(id) FROM shops").fetchone()[0]
    if d["big_shop"] is None:
        sys.exit("دیتابیس غرفه ندارد؛ اول `python -m loadtest.seed` را روی یک دیتابیس خالی اجرا کنید.")
    d["shop_owner"] = conn.execute(
        "SELECT owner_id FROM shops WHERE id = %s", (d["big_shop"],)
    ).fetchone()[0]
    d["product"] = conn.execute(
        "SELECT id FROM products ORDER BY id OFFSET (SELECT count(*) / 2 FROM products) LIMIT 1"
    ).fetchone()[0]
    row = conn.execute(
        """
        SELECT o.id, c.user_id FROM orders o JOIN checkouts c ON c.id = o.checkout_id
        ORDER BY o.id OFFSET (SELECT count(*) / 2 FROM orders) LIMIT 1
        """
    ).fetchone()
    d["order"], d["order_buyer"] = row if row else (None, None)
    row = conn.execute(
        "SELECT city FROM shops WHERE city IS NOT NULL GROUP BY city ORDER BY count(*) DESC LIMIT 1"
    ).fetchone()
    d["big_city"] = row[0] if row else "تهران"
    row = conn.execute(
        "SELECT city FROM shops WHERE city IS NOT NULL GROUP BY city ORDER BY count(*) LIMIT 1"
    ).fetchone()
    d["small_city"] = row[0] if row else "سمنان"
    row = conn.execute("SELECT id FROM products ORDER BY rating_count DESC LIMIT 1").fetchone()
    d["popular"] = row[0]
    row = conn.execute(
        "SELECT user_id, count(*) FROM checkouts GROUP BY user_id ORDER BY count(*) LIMIT 1"
    ).fetchone()
    d["light_buyer"], d["light_buyer_orders"] = row if row else (d["heavy_buyer"], 0)
    d["products"] = conn.execute("SELECT count(*) FROM products").fetchone()[0]
    d["orders"] = conn.execute("SELECT count(*) FROM orders").fetchone()[0]
    return d


def scenarios(d: dict) -> list[tuple[str, str, dict | None]]:
    buyer = token_header(d["heavy_buyer"]) if d["heavy_buyer"] else None
    owner = token_header(d["shop_owner"])
    deep = max(1, d["products"] // 100)  # صفحه‌ی عمیق: حدود ۵۰۰ هزار محصول ← صفحه‌ی ۵۰۰۰
    sc = [
        ("products default list", "/v1/products", None),
        (f"products deep page (page={deep})", f"/v1/products?page={deep}&limit=20", None),
        ("search frequent word", "/v1/products?q=گوشی", None),
        ("search rare text", "/v1/products?q=4217", None),
        ("category + sort=price", "/v1/products?category_id=3&sort=price", None),
        ("category (default sort)", "/v1/products?category_id=3", None),
        ("big shop products", f"/v1/products?shop_id={d['big_shop']}", None),
        ("sort=-sold_count", "/v1/products?sort=-sold_count", None),
        ("sort=price", "/v1/products?sort=price", None),
        ("filter price range 5%", "/v1/products?min_price=1000000&max_price=1250000", None),
        ("filter price range 40%", "/v1/products?min_price=1000000&max_price=3000000", None),
        ("filter price range + sort=price", "/v1/products?min_price=1000000&max_price=1250000&sort=price", None),
        ("filter min_rating=4", "/v1/products?min_rating=4", None),
        ("filter min_rating=4.5 + sort=-sold_count", "/v1/products?min_rating=4.5&sort=-sold_count", None),
        ("filter city (big city)", f"/v1/products?city={d['big_city']}", None),
        ("filter city (small city)", f"/v1/products?city={d['small_city']}", None),
        ("filter city (city with no shops)", "/v1/products?city=شهر-بدون-غرفه&sort=-created_at", None),
        ("combo: city + price + rating", f"/v1/products?city={d['big_city']}&min_price=1000000&max_price=1250000&min_rating=4", None),
        ("combo: search + price + rating", "/v1/products?q=عسل&min_price=1000000&max_price=3000000&min_rating=3", None),
        ("shop page products + filters", f"/v1/products?shop_id={d['big_shop']}&min_price=500000&sort=-sold_count", None),
        ("product detail", f"/v1/products/{d['product']}", None),
        ("reviews of a popular product", f"/v1/products/{d['popular']}/reviews", None),
        ("categories", "/v1/categories", None),
    ]
    if d["orders"] and buyer:
        sc += [
            ("heaviest buyer orders", "/v1/orders", buyer),
            ("heaviest buyer orders status=paid", "/v1/orders?status=paid", buyer),
            ("biggest shop orders", f"/v1/shops/{d['big_shop']}/orders", owner),
            ("biggest shop orders status=paid", f"/v1/shops/{d['big_shop']}/orders?status=paid", owner),
            ("heaviest buyer: search orders 'عسل'", "/v1/orders?q=عسل", buyer),
            ("heaviest buyer: search orders rare term", "/v1/orders?q=کوهستانی", buyer),
            (f"lightest buyer ({d['light_buyer_orders']} orders): search 'عسل'", "/v1/orders?q=عسل", token_header(d["light_buyer"])),
            ("biggest shop: search orders 'عسل'", f"/v1/shops/{d['big_shop']}/orders?q=عسل", owner),
            ("order detail", f"/v1/orders/{d['order']}", token_header(d["order_buyer"])),
            ("heaviest buyer wallet transactions", "/v1/wallet/transactions", buyer),
        ]
    return sc


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    warnings.filterwarnings("ignore")
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("-n", type=int, default=10, help="تعداد تکرار هر سناریو")
    args = parser.parse_args()

    with psycopg.connect(settings.database_url) as conn:
        db = conn.execute("SELECT current_database()").fetchone()[0]
        d = discover(conn)
    print(f"database={db}  products={d['products']}  orders={d['orders']}  "
          f"count_cache_seconds={getattr(settings, 'count_cache_seconds', 'n/a (old code)')}")
    results = {}
    with TestClient(app) as client:
        for name, url, headers in scenarios(d):
            first = client.get(url, headers=headers)  # گرم‌کردن (و پر شدن کش شمارش)
            times = []
            for _ in range(args.n):
                t = time.perf_counter()
                client.get(url, headers=headers)
                times.append((time.perf_counter() - t) * 1000)
            body = first.json()
            total = body.get("pagination", {}).get("total") if isinstance(body, dict) else None
            results[name] = {
                "status": first.status_code,
                "median_ms": round(statistics.median(times), 1),
                "worst_ms": round(max(times), 1),
                "total": total,
            }
            print(f"{name:40} {first.status_code}  median {results[name]['median_ms']:8.1f} ms"
                  f"   worst {results[name]['worst_ms']:8.1f} ms   total={total}")
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"endpoint_bench_{args.label}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved -> {out}")


if __name__ == "__main__":
    main()
