from fastapi import APIRouter, Request, Response

from src.api.dependencies import CurrentUser, DbConn
from src.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TokenResponse
from src.schemas.users import RegisterResponse
from src.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    # فقط آدرس اتصال مستقیم؛ هدر X-Forwarded-For قابل جعل است و اعتماد نمی‌شود.
    # پشت nginx یا proxy باید uvicorn با --proxy-headers و --forwarded-allow-ips تنظیم شود.
    return request.client.host if request.client else "unknown"


@router.post("/register", status_code=201, response_model=RegisterResponse)
def register(payload: RegisterRequest, conn: DbConn):
    return auth_service.register_user(conn, payload)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, conn: DbConn):
    return auth_service.login(conn, payload, _client_ip(request))


@router.post("/refresh", response_model=TokenResponse)
def refresh(payload: RefreshRequest, conn: DbConn):
    return auth_service.refresh_session(conn, payload.refresh_token)


@router.post("/logout", status_code=204)
def logout(payload: RefreshRequest, conn: DbConn):
    auth_service.logout(conn, payload.refresh_token)
    return Response(status_code=204)


@router.post("/logout-all", status_code=204)
def logout_all(user: CurrentUser, conn: DbConn):
    auth_service.logout_all(conn, user["id"])
    return Response(status_code=204)
