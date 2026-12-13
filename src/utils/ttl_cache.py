"""کش ساده‌ی در-حافظه با زمان انقضا (TTL).

ایمن برای چند thread (endpointها sync‌اند و در threadpool اجرا می‌شوند). فقط داخل همین پروسه
کار می‌کند؛ با چند worker هر کدام کش خودش را دارد (برای کش مشترک باید Redis گذاشت).
ttl_seconds <= 0 یعنی کش خاموش است.
"""

import threading
import time
from collections.abc import Callable
from typing import Any, Hashable


class TTLCache:
    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int = 1000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._data: dict[Hashable, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> Any | None:
        if self.ttl <= 0:
            return None
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires_at, value = item
            if self._clock() >= expires_at:
                del self._data[key]
                return None
            return value

    def set(self, key: Hashable, value: Any) -> None:
        if self.ttl <= 0:
            return
        with self._lock:
            now = self._clock()
            if len(self._data) >= self.max_entries:
                for k in [k for k, (exp, _) in self._data.items() if now >= exp]:
                    del self._data[k]
                while len(self._data) >= self.max_entries:  # هنوز پر است: قدیمی‌ترین را بینداز
                    del self._data[next(iter(self._data))]
            self._data[key] = (now + self.ttl, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
