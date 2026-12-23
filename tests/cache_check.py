"""Correctness check for the Redis statistics cache (modes off / ttl / ttl_invalidate).

Needs a running Redis and a throw-away database (it creates users, shops, products and orders).
It uses Redis database number 15 and empties only that one.
    $env:DATABASE_URL = "postgresql://postgres:PASSWORD@localhost:5432/ecommerce_sec"
    $env:PYTHONUTF8 = "1"
    uv run --with httpx python tests\\cache_check.py
"""
import sys
import time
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
from src.connections.redis import get_redis, reset_redis  # noqa: E402
from src.services import stats_cache  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def H(u):
    return {"Authorization": f"Bearer {u['token']}"}


def new_user(c, tag):
    u = uuid.uuid4().hex[:8]
    r = c.post("/v1/auth/register", json={
        "username": f"{tag}_{u}", "email": f"{tag}_{u}@ex.com",
        "phone_number": "09" + str(uuid.uuid4().int % 10**9).zfill(9), "password": "Str0ng-pass-123"})
    assert r.status_code == 201, r.text
    data = r.json()
    data["id"] = data["user"]["id"]
    return data


with psycopg.connect(settings.database_url) as db:
    if db.execute("SELECT count(*) FROM products").fetchone()[0] > 10_000:
        sys.exit("This database has a lot of data. Run this check on ecommerce_sec only.")

settings.redis_url = settings.redis_url.rsplit("/", 1)[0] + "/15"
settings.cache_mode = "off"
settings.stats_cache_ttl_seconds = 60
reset_redis()
try:
    get_redis().ping()
except Exception as exc:
    sys.exit(f"Redis is not reachable ({exc}). Start it in Ubuntu: sudo service redis-server start")
get_redis().flushdb()

with TestClient(app) as c:
    seller, buyer, other = new_user(c, "seller"), new_user(c, "buyer"), new_user(c, "other")
    shop_a = c.post("/v1/shops", json={"name": "cache A"}, headers=H(seller)).json()["id"]
    shop_b = c.post("/v1/shops", json={"name": "cache B"}, headers=H(seller)).json()["id"]
    with psycopg.connect(settings.database_url) as db:
        cat = db.execute("SELECT id FROM categories ORDER BY id LIMIT 1").fetchone()[0]
        product = {}
        for shop in (shop_a, shop_b):
            product[shop] = db.execute(
                """INSERT INTO products (shop_id, category_id, title, description, price, stock)
                   VALUES (%s, %s, 'cache test', 'd', 10000, 1000) RETURNING id""", (shop, cat)).fetchone()[0]
    addr = c.post("/v1/addresses", json={"province": "p", "city": "c", "address_detail": "d"},
                  headers=H(buyer)).json()["id"]
    r = c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 1_000_000},
               headers={**H(buyer), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    settings.admin_user_ids = str(seller["id"])

    def buy(shop):
        r = c.post("/v1/cart/items", json={"product_id": product[shop], "quantity": 1}, headers=H(buyer))
        assert r.status_code in (200, 201), r.text
        r = c.post("/v1/checkouts", json={"address_id": addr, "receiver_name": "n",
                   "receiver_phone": "09120000000", "expected_total_price": 10_000},
                   headers={**H(buyer), "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text
        return r.json()["orders"][0]["order_id"]

    def get(url, user=None):
        r = c.get(url, headers=H(user) if user else {})
        return r.status_code, r.headers.get("x-cache"), r.json()

    def shop_get(shop, query=""):
        return get(f"/v1/shops/{shop}/stats{query}", seller)

    buy(shop_a), buy(shop_b)
    urls = [(f"/v1/shops/{shop_a}/stats", seller), ("/v1/stats/overview", seller),
            ("/v1/stats/top-products", None), ("/v1/stats/category-sales", None)]

    # ---------- off
    states = [get(u, who)[1] for u, who in urls * 2]
    check("off: X-Cache is OFF and nothing is written to Redis",
          states == ["OFF"] * 8 and get_redis().dbsize() == 0, (states, get_redis().dbsize()))

    # ---------- ttl
    settings.cache_mode = "ttl"
    for u, who in urls:
        first, second = get(u, who), get(u, who)
        check(f"ttl: MISS then HIT with the same body  {u}",
              (first[1], second[1]) == ("MISS", "HIT") and first[2] == second[2], (first, second))
    ttls = [get_redis().ttl(k) for k in get_redis().keys("stats:v1:*")]
    check("ttl: every cached entry has an expiry", ttls and all(0 < t <= 60 for t in ttls), ttls)
    before = shop_get(shop_a)[2]["orders_count"]
    buy(shop_a)
    _, state, body = shop_get(shop_a)
    check("ttl: after a new order the old value is still served (stale until TTL)",
          state == "HIT" and body["orders_count"] == before, (state, body["orders_count"], before))
    get_redis().flushdb()
    settings.stats_cache_ttl_seconds = 1
    shop_get(shop_a)
    buy(shop_a)
    time.sleep(1.5)
    _, state, body = shop_get(shop_a)
    check("ttl: after expiry the new value is computed", state == "MISS" and body["orders_count"] == before + 2,
          (state, body["orders_count"], before))
    settings.stats_cache_ttl_seconds = 60

    # ---------- ttl_invalidate
    settings.cache_mode = "ttl_invalidate"
    get_redis().flushdb()
    a0 = shop_get(shop_a)[2]["orders_count"]
    shop_get(shop_a, "?days=30"), shop_get(shop_b)
    o0 = get("/v1/stats/overview", seller)[2]["orders_count"]
    order = buy(shop_a)
    _, state, body = shop_get(shop_a)
    check("invalidate: new order -> that shop is recomputed", state == "MISS" and body["orders_count"] == a0 + 1,
          (state, body["orders_count"], a0))
    _, state, body = shop_get(shop_a, "?days=30")
    check("invalidate: every days variant of the shop is dropped", state == "MISS", state)
    check("invalidate: another shop stays cached", shop_get(shop_b)[1] == "HIT")
    _, state, body = get("/v1/stats/overview", seller)
    check("invalidate: platform stats follow TTL only", state == "HIT" and body["orders_count"] == o0, (state, body))
    r = c.patch(f"/v1/orders/{order}", json={"status": "cancelled"}, headers=H(buyer))
    assert r.status_code == 200, r.text
    _, state, body = shop_get(shop_a)
    check("invalidate: cancelling an order also refreshes the shop",
          state == "MISS" and body["orders_count"] == a0 and body["orders_by_status"]["cancelled"] == 1, (state, body))

    # ---------- دسترسی حتی وقتی جواب در کش است
    check("cached shop stats are still refused to a non-owner (403)",
          get(f"/v1/shops/{shop_a}/stats", other)[0] == 403)
    check("cached shop stats are still refused without a token (401)", get(f"/v1/shops/{shop_a}/stats")[0] == 401)
    check("cached overview is still refused to a non-admin (403)", get("/v1/stats/overview", other)[0] == 403)

    # ---------- سفارشی که وسط محاسبه ثبت می‌شود
    get_redis().flushdb()
    key, _, _ = stats_cache.lookup("shop", "days=None", shop_id=shop_a)  # خواننده نسل را می‌خواند
    stats_cache.invalidate_shops([shop_a])                               # سفارش تازه commit می‌شود
    stats_cache.store(key, {"old": True})                                # خواننده داده‌ی قدیمی را می‌نویسد
    check("a result computed before a new order is never read afterwards",
          stats_cache.lookup("shop", "days=None", shop_id=shop_a)[1] is None)

    metrics = get_redis().hgetall("stats:metrics")
    check("hit and miss counters are recorded", "shop:miss" in metrics, metrics)
    get_redis().flushdb()

    # ---------- Redis خاموش
    good_url = settings.redis_url
    settings.redis_url = "redis://127.0.0.1:1/0"
    reset_redis()
    for u, who in urls:
        started = time.perf_counter()
        status, state, _ = get(u, who)
        check(f"redis down: still 200 (BYPASS)  {u}", (status, state) == (200, "BYPASS"), (status, state))
    try:
        buy(shop_a)
        check("redis down: checkout still works", True)
    except AssertionError as exc:
        check("redis down: checkout still works", False, str(exc))
    settings.redis_url = good_url
    reset_redis()

print(f"\n{len(FAILED)} failed" if FAILED else "\nALL PASSED")
sys.exit(1 if FAILED else 0)
