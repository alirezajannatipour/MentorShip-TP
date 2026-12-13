import math
from collections.abc import Callable
from typing import Any, Hashable


def build_pagination(total: int, page: int, limit: int) -> dict[str, int]:
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": math.ceil(total / limit),
    }


def total_for_page(
    *,
    shown: int,
    offset: int,
    limit: int,
    count: Callable[[], int],
    cache: Any = None,
    key: Hashable = None,
) -> int:
    """تعداد کل را با کمترین هزینه‌ی ممکن می‌دهد.

    ۱) صفحه‌ی آخر یا لیست کوتاه: خود صفحه جواب دقیق را می‌دهد و count لازم نیست.
    ۲) اگر cache داده شده، شمارش چند ثانیه نگه داشته می‌شود (ممکن است همین‌قدر عقب باشد).
    ۳) وگرنه count() اجرا می‌شود.
    اگر صفحه ردیف نشان داده باشد، کل هیچ‌وقت کمتر از آخرین ردیفِ نمایش‌داده‌شده نیست.
    """
    if shown < limit and (shown > 0 or offset == 0):
        return offset + shown
    total = cache.get(key) if cache is not None else None
    if total is None:
        total = count()
        if cache is not None:
            cache.set(key, total)
    return max(total, offset + shown) if shown else total
