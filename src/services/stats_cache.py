"""کش آمار در Redis با الگوی cache-aside.

CACHE_MODE:
  off            : بدون کش
  ttl            : فقط انقضا با TTL (داده ممکن است تا STATS_CACHE_TTL_SECONDS ثانیه قدیمی باشد)
  ttl_invalidate : TTL به‌علاوه‌ی باطل‌کردن آمار غرفه بعد از ثبت سفارش یا تغییر وضعیت آن

باطل‌کردن با «شماره‌ی نسل» است: شماره‌ی نسل غرفه جزو نام کلید است و با هر سفارش یکی زیاد
می‌شود (INCR)، پس کلیدهای قبلی دیگر خوانده نمی‌شوند و خودشان با TTL پاک می‌شوند.

اگر Redis در دسترس نباشد، سرویس بدون کش جواب می‌دهد (BYPASS).
"""
import json
import logging
from typing import Any

from redis.exceptions import RedisError

from src.config import settings
from src.connections.redis import get_redis

logger = logging.getLogger("uvicorn.error")

PREFIX = "stats:v1"
METRICS_KEY = "stats:metrics"  # شمارنده‌ی hit و miss هر endpoint


def _generation_key(shop_id: int) -> str:
    return f"{PREFIX}:gen:shop:{shop_id}"


def lookup(
    name: str, params: str, shop_id: int | None = None
) -> tuple[str | None, Any | None, str]:
    """خروجی: (کلید، مقدار، وضعیت). کلید None یعنی نتیجه ذخیره نشود.

    شماره‌ی نسل باید قبل از کوئری دیتابیس خوانده شود: اگر وسط محاسبه سفارشی ثبت شود،
    نتیجه‌ی قدیمی زیر نسل قبلی ذخیره می‌شود و کسی آن را نمی‌خواند.
    """
    if settings.cache_mode == "off":
        return None, None, "OFF"
    try:
        client = get_redis()
        scope = name
        if shop_id is not None:
            scope = f"{name}:{shop_id}"
            if settings.cache_mode == "ttl_invalidate":
                scope += f":g{client.get(_generation_key(shop_id)) or 0}"
        key = f"{PREFIX}:{scope}:{params}"
        raw = client.get(key)
        client.hincrby(METRICS_KEY, f"{name}:{'miss' if raw is None else 'hit'}", 1)
    except RedisError as exc:
        logger.warning("cache unavailable: %s", exc)
        return None, None, "BYPASS"
    if raw is None:
        return key, None, "MISS"
    return key, json.loads(raw), "HIT"


def store(key: str | None, value: Any) -> None:
    if key is None:
        return
    try:
        get_redis().set(
            key,
            json.dumps(value, ensure_ascii=False),
            ex=settings.stats_cache_ttl_seconds,
        )
    except RedisError as exc:
        logger.warning("cache write failed: %s", exc)


def invalidate_shops(shop_ids: list[int]) -> None:
    """فقط بعد از commit صدا زده شود. آمار کل پلتفرم عمداً باطل نمی‌شود (فقط TTL)."""
    if settings.cache_mode != "ttl_invalidate":
        return
    try:
        pipe = get_redis().pipeline()
        for shop_id in set(shop_ids):
            pipe.incr(_generation_key(shop_id))
        pipe.execute()
    except RedisError as exc:
        # سفارش ثبت شده است؛ خطای کش نباید پاسخ را خراب کند. TTL تور ایمنی است.
        logger.warning("cache invalidation failed: %s", exc)
