from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    # access token کوتاه‌عمر است؛ کاربر با refresh token (روزها اعتبار دارد) آن را تازه می‌کند
    jwt_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    # محدودیت تلاش ناموفق ورود (در حافظه‌ی هر پروسه؛ برای چند worker بعداً Redis):
    #   login_fail_limit: حداکثر تلاش ناموفق برای هر (IP، ایمیل یا username) در بازه
    #   login_ip_fail_limit: حداکثر تلاش ناموفق از یک IP روی همه‌ی حساب‌ها در بازه
    login_fail_limit: int = 5
    login_ip_fail_limit: int = 30
    login_fail_window_seconds: int = 15 * 60

    # کش کوتاه‌مدت شمارش (count) لیست محصولات؛ ۰ یعنی خاموش. فقط داخل همین پروسه است.
    count_cache_seconds: int = 30
    count_cache_max_entries: int = 2000

    # کش آمار در Redis: off (خاموش) | ttl | ttl_invalidate
    cache_mode: Literal["off", "ttl", "ttl_invalidate"] = "off"
    redis_url: str = "redis://127.0.0.1:6379/0"
    stats_cache_ttl_seconds: int = Field(default=60, ge=1)

    # شناسه‌ی کاربران ادمین، جدا با کاما (مثلاً "1,7")؛ خالی یعنی هیچ‌کس
    admin_user_ids: str = ""

    @property
    def admin_ids(self) -> set[int]:
        return {int(x) for x in self.admin_user_ids.split(",") if x.strip()}

    @field_validator("admin_user_ids")
    @classmethod
    def admin_user_ids_must_be_numbers(cls, value: str) -> str:
        if not all(x.strip().isdigit() for x in value.split(",") if x.strip()):
            raise ValueError("ADMIN_USER_IDS باید شماره‌ی کاربرها باشد، جدا با کاما")
        return value

    @field_validator("jwt_secret")
    @classmethod
    def jwt_secret_must_be_strong(cls, value: str) -> str:
        # اگر کلید امضا ضعیف یا همان مقدار نمونه‌ی .env.example باشد، هر کسی می‌تواند توکن جعلی بسازد.
        if len(value) < 32 or value.lower().startswith("change-me"):
            raise ValueError(
                "JWT_SECRET باید یک رشته‌ی تصادفی حداقل ۳۲ کاراکتری باشد (نه مقدار نمونه)"
            )
        return value

    # اندازه‌ی pool کانکشن (برای هر پروسه‌ی uvicorn):
    #  - min: کانکشن‌هایی که همیشه باز می‌مانند؛ ۱ یعنی در ترافیک کم کانکشن بیکار نگه نمی‌داریم
    #    و pool در صورت نیاز تا max بزرگ می‌شود.
    #  - max: سقف کار همزمان با دیتابیس در این پروسه (همین عدد اندازه‌ی semaphore کنترل ورود هم هست).
    #    باید workerها × max کمتر از max_connections دیتابیس (پیش‌فرض ۱۰۰) بماند.
    #  مقدارها محافظه‌کارانه‌اند و در تست بار تأیید شدند: PostgreSQL کمتر از ۱۲٪ CPU
    #  می‌گرفت و گلوگاه خود API بود، نه pool.
    # اندازه‌ی pool کانکشن‌ها. این‌ها مقدار شروع هستند و با تست بار باید تنظیم شوند:
    #   max: حدود (۲ × تعداد هسته‌ی CPU دیتابیس) + ۱ تا ۲؛ مجموع (تعداد worker × max)
    #        باید خیلی کمتر از max_connections پستگرس (پیش‌فرض ۱۰۰) بماند.
    #   min: کانکشن‌هایی که همیشه باز می‌مانند؛ کمتر یعنی منابع کمتر، ولی در لحظه‌ی افزایش
    #        ناگهانی بار، باز کردن کانکشن تازه چند ده میلی‌ثانیه به تأخیر اضافه می‌کند.
    # با DB_POOL_MIN_SIZE و DB_POOL_MAX_SIZE در .env قابل تغییرند.
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    # حداکثر انتظار یک درخواست برای گرفتن کانکشن (ثانیه)؛ بعدش 503
    db_acquire_timeout: float = 10.0


settings = Settings()
