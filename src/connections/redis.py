"""کلاینت Redis: یک نمونه برای کل پروسه؛ خودش connection pool داخلی دارد."""
import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from src.config import settings

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        # timeout کوتاه و بدون تلاش دوباره: اگر Redis خاموش باشد، کش نباید سرویس را کند کند
        _client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=0.3,
            socket_connect_timeout=0.3,
            retry=Retry(NoBackoff(), 0),
        )
    return _client


def reset_redis() -> None:
    """برای تست‌ها: بعد از عوض‌کردن redis_url کلاینت دوباره ساخته شود."""
    global _client
    if _client is not None:
        _client.close()
    _client = None
