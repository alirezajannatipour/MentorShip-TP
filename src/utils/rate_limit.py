"""محدودیت تلاش ناموفق ورود (در حافظه).

ایده: فقط تلاش‌های ناموفق شمرده می‌شوند. اگر تعداد خطاهای یک کلید در بازه‌ی زمانی به سقف برسد،
درخواست بعدی همان کلید قبل از هر کار سنگینی (حتی قبل از Argon2) رد می‌شود. پس هم brute force
سخت می‌شود و هم مهاجم نمی‌تواند با ورودهای ساختگی CPU و رم سرور را بسوزاند.

محدودیت‌ها: شمارنده‌ها مخصوص هر پروسه‌اند (چند worker = چند شمارنده) و با ری‌استارت پاک می‌شوند.
برای production باید در Redis یا در لایه‌ی gateway باشند.
"""

import math
import threading
import time
from collections import defaultdict
from collections.abc import Callable

from src.config import settings


class FailureLimiter:
    def __init__(
        self,
        max_failures: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self._clock = clock
        self._events: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()  # endpointها sync‌اند و در threadpool اجرا می‌شوند

    def _prune(self, key: str, now: float) -> list[float]:
        events = [t for t in self._events.get(key, []) if now - t < self.window]
        if events:
            self._events[key] = events
        else:
            self._events.pop(key, None)
        return events

    def retry_after(self, key: str) -> int:
        """۰ یعنی مجاز است؛ وگرنه تعداد ثانیه‌هایی که باید صبر کرد."""
        with self._lock:
            now = self._clock()
            events = self._prune(key, now)
            if len(events) < self.max_failures:
                return 0
            return max(1, math.ceil(events[-self.max_failures] + self.window - now))

    def record_failure(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            if len(self._events) > 10_000:  # جلوگیری از رشد بی‌پایان حافظه
                for stale in list(self._events):
                    self._prune(stale, now)
            self._events[key].append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


# کلید اول: «IP|ایمیل یا username»؛ کلید دوم: فقط IP (مثلاً حدس‌زدن روی چند حساب)
login_pair_limiter = FailureLimiter(
    settings.login_fail_limit, settings.login_fail_window_seconds
)
login_ip_limiter = FailureLimiter(
    settings.login_ip_fail_limit, settings.login_fail_window_seconds
)


def reset_all() -> None:
    login_pair_limiter.clear()
    login_ip_limiter.clear()
