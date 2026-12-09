from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pg_errors

from src.config import settings
from src.errors import AppError
from src.repositories import refresh_tokens as refresh_repo
from src.repositories import users as users_repo
from src.schemas.auth import LoginRequest, RegisterRequest
from src.utils.rate_limit import login_ip_limiter, login_pair_limiter
from src.utils.security import (
    burn_password_check,
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    password_needs_rehash,
    verify_password,
)

# نام constraint یا ایندکس یکتا ← عنوان فیلد
_UNIQUE_FIELD_LABELS = {
    "users_email_key": "ایمیل",
    "users_username_lower_key": "نام کاربری",
    "users_phone_number_key": "شماره تلفن",
}


def _issue_tokens(
    conn: psycopg.Connection, user_id: int, family_id: UUID | None = None
) -> dict[str, Any]:
    """access token تازه + refresh token تازه. commit با فراخواننده است (همه‌چیز یک ترنزکشن)."""
    raw_refresh = new_refresh_token()
    refresh_repo.create(
        conn,
        user_id=user_id,
        family_id=family_id or uuid4(),
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.refresh_token_expire_days),
    )
    return {
        "token": create_access_token(user_id),
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": settings.jwt_expire_minutes * 60,
    }


def register_user(conn: psycopg.Connection, data: RegisterRequest) -> dict[str, Any]:
    password_hash = hash_password(data.password)
    try:
        user = users_repo.create_user(
            conn,
            username=data.username,
            email=data.email.lower(),
            phone_number=data.phone_number,
            password_hash=password_hash,
        )
    except pg_errors.UniqueViolation as exc:
        conn.rollback()
        label = _UNIQUE_FIELD_LABELS.get(exc.diag.constraint_name, "اطلاعات")
        raise AppError(
            409, "USER_ALREADY_EXISTS", f"کاربری با این {label} قبلاً ثبت شده است."
        ) from exc
    tokens = _issue_tokens(conn, user["id"])
    conn.commit()
    return {"user": user, **tokens}


def login(
    conn: psycopg.Connection, data: LoginRequest, client_ip: str
) -> dict[str, Any]:
    identifier = (data.email or data.username or "").lower()
    pair_key = f"{client_ip}|{identifier}"

    # قبل از هر کار سنگینی (جستجوی کاربر و Argon2) بررسی می‌کنیم
    wait = max(
        login_pair_limiter.retry_after(pair_key),
        login_ip_limiter.retry_after(client_ip),
    )
    if wait:
        raise AppError(
            429,
            "TOO_MANY_LOGIN_ATTEMPTS",
            "تلاش‌های ناموفق زیاد بود؛ کمی بعد دوباره تلاش کنید.",
            {"retry_after_seconds": wait},
            headers={"Retry-After": str(wait)},
        )

    if data.email is not None:
        user = users_repo.get_user_with_hash_by_email(conn, data.email.lower())
    else:
        user = users_repo.get_user_with_hash_by_username(conn, data.username)

    invalid = AppError(401, "INVALID_CREDENTIALS", "اطلاعات ورود نادرست است.")
    if user is None:
        burn_password_check(data.password)
    elif not verify_password(user["password_hash"], data.password):
        user = None
    if user is None:
        # کاربر ناموجود و رمز غلط یکسان شمرده می‌شوند تا چیزی لو نرود
        login_pair_limiter.record_failure(pair_key)
        login_ip_limiter.record_failure(client_ip)
        raise invalid
    login_pair_limiter.reset(pair_key)

    # فقط اینجا رمز خام را داریم؛ اگر پارامترهای هش قدیمی است، همین‌جا به‌روزش می‌کنیم.
    if password_needs_rehash(user["password_hash"]):
        users_repo.update_password_hash(conn, user["id"], hash_password(data.password))
    tokens = _issue_tokens(conn, user["id"])
    conn.commit()
    return tokens


def refresh_session(conn: psycopg.Connection, raw_token: str) -> dict[str, Any]:
    """چرخش (rotation): توکن قدیمی مصرف می‌شود و یک توکن جدید در همان خانواده ساخته می‌شود.
    اگر توکن مصرف‌شده دوباره بیاید یعنی کپی شده؛ کل خانواده باطل می‌شود."""
    row = refresh_repo.get_for_update(conn, hash_refresh_token(raw_token))
    invalid = AppError(401, "INVALID_REFRESH_TOKEN", "refresh token نامعتبر یا منقضی است.")
    if row is None or row["expired"] or row["revoked_at"] is not None:
        raise invalid
    if row["used_at"] is not None:
        refresh_repo.revoke_family(conn, row["family_id"])
        conn.commit()  # قبل از raise، چون بعدش rollback می‌شود
        raise AppError(
            401,
            "REFRESH_TOKEN_REUSED",
            "این refresh token قبلاً استفاده شده بود؛ برای امنیت همه‌ی نشست‌های این ورود بسته شد. دوباره وارد شوید.",
        )
    refresh_repo.mark_used(conn, row["id"])
    tokens = _issue_tokens(conn, row["user_id"], row["family_id"])
    conn.commit()
    return tokens


def logout(conn: psycopg.Connection, raw_token: str) -> None:
    """نشست همین دستگاه را می‌بندد. توکن ناشناس هم بی‌صدا قبول می‌شود (چیزی لو نمی‌رود)."""
    family_id = refresh_repo.get_family_id(conn, hash_refresh_token(raw_token))
    if family_id is not None:
        refresh_repo.revoke_family(conn, family_id)
        conn.commit()


def logout_all(conn: psycopg.Connection, user_id: int) -> None:
    refresh_repo.revoke_all_for_user(conn, user_id)
    conn.commit()
