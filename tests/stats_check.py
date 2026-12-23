"""Correctness check for the sales statistics endpoints.

Run ONLY against a throw-away database (it creates users, shops, products and orders):
    $env:DATABASE_URL = "postgresql://postgres:PASSWORD@localhost:5432/ecommerce_sec"
    $env:PYTHONUTF8 = "1"
    uv run python -m src.data.migrate
    uv run --with httpx python tests\\stats_check.py

The expected numbers are calculated in Python from the raw rows, independent of the SQL under test.
"""
import sys
import uuid
import warnings
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
warnings.filterwarnings("ignore")

import psycopg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.app import app  # noqa: E402
from src.config import settings  # noqa: E402

SOLD = {"paid", "shipping", "delivered"}
FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def half_up(total, count):
    return (total + count // 2) // count if count else 0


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


def load_rows():
    with psycopg.connect(settings.database_url) as db:
        orders = db.execute(
            "SELECT id, checkout_id, shop_id, total_price, status::text, created_at FROM orders").fetchall()
        items = db.execute("SELECT order_id, product_id, quantity, price_at_purchase FROM order_items").fetchall()
        products = {r[0]: r[1:] for r in db.execute("SELECT id, title, category_id, is_active FROM products")}
    return orders, items, products


def expected(days=None, shop_id=None):
    orders, items, products = load_rows()
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    chosen = [o for o in orders
              if (since is None or o[5] >= since) and (shop_id is None or o[2] == shop_id)]
    sold = {o[0]: o for o in chosen if o[4] in SOLD}
    carts = defaultdict(int)
    for o in sold.values():
        carts[o[1]] += o[3]
    units, revenue, cat_units, cat_orders = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(set)
    for order_id, pid, qty, price in items:
        if order_id in sold:
            units[pid] += qty
            revenue[pid] += qty * price
            cat_units[products[pid][1]] += qty
            cat_orders[products[pid][1]].add(order_id)
    total = sum(o[3] for o in sold.values())
    return {
        "orders": len(sold), "total": total, "avg_order": half_up(total, len(sold)),
        "carts": len(carts), "avg_cart": half_up(sum(carts.values()), len(carts)),
        "by_status": {s: sum(1 for o in chosen if o[4] == s)
                      for s in ("pending", "paid", "shipping", "delivered", "cancelled")},
        "units": units, "revenue": revenue, "products": products,
        "categories": {k: (v, len(cat_orders[k])) for k, v in cat_units.items()},
    }


def compare_all(c, seller, shop_id, days, label):
    q = f"?days={days}" if days else ""
    e = expected(days, shop_id)
    r = c.get(f"/v1/shops/{shop_id}/stats{q}", headers=H(seller)).json()
    check(f"{label} shop: count, total, average",
          (r["orders_count"], r["total_sales"], r["average_order_value"]) == (e["orders"], e["total"], e["avg_order"]),
          (r, e["orders"], e["total"], e["avg_order"]))
    check(f"{label} shop: orders by status", r["orders_by_status"] == e["by_status"], r["orders_by_status"])
    want = sorted(e["units"].items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    got = [(p["product_id"], p["units_sold"], p["revenue"]) for p in r["top_products"]]
    check(f"{label} shop: top products", got == [(p, n, e["revenue"][p]) for p, n in want], got)

    e = expected(days)
    r = c.get(f"/v1/stats/overview{q}", headers=H(seller)).json()
    check(f"{label} platform: overview",
          (r["orders_count"], r["checkouts_count"], r["total_sales"], r["average_cart_value"])
          == (e["orders"], e["carts"], e["total"], e["avg_cart"]), (r, e["avg_cart"]))
    sep = "&" if q else "?"
    r = c.get(f"/v1/stats/top-products{q}{sep}limit=7").json()
    active = [(p, n) for p, n in e["units"].items() if e["products"][p][2]]
    want = sorted(active, key=lambda kv: (-kv[1], kv[0]))[:7]
    check(f"{label} platform: top products", [(p["product_id"], p["units_sold"]) for p in r["items"]] == want, r["items"])
    r = c.get(f"/v1/stats/category-sales{q}").json()
    got = {x["category_id"]: (x["units_sold"], x["orders_count"]) for x in r["items"]}
    check(f"{label} platform: category sales",
          {k: v for k, v in got.items() if v != (0, 0)} == e["categories"], (got, e["categories"]))


with psycopg.connect(settings.database_url) as db:
    if db.execute("SELECT count(*) FROM products").fetchone()[0] > 10_000:
        sys.exit("This database has a lot of data. Run this check on ecommerce_sec only.")

mk = "st" + uuid.uuid4().hex[:8]
with TestClient(app) as c:
    seller, buyer, other = new_user(c, "seller"), new_user(c, "buyer"), new_user(c, "other")
    shop = c.post("/v1/shops", json={"name": "A " + mk}, headers=H(seller)).json()["id"]
    shop2 = c.post("/v1/shops", json={"name": "B " + mk}, headers=H(seller)).json()["id"]
    empty = c.post("/v1/shops", json={"name": "C " + mk}, headers=H(seller)).json()["id"]

    # ---------- دسترسی و اعتبارسنجی
    check("shop stats: anonymous -> 401", c.get(f"/v1/shops/{shop}/stats").status_code == 401)
    check("shop stats: not the owner -> 403", c.get(f"/v1/shops/{shop}/stats", headers=H(other)).status_code == 403)
    check("shop stats: unknown shop -> 404",
          c.get("/v1/shops/2000000000/stats", headers=H(seller)).status_code == 404)
    settings.admin_user_ids = ""
    check("overview: not an admin -> 403", c.get("/v1/stats/overview", headers=H(seller)).status_code == 403)
    check("overview: anonymous -> 401", c.get("/v1/stats/overview").status_code == 401)
    settings.admin_user_ids = str(seller["id"])
    check("days=0 -> 422", c.get("/v1/stats/category-sales?days=0").status_code == 422)
    r = c.get(f"/v1/shops/{empty}/stats", headers=H(seller)).json()
    check("shop without orders -> zeros, no error",
          (r["orders_count"], r["total_sales"], r["average_order_value"], r["top_products"]) == (0, 0, 0, []), r)

    # ---------- محصولات
    with psycopg.connect(settings.database_url) as db:
        cats = [r[0] for r in db.execute("SELECT id FROM categories ORDER BY id LIMIT 2")]
        pids = []
        for i in range(8):
            pids.append(db.execute(
                """INSERT INTO products (shop_id, category_id, title, description, price, stock)
                   VALUES (%s, %s, %s, 'd', %s, 1000) RETURNING id""",
                (shop if i < 6 else shop2, cats[i % len(cats)], f"{mk} {i}", 10_000 + i * 3_333)).fetchone()[0])

    # ---------- یک خرید واقعی از مسیر API (دو غرفه در یک پرداخت) و یک سفارش لغوشده
    addr = c.post("/v1/addresses", json={"province": "p", "city": "c", "address_detail": "d"},
                  headers=H(buyer)).json()["id"]
    r = c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 10_000_000},
               headers={**H(buyer), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text

    def buy(lines):
        total = 0
        for i, qty in lines:
            r = c.post("/v1/cart/items", json={"product_id": pids[i], "quantity": qty}, headers=H(buyer))
            assert r.status_code in (200, 201), r.text
            total += (10_000 + i * 3_333) * qty
        r = c.post("/v1/checkouts", json={"address_id": addr, "receiver_name": "n",
                   "receiver_phone": "09120000000", "expected_total_price": total},
                   headers={**H(buyer), "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text
        return r.json()

    buy([(0, 3), (1, 1), (6, 2)])
    second = buy([(2, 5), (3, 1)])
    buy([(0, 1), (4, 2), (5, 2)])
    r = c.patch(f"/v1/orders/{second['orders'][0]['order_id']}", json={"status": "cancelled"}, headers=H(buyer))
    assert r.status_code == 200, r.text
    compare_all(c, seller, shop, None, "all-time")

    # ---------- یک سفارش قدیمی: باید در days=30 دیده نشود
    with psycopg.connect(settings.database_url) as db:
        old = db.execute(
            """UPDATE orders SET created_at = now() - interval '100 days'
               WHERE id = (SELECT min(id) FROM orders WHERE shop_id = %s AND status <> 'cancelled')
               RETURNING id""", (shop,)).fetchone()[0]
    compare_all(c, seller, shop, 30, "last-30-days")
    a = c.get(f"/v1/shops/{shop}/stats", headers=H(seller)).json()["orders_count"]
    b = c.get(f"/v1/shops/{shop}/stats?days=30", headers=H(seller)).json()["orders_count"]
    check("old order is excluded by days=30", a - b == 1, (old, a, b))

print(f"\n{len(FAILED)} failed" if FAILED else "\nALL PASSED")
sys.exit(1 if FAILED else 0)
