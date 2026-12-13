"""Security smoke test for the e-commerce API (attacker's-eye view).

Run it ONLY against a throw-away database (it creates users, shops, orders and sends 100+ failed logins) (it creates users, shops, orders).
PowerShell, from the project root:
    $env:DATABASE_URL = "postgresql://postgres:PASSWORD@localhost:5432/ecommerce_sec"
    $env:PYTHONUTF8 = "1"
    uv run python -m src.data.migrate
    uv run --with httpx python tests\\security_check.py

Output legend:
  PASS     a defence that should hold, holds
  FAIL     a defence that should hold, is broken  (fix this first)
  OPEN     a known weakness is still present      (see the report)
  FIXED    that known weakness is gone
  INFO     just a fact worth knowing
"""
import base64
import json
import random
import statistics
import sys
import time
import uuid
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
warnings.filterwarnings("ignore")

import jwt as pyjwt  # noqa: E402
import psycopg  # noqa: E402
from argon2 import PasswordHasher  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.app import app  # noqa: E402
from src.config import Settings, settings  # noqa: E402

try:
    from src.utils.rate_limit import FailureLimiter, reset_all  # noqa: E402
except ImportError:  # کد قدیمی، قبل از اضافه‌شدن محدودیت ورود
    FailureLimiter = None

    def reset_all():
        pass

COUNT = {"PASS": 0, "FAIL": 0, "OPEN": 0, "FIXED": 0, "INFO": 0}


def say(kind, name, detail=""):
    COUNT[kind] += 1
    print(f"{kind:5} {name}" + (f"  -> {detail}" if detail else ""))


def check(name, cond, detail=""):
    say("PASS" if cond else "FAIL", name, detail)


def weakness(name, still_open, detail=""):
    say("OPEN" if still_open else "FIXED", name, detail)


def b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def H(u):
    return {"Authorization": f"Bearer {u['token']}"}


def new_user(c, tag):
    u = uuid.uuid4().hex[:8]
    r = c.post("/v1/auth/register", json={
        "username": f"{tag}_{u}", "email": f"{tag}_{u}@ex.com",
        "phone_number": f"09{random.randint(10**8, 10**9 - 1)}", "password": "Str0ng-pass-123"})
    assert r.status_code == 201, r.text
    return r.json()


def idem():
    return {"Idempotency-Key": str(uuid.uuid4())}


with TestClient(app) as c:
    seller, buyer, eve = new_user(c, "seller"), new_user(c, "buyer"), new_user(c, "eve")
    with psycopg.connect(settings.database_url) as db:
        row = db.execute("SELECT id FROM categories LIMIT 1").fetchone() or \
            db.execute("INSERT INTO categories (name) VALUES ('cat') RETURNING id").fetchone()
        db.commit()
        cat = row[0]
    shop = c.post("/v1/shops", json={"name": "S"}, headers=H(seller)).json()
    prod = c.post("/v1/products", json={"shop_id": shop["id"], "category_id": cat, "title": "tv",
                                        "price": 1000, "stock": 5}, headers=H(seller)).json()

    print("\n== 1. SQL injection ==")
    r = c.post("/v1/auth/login", json={"username": "x' OR '1'='1", "password": "whatever"})
    check("login username=\"x' OR '1'='1\" does not log in", r.status_code == 401, r.status_code)
    r = c.get("/v1/products", params={"q": "'; DROP TABLE products; --"})
    check("search q='; DROP TABLE products; --  returns 0 results", r.status_code == 200 and r.json()["pagination"]["total"] == 0)
    with psycopg.connect(settings.database_url) as db:
        check("products table still exists", db.execute("SELECT count(*) FROM products").fetchone()[0] >= 1)
    check("sort='price; DROP TABLE users' rejected", c.get("/v1/products", params={"sort": "price; DROP TABLE users"}).status_code == 422)
    check("category_id='1 OR 1=1' rejected", c.get("/v1/products", params={"category_id": "1 OR 1=1"}).status_code == 422)
    r = c.get("/v1/products", params={"q": "%"})
    with psycopg.connect(settings.database_url) as db:  # فقط عنوان‌هایی که خودشان % دارند باید پیدا شوند
        literal_pct = db.execute("SELECT count(*) FROM products WHERE is_active AND title LIKE %s", ("%\\%%",)).fetchone()[0]
    check("LIKE wildcard q=% is escaped (matches only titles that really contain %)", r.json()["pagination"]["total"] == literal_pct, f"total={r.json()['pagination']['total']}, titles with a literal %: {literal_pct}")
    check("orders ?status=\"paid' OR '1'='1\" rejected", c.get("/v1/orders", params={"status": "paid' OR '1'='1"}, headers=H(buyer)).status_code == 422)

    print("\n== 2. Authorization (can A touch B's things?) ==")
    check("Eve cannot create a product in the seller's shop", c.post("/v1/products", json={"shop_id": shop["id"], "category_id": cat, "title": "x", "price": 1, "stock": 1}, headers=H(eve)).status_code == 403)
    check("Eve cannot read the seller's shop orders", c.get(f"/v1/shops/{shop['id']}/orders", headers=H(eve)).status_code == 403)
    check("anonymous cannot read shop orders", c.get(f"/v1/shops/{shop['id']}/orders").status_code == 401)
    c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 1_000_000}, headers={**H(buyer), **idem()})
    item = c.post("/v1/cart/items", json={"product_id": prod["id"], "quantity": 2}, headers=H(buyer)).json()["item_id"]
    check("Eve cannot PATCH the buyer's cart item", c.patch(f"/v1/cart/items/{item}", json={"quantity": 9}, headers=H(eve)).status_code == 404)
    check("Eve cannot DELETE the buyer's cart item", c.delete(f"/v1/cart/items/{item}", headers=H(eve)).status_code == 404)
    addr = c.post("/v1/addresses", json={"province": "p", "city": "c", "address_detail": "street 1"}, headers=H(buyer)).json()
    check("Eve cannot DELETE the buyer's address", c.delete(f"/v1/addresses/{addr['id']}", headers=H(eve)).status_code == 404)
    co = c.post("/v1/checkouts", json={"address_id": addr["id"], "receiver_name": "B", "receiver_phone": "09120000000", "expected_total_price": 2000}, headers={**H(buyer), **idem()})
    check("buyer can check out (setup)", co.status_code == 201, co.status_code)
    oid = c.get("/v1/orders", headers=H(buyer)).json()["items"][0]["order_id"]
    check("Eve cannot read the order", c.get(f"/v1/orders/{oid}", headers=H(eve)).status_code == 404)
    check("Eve cannot cancel the order", c.patch(f"/v1/orders/{oid}", json={"status": "cancelled"}, headers=H(eve)).status_code == 404)
    check("Eve cannot read the checkout", c.get(f"/v1/checkouts/{co.json()['checkout_id']}", headers=H(eve)).status_code == 404)
    check("buyer cannot mark own order 'shipping' (403)", c.patch(f"/v1/orders/{oid}", json={"status": "shipping"}, headers=H(buyer)).status_code == 403)
    check("seller cannot jump paid->delivered to get paid early (409)", c.patch(f"/v1/orders/{oid}", json={"status": "delivered"}, headers=H(seller)).status_code == 409)
    check("buyer cannot read the shop's orders", c.get(f"/v1/shops/{shop['id']}/orders", headers=H(buyer)).status_code == 403)
    body = json.dumps(c.get(f"/v1/orders/{oid}", headers=H(seller)).json())
    check("seller sees the order but not buyer's email/username", buyer["user"]["email"] not in body and buyer["user"]["username"] not in body)
    u = uuid.uuid4().hex[:8]
    r = c.post("/v1/auth/register", json={"username": f"m_{u}", "email": f"m_{u}@ex.com", "phone_number": f"09{random.randint(10**8, 10**9 - 1)}", "password": "Str0ng-pass-123", "wallet_balance": 999999, "id": 1})
    me = c.get("/v1/users/me", headers={"Authorization": f"Bearer {r.json()['token']}"}).json()
    check("mass assignment: extra fields wallet_balance/id on register ignored", me["wallet_balance"] == 0 and me["id"] != 1)

    print("\n== 3. Tokens (JWT) ==")
    tok = seller["token"]
    h, p, s = tok.split(".")
    payload = pyjwt.decode(tok, options={"verify_signature": False})
    life_min = (payload["exp"] - payload["iat"]) / 60
    weakness("access token lives longer than 60 minutes and there is no refresh/revoke", life_min > 60, f"{life_min:.0f} minutes, claims={sorted(payload)}")
    forged = f"{h}.{b64({**payload, 'sub': str(buyer['user']['id'])})}.{s}"
    check("payload tampered (sub -> buyer) rejected", c.get("/v1/users/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401)
    check("alg=none token rejected", c.get("/v1/users/me", headers={"Authorization": f"Bearer {b64({'alg': 'none', 'typ': 'JWT'})}.{b64(payload)}."}).status_code == 401)
    now = datetime.now(timezone.utc)
    sub = str(seller["user"]["id"])
    for label, t in {
        "expired token": pyjwt.encode({"sub": sub, "exp": now - timedelta(hours=1)}, settings.jwt_secret, algorithm="HS256"),
        "token signed with another secret": pyjwt.encode({"sub": sub, "exp": now + timedelta(hours=1)}, "x" * 40, algorithm="HS256"),
        "token without exp": pyjwt.encode({"sub": sub}, settings.jwt_secret, algorithm="HS256"),
        "token with other algorithm (HS512)": pyjwt.encode({"sub": sub, "exp": now + timedelta(hours=1)}, settings.jwt_secret, algorithm="HS512"),
    }.items():
        check(f"{label} rejected", c.get("/v1/users/me", headers={"Authorization": f"Bearer {t}"}).status_code == 401)
    try:
        Settings(database_url="postgresql://x", jwt_secret="short")
        weakness("app starts with a short/example JWT_SECRET", True, "Settings(jwt_secret='short') was accepted")
    except Exception:
        weakness("app starts with a short/example JWT_SECRET", False, "Settings refuses it")

    probe = c.post("/v1/auth/refresh", json={"refresh_token": "x" * 30})
    has_refresh = probe.status_code != 404
    weakness("no refresh token / logout: a stolen access token cannot be cut off early", not has_refresh)
    if has_refresh:
        print("\n== 3b. Refresh tokens ==")
        pw = {"email": seller["user"]["email"], "password": "Str0ng-pass-123"}
        t1 = c.post("/v1/auth/login", json=pw).json()
        check("login returns access + refresh token, short expires_in", "refresh_token" in t1 and t1["expires_in"] <= 3600, f"expires_in={t1.get('expires_in')}s")
        check("register also returns a refresh token", "refresh_token" in seller)
        with psycopg.connect(settings.database_url) as db:
            raw_in_db = db.execute("SELECT count(*) FROM refresh_tokens WHERE token_hash = %s", (t1["refresh_token"],)).fetchone()[0]
            hash_in_db = db.execute("SELECT count(*) FROM refresh_tokens WHERE token_hash = encode(sha256(%s::bytea), 'hex')", (t1["refresh_token"].encode(),)).fetchone()[0]
        check("DB stores only the SHA-256 hash of the refresh token, never the token", raw_in_db == 0 and hash_in_db == 1)
        r = c.post("/v1/auth/refresh", json={"refresh_token": t1["refresh_token"]})
        t2 = r.json()
        check("refresh rotates: returns a new, different refresh token", r.status_code == 200 and t2["refresh_token"] != t1["refresh_token"])
        me = c.get("/v1/users/me", headers={"Authorization": f"Bearer {t2['token']}"})
        check("the new access token works and belongs to the same user", me.status_code == 200 and me.json()["id"] == seller["user"]["id"])
        r = c.post("/v1/auth/refresh", json={"refresh_token": t1["refresh_token"]})
        check("re-using an already used refresh token is rejected (REUSED)", r.status_code == 401 and r.json()["error"]["code"] == "REFRESH_TOKEN_REUSED", r.json()["error"]["code"])
        r = c.post("/v1/auth/refresh", json={"refresh_token": t2["refresh_token"]})
        check("...and the whole token family is revoked (the newer token dies too)", r.status_code == 401, r.status_code)
        r = c.post("/v1/auth/refresh", json={"refresh_token": "A" * 43})
        check("unknown refresh token rejected", r.status_code == 401 and r.json()["error"]["code"] == "INVALID_REFRESH_TOKEN")
        t3 = c.post("/v1/auth/login", json=pw).json()
        with psycopg.connect(settings.database_url) as db:
            db.execute("UPDATE refresh_tokens SET expires_at = now() - interval '1 minute' WHERE token_hash = encode(sha256(%s::bytea), 'hex')", (t3["refresh_token"].encode(),))
            db.commit()
        check("expired refresh token rejected", c.post("/v1/auth/refresh", json={"refresh_token": t3["refresh_token"]}).status_code == 401)
        t4 = c.post("/v1/auth/login", json=pw).json()
        check("logout returns 204", c.post("/v1/auth/logout", json={"refresh_token": t4["refresh_token"]}).status_code == 204)
        check("refresh after logout rejected", c.post("/v1/auth/refresh", json={"refresh_token": t4["refresh_token"]}).status_code == 401)
        check("logout with an unknown token is a silent 204 (leaks nothing)", c.post("/v1/auth/logout", json={"refresh_token": "B" * 43}).status_code == 204)
        say("INFO", "access token still works after logout until it expires (that is the price of stateless JWT)", c.get("/v1/users/me", headers={"Authorization": f"Bearer {t4['token']}"}).status_code)
        ta, tb = c.post("/v1/auth/login", json=pw).json(), c.post("/v1/auth/login", json=pw).json()
        c.post("/v1/auth/logout-all", headers={"Authorization": f"Bearer {ta['token']}"})
        check("logout-all kills every device's refresh token", all(c.post("/v1/auth/refresh", json={"refresh_token": x["refresh_token"]}).status_code == 401 for x in (ta, tb)))
        check("logout-all needs a valid access token", c.post("/v1/auth/logout-all").status_code == 401)
        t5 = c.post("/v1/auth/login", json=pw).json()
        with ThreadPoolExecutor(2) as ex:
            codes2 = sorted(ex.map(lambda _: c.post("/v1/auth/refresh", json={"refresh_token": t5["refresh_token"]}).status_code, range(2)))
        check("two simultaneous refreshes with the same token: exactly one wins", codes2 == [200, 401], codes2)
        say("INFO", "a legitimate client that refreshes twice at once gets logged out, so the client must send refresh calls one at a time")

    print("\n== 4. Passwords ==")
    with psycopg.connect(settings.database_url) as db:
        hs = [x[0] for x in db.execute("SELECT password_hash FROM users WHERE id IN (%s,%s)", (seller["user"]["id"], buyer["user"]["id"]))]
    check("DB holds Argon2id hashes, never the plaintext", all(x.startswith("$argon2id$") and "Str0ng-pass-123" not in x for x in hs), hs[0].split("$")[3])
    check("same password -> different hashes (random salt)", hs[0] != hs[1])
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash("Old-pass-12345")
    uu = uuid.uuid4().hex[:8]
    with psycopg.connect(settings.database_url) as db:
        db.execute("INSERT INTO users (username, email, phone_number, password_hash) VALUES (%s,%s,%s,%s)",
                   (f"old_{uu}", f"old_{uu}@ex.com", f"09{random.randint(10**8, 10**9 - 1)}", weak))
        db.commit()
    c.post("/v1/auth/login", json={"email": f"old_{uu}@ex.com", "password": "Old-pass-12345"})
    with psycopg.connect(settings.database_url) as db:
        after = db.execute("SELECT password_hash FROM users WHERE email=%s", (f"old_{uu}@ex.com",)).fetchone()[0]
    weakness("old/weak hash is NOT upgraded after a successful login (no rehash)", after == weak, after.split("$")[3])

    print("\n== 5. Login / register abuse ==")
    victim = new_user(c, "victim")
    vpw = {"email": victim["user"]["email"], "password": "Str0ng-pass-123"}
    reset_all()
    codes = [c.post("/v1/auth/login", json={"email": victim["user"]["email"], "password": f"wrong-{i}"}) for i in range(30)]
    statuses = [x.status_code for x in codes]
    weakness("30 wrong passwords in a row are never blocked (no rate limit)", set(statuses) == {401}, f"status codes seen: {sorted(set(statuses))}")
    if 429 in statuses:
        check("the first 5 wrong attempts get 401, every later one gets 429", statuses[:5] == [401] * 5 and set(statuses[5:]) == {429}, statuses[:8])
        blocked = codes[-1]
        check("429 carries Retry-After and a clear error code", int(blocked.headers.get("retry-after", 0)) > 0 and blocked.json()["error"]["code"] == "TOO_MANY_LOGIN_ATTEMPTS", blocked.headers.get("retry-after"))
        check("during the block even the CORRECT password is refused", c.post("/v1/auth/login", json=vpw).status_code == 429)
        check("another account from the same IP is not blocked", c.post("/v1/auth/login", json={"email": seller["user"]["email"], "password": "Str0ng-pass-123"}).status_code == 200)
        reset_all()
        for i in range(3):
            c.post("/v1/auth/login", json={"email": victim["user"]["email"], "password": f"typo-{i}"})
        ok1 = c.post("/v1/auth/login", json=vpw).status_code
        again = [c.post("/v1/auth/login", json={"email": victim["user"]["email"], "password": f"typo2-{i}"}).status_code for i in range(3)]
        check("a successful login clears the counter (3 typos + success + 3 typos is fine)", ok1 == 200 and again == [401, 401, 401], again)
        reset_all()
        for i in range(30):
            c.post("/v1/auth/login", json={"email": f"nobody{i}_{uuid.uuid4().hex[:6]}@ex.com", "password": "x" * 10})
        check("30 failures from one IP on different accounts block that IP (per-IP limit)", c.post("/v1/auth/login", json=vpw).status_code == 429)
        t_blocked = [r.elapsed.total_seconds() * 1000 for r in [c.post("/v1/auth/login", json=vpw) for _ in range(5)]]
        say("INFO", "a blocked attempt costs almost nothing (no Argon2)", f"{statistics.median(t_blocked):.0f} ms")
        clock = [0.0]
        lim = FailureLimiter(3, 60, clock=lambda: clock[0])
        for _ in range(3):
            lim.record_failure("k")
        blocked_now = lim.retry_after("k")
        clock[0] = 61
        check("unit: limiter blocks at the limit and releases after the window", blocked_now > 0 and lim.retry_after("k") == 0, f"wait={blocked_now}s")
    reset_all()
    r = c.post("/v1/auth/register", json={"username": "zz_new", "email": seller["user"]["email"], "phone_number": "09120000001", "password": "Str0ng-pass-123"})
    weakness("register tells an attacker which email is already registered (409)", r.status_code == 409, r.json()["error"]["code"])
    r1 = c.post("/v1/auth/login", json={"email": "nobody@ex.com", "password": "x" * 10})
    r2 = c.post("/v1/auth/login", json={"email": seller["user"]["email"], "password": "x" * 10})
    check("login error is identical for unknown user and wrong password", r1.status_code == r2.status_code and r1.json() == r2.json())
    reset_all()

    def med(f, n=4):
        xs = []
        for _ in range(n):
            t = time.perf_counter(); f(); xs.append(time.perf_counter() - t)
        return statistics.median(xs) * 1000
    t1 = med(lambda: c.post("/v1/auth/login", json={"email": f"nobody{uuid.uuid4().hex[:8]}@ex.com", "password": "x" * 10}))
    t2 = med(lambda: c.post("/v1/auth/login", json={"email": seller["user"]["email"], "password": "x" * 10}))
    say("INFO", "login time (ms): unknown user vs wrong password", f"{t1:.0f} vs {t2:.0f}  (should be close)")
    reset_all()

    print("\n== 6. Business-logic facts ==")
    d = c.post("/v1/wallet/transactions", json={"type": "deposit", "amount": 10_000_000_000}, headers={**H(eve), **idem()})
    say("INFO", "any logged-in user can 'deposit' money with no payment (mock deposit, replace with a gateway callback)", d.status_code)
    say("INFO", "/docs is publicly reachable", c.get("/docs").status_code)

print(f"\nSummary: {COUNT}")
sys.exit(1 if COUNT["FAIL"] else 0)
