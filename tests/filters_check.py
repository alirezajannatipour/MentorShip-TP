"""Correctness check for the new filters, reviews and order search.

Run ONLY against a throw-away database (it creates users, a shop, products, orders, reviews):
    $env:DATABASE_URL = "postgresql://postgres:PASSWORD@localhost:5432/ecommerce_sec"
    $env:PYTHONUTF8 = "1"
    uv run python -m src.data.migrate
    uv run --with httpx python tests\\filters_check.py

The expected answers come from plain SQL on the same rows ("oracle"), independent of the code under test.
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

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def H(u):
    return {"Authorization": f"Bearer {u['token']}"}


def new_user(c, tag):
    u = uuid.uuid4().hex[:8]
    r = c.post("/v1/auth/register", json={"username": f"{tag}_{u}", "email": f"{tag}_{u}@ex.com",
               "phone_number": "09" + str(uuid.uuid4().int % 10**9).zfill(9), "password": "Str0ng-pass-123"})
    assert r.status_code == 201, r.text
    return r.json()


def ids(resp):
    return [x["id"] for x in resp.json()["items"]]


mk = "zf" + uuid.uuid4().hex[:8]  # نشانه‌ی یکتا برای عنوان محصولات همین تست
with TestClient(app) as c:
    seller, buyer, other = new_user(c, "seller"), new_user(c, "buyer"), new_user(c, "other")
    with psycopg.connect(settings.database_url) as db:
        cat = (db.execute("SELECT id FROM categories LIMIT 1").fetchone()
               or db.execute("INSERT INTO categories (name) VALUES ('cat') RETURNING id").fetchone())[0]
    # دو غرفه در دو شهر (از طریق API، تا ستون city هم تست شود)
    shop_a = c.post("/v1/shops", json={"name": "A", "city": "شهر-" + mk}, headers=H(seller)).json()
    shop_b = c.post("/v1/shops", json={"name": "B", "city": "دیگر-" + mk}, headers=H(seller)).json()
    check("shop creation stores and returns city", shop_a["city"] == "شهر-" + mk)
    check("public shop page returns city", c.get(f"/v1/shops/{shop_a['id']}").json()["city"] == "شهر-" + mk)
    # ۳۰ محصول: قیمت‌های متفاوت، دو غرفه، چند تا «عسل»
    with psycopg.connect(settings.database_url) as db:
        for i in range(30):
            shop = shop_a["id"] if i < 20 else shop_b["id"]
            title = f"{mk} عسل طبیعی {i}" if i % 4 == 0 else f"{mk} کالا {i}"
            db.execute("""INSERT INTO products (shop_id, category_id, title, description, price, stock, sold_count)
                          VALUES (%s, %s, %s, 'd', %s, 10, %s)""", (shop, cat, title, 100_000 + i * 50_000, (i * 7) % 11))
        db.commit()
        pids = [r[0] for r in db.execute("SELECT id FROM products WHERE title LIKE %s ORDER BY id", (mk + "%",))]
        honey_ids = [r[0] for r in db.execute("SELECT id FROM products WHERE title LIKE %s ORDER BY id", (mk + "% عسل %",))]

    # ---------- نظرات و امتیاز
    def review(user, pid, rating, comment="x"):
        return c.post(f"/v1/products/{pid}/reviews", json={"rating": rating, "comment": comment}, headers=H(user))
    r = review(buyer, pids[0], 5)
    check("review created (201) with username and not verified", r.status_code == 201 and r.json()["rating"] == 5 and not r.json()["is_verified_purchase"], r.text[:150])
    check("duplicate review by the same user -> 409", review(buyer, pids[0], 4).status_code == 409)
    check("rating 0 / 6 rejected (422)", review(other, pids[1], 0).status_code == 422 and review(other, pids[1], 6).status_code == 422)
    check("anonymous cannot review (401)", c.post(f"/v1/products/{pids[0]}/reviews", json={"rating": 3}).status_code == 401)
    check("review on unknown product -> 404", review(buyer, 2_000_000_000, 3).status_code == 404)
    review(other, pids[0], 4); review(other, pids[1], 3); review(seller, pids[2], 5)
    review(buyer, pids[2], 4); review(other, pids[2], 4)
    det = c.get(f"/v1/products/{pids[0]}").json()
    check("product detail rating_summary = average 4.5 of 2 reviews", det["rating_summary"] == {"average": 4.5, "count": 2}, det["rating_summary"])
    with psycopg.connect(settings.database_url) as db:
        o_sum, o_cnt = db.execute("SELECT sum(rating), count(*) FROM reviews WHERE product_id=%s", (pids[0],)).fetchone()
        a, cnt = db.execute("SELECT rating_avg, rating_count FROM products WHERE id=%s", (pids[0],)).fetchone()
    check("aggregate on product equals SQL over reviews", cnt == o_cnt and float(a) == round(o_sum / o_cnt, 2))
    rl = c.get(f"/v1/products/{pids[0]}/reviews").json()
    check("review list: newest first, total = number of reviews", rl["pagination"]["total"] == 2 and rl["items"][0]["rating"] == 4 and len(rl["items"]) == 2)
    check("review list of unknown product -> 404", c.get("/v1/products/2000000000/reviews").status_code == 404)

    # ---------- فیلترها (مقایسه با SQL ساده؛ محدود به محصولات همین تست با q=mk)
    with psycopg.connect(settings.database_url) as db:
        def oracle(where, params, order="id"):
            return [r[0] for r in db.execute(
                f"SELECT p.id FROM products p JOIN shops s ON s.id=p.shop_id WHERE p.is_active AND p.title LIKE %s AND {where} ORDER BY {order}", (mk + "%", *params))]
        base = {"q": mk, "limit": 100, "sort": "price"}
        got = ids(c.get("/v1/products", params={**base, "min_price": 400_000, "max_price": 900_000}))
        check("price range [400k, 900k] matches SQL", got == oracle("p.price BETWEEN 400000 AND 900000", [], "p.price, p.id"))
        check("min_price only", ids(c.get("/v1/products", params={**base, "min_price": 1_000_000})) == oracle("p.price >= 1000000", [], "p.price, p.id"))
        check("max_price only", ids(c.get("/v1/products", params={**base, "max_price": 300_000})) == oracle("p.price <= 300000", [], "p.price, p.id"))
        r = c.get("/v1/products", params={"min_price": 900_000, "max_price": 100_000})
        check("min_price > max_price -> 422 INVALID_PRICE_RANGE", r.status_code == 422 and r.json()["error"]["code"] == "INVALID_PRICE_RANGE")
        check("negative price rejected (422)", c.get("/v1/products", params={"min_price": -1}).status_code == 422)
        check("city filter matches SQL", sorted(ids(c.get("/v1/products", params={**base, "city": "شهر-" + mk}))) == oracle("s.city = %s", ["شهر-" + mk]))
        check("city filter: unknown city -> empty", c.get("/v1/products", params={**base, "city": "نیست-" + mk}).json()["pagination"]["total"] == 0)
        check("min_rating=4 matches SQL (rated >= 4 only)", sorted(ids(c.get("/v1/products", params={**base, "min_rating": 4}))) == oracle("p.rating_count > 0 AND p.rating_avg >= 4", []))
        check("min_rating=4.5 (float) matches SQL", sorted(ids(c.get("/v1/products", params={**base, "min_rating": 4.5}))) == oracle("p.rating_count > 0 AND p.rating_avg >= 4.5", []))
        check("min_rating=0 means no rating filter", c.get("/v1/products", params={**base, "min_rating": 0}).json()["pagination"]["total"] == 30)
        check("min_rating > 5 rejected (422)", c.get("/v1/products", params={"min_rating": 5.5}).status_code == 422)
        combo = c.get("/v1/products", params={**base, "city": "شهر-" + mk, "min_price": 300_000, "min_rating": 3})
        check("city + price + rating combined matches SQL", sorted(ids(combo)) == oracle("s.city = %s AND p.price >= 300000 AND p.rating_count > 0 AND p.rating_avg >= 3", ["شهر-" + mk]))
        sold = ids(c.get("/v1/products", params={"q": mk, "limit": 100, "sort": "-sold_count", "city": "شهر-" + mk}))
        check("sort=-sold_count with city filter matches SQL", sold == oracle("s.city = %s", ["شهر-" + mk], "p.sold_count DESC, p.id DESC"))
        pg = c.get("/v1/products", params={"q": mk, "limit": 7, "page": 3, "min_price": 200_000, "sort": "price"}).json()
        check("filters + pagination: page 3 of 7", ([x["id"] for x in pg["items"]] == oracle("p.price >= 200000", [], "p.price, p.id")[14:21]) and pg["pagination"]["total"] == len(oracle("p.price >= 200000", [])))
    # شهری با چند غرفه و شهری بدون غرفه (فیلتر شهر اول شناسه‌ی غرفه‌های آن شهر را پیدا می‌کند)
    mk2 = "zg" + uuid.uuid4().hex[:8]
    shop_c = c.post("/v1/shops", json={"name": "C", "city": "شهر-" + mk}, headers=H(seller)).json()
    with psycopg.connect(settings.database_url) as db:
        for shop_id, n in ((shop_a["id"], 1), (shop_c["id"], 2), (shop_b["id"], 1)):
            for i in range(n):
                db.execute("""INSERT INTO products (shop_id, category_id, title, description, price, stock)
                              VALUES (%s, %s, %s, 'd', 5000, 1)""", (shop_id, cat, f"{mk2} کالا {shop_id}-{i}"))
        db.commit()
    two = c.get("/v1/products", params={"q": mk2, "city": "شهر-" + mk, "limit": 100}).json()
    check("city with two shops returns the products of both (and not of other cities)", two["pagination"]["total"] == 3 and len(two["items"]) == 3, two["pagination"])
    none = c.get("/v1/products", params={"q": mk2, "city": "شهر-بدون-غرفه-" + mk, "sort": "-sold_count"}).json()
    check("city without any shop: empty list, total 0", none["items"] == [] and none["pagination"]["total"] == 0)
    item = c.get("/v1/products", params={**base, "limit": 1}).json()["items"][0]
    check("list item carries rating_avg, rating_count, shop_city", {"rating_avg", "rating_count", "shop_city"} <= item.keys())

    # ---------- جستجوی سفارش‌ها: خریدار یک عسل و یک کالای دیگر می‌خرد
    c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 50_000_000}, headers={**H(buyer), "Idempotency-Key": str(uuid.uuid4())})
    c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 50_000_000}, headers={**H(other), "Idempotency-Key": str(uuid.uuid4())})
    def buy(user, product_id):
        addr = c.post("/v1/addresses", json={"province": "p", "city": "c", "address_detail": "street 1"}, headers=H(user)).json()
        c.post("/v1/cart/items", json={"product_id": product_id, "quantity": 1}, headers=H(user))
        price = c.get(f"/v1/products/{product_id}").json()["price"]
        r = c.post("/v1/checkouts", json={"address_id": addr["id"], "receiver_name": "B", "receiver_phone": "09120000000", "expected_total_price": price}, headers={**H(user), "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text
    non_honey = [p for p in pids if p not in honey_ids]
    buy(buyer, honey_ids[0]); buy(buyer, non_honey[0]); buy(buyer, honey_ids[1]); buy(other, honey_ids[2])
    mine = c.get("/v1/orders", headers=H(buyer)).json()
    check("buyer has 3 orders without search", mine["pagination"]["total"] == 3)
    hit = c.get("/v1/orders", params={"q": "عسل"}, headers=H(buyer)).json()
    check("order search q=عسل finds exactly the 2 honey orders of the buyer", hit["pagination"]["total"] == 2 and len(hit["items"]) == 2, hit["pagination"])
    check("order search does not leak other buyers' orders", all(o["order_id"] in {x["order_id"] for x in mine["items"]} for o in hit["items"]))
    check("order search with no match -> empty", c.get("/v1/orders", params={"q": "zzxq-" + mk}, headers=H(buyer)).json()["pagination"]["total"] == 0)
    check("order search is case-insensitive substring of the title", c.get("/v1/orders", params={"q": mk.upper()}, headers=H(buyer)).json()["pagination"]["total"] == 3)
    check("order search + status filter", c.get("/v1/orders", params={"q": "عسل", "status": "paid"}, headers=H(buyer)).json()["pagination"]["total"] == 2
          and c.get("/v1/orders", params={"q": "عسل", "status": "delivered"}, headers=H(buyer)).json()["pagination"]["total"] == 0)
    check("order search: wildcard % is literal", c.get("/v1/orders", params={"q": "%"}, headers=H(buyer)).json()["pagination"]["total"] == 0)
    check("order search page 2 with limit=1 (total from cache/shortcut stays 2)", (lambda r: len(r["items"]) == 1 and r["pagination"]["total"] == 2)(c.get("/v1/orders", params={"q": "عسل", "limit": 1, "page": 2}, headers=H(buyer)).json()))
    check("anonymous cannot search orders (401)", c.get("/v1/orders", params={"q": "عسل"}).status_code == 401)
    shop_hits = c.get(f"/v1/shops/{shop_a['id']}/orders", params={"q": "عسل"}, headers=H(seller)).json()
    with psycopg.connect(settings.database_url) as db:
        expected = db.execute("""SELECT count(DISTINCT o.id) FROM orders o JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id
                                 WHERE o.shop_id=%s AND p.title ILIKE '%%عسل%%'""", (shop_a["id"],)).fetchone()[0]
    check("shop order search matches SQL", shop_hits["pagination"]["total"] == expected and expected == 3, (shop_hits["pagination"], expected))
    check("shop order search needs the shop owner (403 for others)", c.get(f"/v1/shops/{shop_a['id']}/orders", params={"q": "عسل"}, headers=H(buyer)).status_code == 403)

    # ---------- نظر «خرید تأییدشده»: بعد از تحویل سفارش
    oid = hit["items"][0]["order_id"]
    sh = c.patch(f"/v1/orders/{oid}", json={"status": "shipping"}, headers=H(seller)); dl = c.patch(f"/v1/orders/{oid}", json={"status": "delivered"}, headers=H(buyer))
    bought = c.get(f"/v1/orders/{oid}", headers=H(buyer)).json()["items"][0]["product_id"]
    rv = review(buyer, bought, 5)
    check("review after a delivered order is marked verified purchase", sh.status_code == 200 and dl.status_code == 200 and rv.status_code == 201 and rv.json()["is_verified_purchase"], rv.text[:120])

print(f"\n{'ALL PASSED' if not FAILED else 'FAILED: ' + str(FAILED)}")
sys.exit(1 if FAILED else 0)
