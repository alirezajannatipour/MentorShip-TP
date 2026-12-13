"""Correctness check for the product list after the performance changes
(late join, trigram search, count shortcut, count cache).

Run ONLY against a throw-away database (it creates a shop and products):
    $env:DATABASE_URL = "postgresql://postgres:PASSWORD@localhost:5432/ecommerce_sec"
    $env:PYTHONUTF8 = "1"
    uv run python -m src.data.migrate
    uv run --with httpx python tests\\products_check.py

Idea: the expected answer comes from plain SQL on the same rows ("oracle"),
independent of the code under test.
"""
import sys
import uuid
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
warnings.filterwarnings("ignore")

import psycopg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.app import app  # noqa: E402
from src.config import settings  # noqa: E402
from src.services import products as products_service  # noqa: E402
from src.utils.ttl_cache import TTLCache  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def ids(resp):
    return [x["id"] for x in resp.json()["items"]]


marker = "zq" + uuid.uuid4().hex[:8]  # عبارت یکتا؛ فقط محصولات همین تست با آن پیدا می‌شوند

with TestClient(app) as c:
    # ---- setup: یک غرفه و ۴۵ محصول با قیمت و فروش و تاریخ متفاوت (۵ تا غیرفعال)
    r = c.post("/v1/auth/register", json={
        "username": f"pc_{marker}", "email": f"pc_{marker}@ex.com",
        "phone_number": "09" + str(uuid.uuid4().int % 10**9).zfill(9), "password": "Str0ng-pass-123"})
    assert r.status_code == 201, r.text
    uid = r.json()["user"]["id"]
    with psycopg.connect(settings.database_url) as db:
        cat = (db.execute("SELECT id FROM categories LIMIT 1").fetchone()
               or db.execute("INSERT INTO categories (name) VALUES ('cat') RETURNING id").fetchone())[0]
        shop = db.execute("INSERT INTO shops (owner_id, name) VALUES (%s, %s) RETURNING id", (uid, f"shop {marker}")).fetchone()[0]
        for i in range(45):
            db.execute(
                """INSERT INTO products (shop_id, category_id, title, description, price, stock, sold_count, is_active, created_at)
                   VALUES (%s, %s, %s, 'd', %s, 10, %s, %s, now() - (%s || ' hours')::interval)""",
                (shop, cat, f"{marker} کالا {i}" if i % 2 else f"{marker.upper()} item_{i}%",
                 1000 + (i * 37) % 11 * 100, (i * 7) % 13, i % 9 != 0, i))
        db.commit()

        def oracle(order_sql, limit, offset, where=""):
            rows = db.execute(
                f"SELECT id FROM products WHERE shop_id = %s AND is_active {where} ORDER BY {order_sql} LIMIT %s OFFSET %s",
                (shop, limit, offset)).fetchall()
            return [x[0] for x in rows]
        active = db.execute("SELECT count(*) FROM products WHERE shop_id=%s AND is_active", (shop,)).fetchone()[0]

        # ---- ترتیب هر چهار مرتب‌سازی، چند صفحه‌ی پشت‌سرهم، مطابق SQL ساده
        ORDER = {"price": "price ASC, id ASC", "-price": "price DESC, id DESC",
                 "-sold_count": "sold_count DESC, id DESC", "-created_at": "created_at DESC, id DESC"}
        for sort, order_sql in ORDER.items():
            ok = True
            for page in (1, 2, 3, 4):
                got = ids(c.get("/v1/products", params={"shop_id": shop, "sort": sort, "page": page, "limit": 10}))
                ok &= got == oracle(order_sql, 10, (page - 1) * 10)
            check(f"sort={sort}: pages 1-4 match plain SQL", ok)

        # ---- pagination و total در مرز صفحه‌ها (limit=10، ۴۰ محصول فعال)
        check("fixture: 40 active products", active == 40, active)
        for page, expect_len in ((1, 10), (4, 10), (5, 0), (9, 0)):
            r = c.get("/v1/products", params={"shop_id": shop, "page": page, "limit": 10}).json()
            check(f"page {page}: {expect_len} items, total=40, total_pages=4",
                  len(r["items"]) == expect_len and r["pagination"]["total"] == 40 and r["pagination"]["total_pages"] == 4,
                  r["pagination"])
        r = c.get("/v1/products", params={"shop_id": shop, "page": 2, "limit": 25}).json()
        check("partial last page: 15 items, total=40 (count shortcut)", len(r["items"]) == 15 and r["pagination"]["total"] == 40, r["pagination"])
        r = c.get("/v1/products", params={"shop_id": shop, "q": "no-such-" + marker}).json()
        check("no results: total=0, empty list", r["items"] == [] and r["pagination"]["total"] == 0)
        r = c.get("/v1/products", params={"shop_id": shop, "page": 3, "q": "no-such-" + marker}).json()
        check("page past the end of an empty result: total=0", r["pagination"]["total"] == 0)

        # ---- جستجو
        r = c.get("/v1/products", params={"q": marker, "limit": 100}).json()
        check("search finds all 40 active, case-insensitive (both spellings)", r["pagination"]["total"] == 40, r["pagination"])
        r = c.get("/v1/products", params={"q": "item_", "shop_id": shop, "limit": 100}).json()
        n_item = db.execute("SELECT count(*) FROM products WHERE shop_id=%s AND is_active AND title LIKE %s", (shop, "%item\\_%")).fetchone()[0]
        check("search with underscore is literal (not a wildcard)", r["pagination"]["total"] == n_item, f"{r['pagination']['total']} vs {n_item}")
        r = c.get("/v1/products", params={"q": "%", "shop_id": shop}).json()
        n_pct = db.execute("SELECT count(*) FROM products WHERE shop_id=%s AND is_active AND title LIKE %s", (shop, "%\\%%")).fetchone()[0]
        check("search with % is literal", r["pagination"]["total"] == n_pct, f"{r['pagination']['total']} vs {n_pct}")
        for sort, order_sql in ORDER.items():
            got = ids(c.get("/v1/products", params={"q": marker, "sort": sort, "limit": 15, "page": 2}))
            check(f"search + sort={sort}, page 2 matches plain SQL", got == oracle(order_sql, 15, 15, "AND title ILIKE '%%' || '" + marker + "' || '%%'"))

        # ---- محصول غیرفعال هیچ‌وقت در لیست نیست
        inactive = [x[0] for x in db.execute("SELECT id FROM products WHERE shop_id=%s AND NOT is_active", (shop,))]
        got = set(ids(c.get("/v1/products", params={"shop_id": shop, "limit": 100})))
        check("inactive products never listed", not (got & set(inactive)) and len(got) == 40)

        # ---- کش شمارش
        products_service._count_cache.clear()
        params = {"shop_id": shop, "limit": 10}
        first = c.get("/v1/products", params=params).json()["pagination"]["total"]
        db.execute("UPDATE products SET is_active = TRUE WHERE id = %s", (inactive[0],)); db.commit()
        again = c.get("/v1/products", params=params).json()["pagination"]["total"]
        if settings.count_cache_seconds > 0:
            check("count cache: total may lag up to the TTL (documented trade-off)", first == 40 and again == 40, f"{first}, {again}")
        else:
            check("cache disabled: total is fresh immediately", again == 41, again)
        products_service._count_cache.clear()
        fresh = c.get("/v1/products", params=params).json()["pagination"]["total"]
        check("after clearing the cache the total is exact again", fresh == 41, fresh)
        r = c.get("/v1/products", params={"shop_id": shop, "limit": 10, "page": 5}).json()
        check("stale cache never makes total smaller than the rows shown", r["pagination"]["total"] >= 41, r["pagination"])

# ---- TTLCache (واحد، با ساعت ساختگی)
t = [0.0]
cache = TTLCache(10, max_entries=3, clock=lambda: t[0])
cache.set("a", 1); cache.set("b", 2)
check("TTL: value available before expiry", cache.get("a") == 1)
t[0] = 11
check("TTL: value gone after expiry", cache.get("a") is None)
for k in "wxyz":
    cache.set(k, 1)
check("TTL: max_entries respected", len(cache._data) <= 3, len(cache._data))
off = TTLCache(0)
off.set("a", 1)
check("TTL: ttl=0 disables the cache", off.get("a") is None)

print(f"\n{'ALL PASSED' if not FAILED else 'FAILED: ' + str(FAILED)}")
sys.exit(1 if FAILED else 0)
