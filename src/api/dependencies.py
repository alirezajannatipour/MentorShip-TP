from collections.abc import AsyncIterator
from typing import Annotated, Any

import psycopg
from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.config import settings
from src.connections.postgresql import db_connection
from src.errors import AppError
from src.repositories import users as users_repo
from src.utils.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


async def get_conn() -> AsyncIterator[psycopg.Connection]:
    async with db_connection() as conn:
        yield conn


DbConn = Annotated[psycopg.Connection, Depends(get_conn)]


def get_current_user(
    conn: DbConn,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
) -> dict[str, Any]:
    if credentials is None:
        raise AppError(401, "UNAUTHORIZED", "ابتدا وارد شوید.")
    user_id = decode_access_token(credentials.credentials)
    user = users_repo.get_user_by_id(conn, user_id)
    if user is None:
        raise AppError(401, "UNAUTHORIZED", "کاربر این توکن وجود ندارد.")
    return user


CurrentUser = Annotated[dict[str, Any], Depends(get_current_user)]


def get_admin_user(user: CurrentUser) -> dict[str, Any]:
    """ادمین = کاربری که شناسه‌اش در ADMIN_USER_IDS آمده (نقش ادمین در دیتابیس نداریم)."""
    if user["id"] not in settings.admin_ids:
        raise AppError(403, "ADMIN_ONLY", "فقط ادمین به این بخش دسترسی دارد.")
    return user


AdminUser = Annotated[dict[str, Any], Depends(get_admin_user)]


def get_idempotency_key(
    idempotency_key: Annotated[str | None, Header()] = None,
) -> str:
    key = (idempotency_key or "").strip()
    if not key:
        raise AppError(
            422, "IDEMPOTENCY_KEY_REQUIRED", "هدر Idempotency-Key الزامی است."
        )
    if len(key) > 100:
        raise AppError(
            422, "IDEMPOTENCY_KEY_INVALID", "Idempotency-Key حداکثر ۱۰۰ کاراکتر است."
        )
    return key


IdempotencyKey = Annotated[str, Depends(get_idempotency_key)]
