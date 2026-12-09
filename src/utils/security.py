import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from src.config import settings
from src.errors import AppError

_hasher = PasswordHasher()
# برای یکسان نگه‌داشتن زمان پاسخ وقتی کاربر وجود ندارد
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True اگر هش با پارامترهای فعلی ساخته نشده باشد (باید بعد از ورود موفق دوباره هش شود)."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def burn_password_check(password: str) -> None:
    verify_password(_DUMMY_HASH, password)


def create_access_token(user_id: int, expires_minutes: int | None = None) -> str:
    """expires_minutes فقط برای ابزارهایی مثل seed تست بار است؛ API همیشه مقدار پیش‌فرض را می‌گیرد."""
    now = datetime.now(timezone.utc)
    minutes = settings.jwt_expire_minutes if expires_minutes is None else expires_minutes
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> int:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise AppError(401, "UNAUTHORIZED", "توکن نامعتبر یا منقضی است.") from None


def new_refresh_token() -> str:
    """رشته‌ی تصادفی ۲۵۶ بیتی؛ خود این مقدار فقط یک بار به کلاینت داده می‌شود."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """فقط این هش در دیتابیس ذخیره می‌شود. SHA-256 کافی است چون توکن تصادفی و بلند است
    (برخلاف رمز عبور که کوتاه و قابل‌حدس است و به هش کند مثل Argon2 نیاز دارد)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
