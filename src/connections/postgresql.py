from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

import anyio
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from src.config import settings
from src.errors import AppError

# هر ردیف به‌صورت dict برمی‌گردد. pool در lifespan برنامه باز و بسته می‌شود.
pool = ConnectionPool(
    conninfo=settings.database_url,
    min_size=settings.db_pool_min_size,
    max_size=settings.db_pool_max_size,
    kwargs={"row_factory": dict_row},
    open=False,
)


# سقف تعداد درخواست‌هایی که همزمان کانکشن می‌گیرند یا نگه می‌دارند؛ برابر اندازه‌ی pool.
# بدون این سقف، وقتی همه‌ی threadها منتظر کانکشن باشند و کانکشن‌ها دست درخواست‌هایی باشند که
# منتظر thread هستند، سرویس deadlock می‌شود (در تست بار دیده شد).
# درخواست‌های اضافه بدون گرفتن thread در صف async منتظر می‌مانند.
_slots: anyio.Semaphore | None = None


def open_pool() -> None:
    global _slots
    pool.open(wait=True, timeout=10)
    _slots = anyio.Semaphore(settings.db_pool_max_size)  # داخل event loop ساخته می‌شود


def close_pool() -> None:
    pool.close()


def get_slots() -> anyio.Semaphore:
    if _slots is None:
        raise RuntimeError("pool is not open; was the app lifespan started?")
    return _slots


@contextmanager
def transaction(conn: psycopg.Connection) -> Iterator[None]:
    """همه‌ی کارهای داخل بلوک یک ترنزکشن‌اند: موفق ← commit، خطا ← rollback."""
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _release(conn: psycopg.Connection, failed: bool) -> None:
    try:
        if failed:
            conn.rollback()
        else:
            conn.commit()
    finally:
        pool.putconn(conn)


@asynccontextmanager
async def db_connection() -> AsyncIterator[psycopg.Connection]:
    """یک کانکشن به‌ازای هر درخواست.

    ابتدا یک «جای خالی» می‌گیرد (حداکثر به اندازه‌ی pool)؛ اگر نبود، بدون اشغال thread در صف
    async منتظر می‌ماند و بعد از db_acquire_timeout ثانیه 503 می‌دهد. بعدش کانکشن
    گرفتن و برگرداندن در threadهای جدا انجام می‌شود تا event loop قفل نشود.
    """
    slots = get_slots()
    try:
        with anyio.fail_after(settings.db_acquire_timeout):
            await slots.acquire()
    except TimeoutError:
        raise AppError(
            503, "SERVICE_BUSY", "سرور شلوغ است؛ کمی بعد دوباره تلاش کنید."
        ) from None
    try:
        conn = await anyio.to_thread.run_sync(pool.getconn)
        failed = False
        try:
            yield conn
        except BaseException:
            failed = True
            raise
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(_release, conn, failed)
    finally:
        slots.release()
