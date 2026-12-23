from typing import Annotated

from fastapi import APIRouter, Query, Response

from src.api.dependencies import AdminUser, DbConn
from src.schemas.stats import CategorySalesList, PlatformOverview, TopProductList
from src.services import stats as stats_service

router = APIRouter(prefix="/stats", tags=["stats"])

Days = Annotated[int | None, Query(ge=1, le=3650)]


# هدر X-Cache نشان می‌دهد پاسخ از کجا آمده: HIT، MISS، OFF یا BYPASS (Redis در دسترس نیست)


# مبلغ‌های کل پلتفرم اطلاعات تجاری است: فقط ادمین
@router.get("/overview", response_model=PlatformOverview)
def read_overview(_admin: AdminUser, conn: DbConn, response: Response, days: Days = None):
    value, response.headers["X-Cache"] = stats_service.platform_overview(conn, days)
    return value


# پرفروش‌ها و تعداد فروش دسته‌ها عمومی‌اند و مبلغی نشان نمی‌دهند
@router.get("/top-products", response_model=TopProductList)
async def read_top_products(
    response: Response,
    days: Days = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    value, response.headers["X-Cache"] = await stats_service.top_products(days, limit)
    return value


@router.get("/category-sales", response_model=CategorySalesList)
async def read_category_sales(response: Response, days: Days = None):
    value, response.headers["X-Cache"] = await stats_service.category_sales(days)
    return value
