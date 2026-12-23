from typing import Annotated

from fastapi import APIRouter, Query

from src.api.dependencies import AdminUser, DbConn
from src.schemas.stats import CategorySalesList, PlatformOverview, TopProductList
from src.services import stats as stats_service

router = APIRouter(prefix="/stats", tags=["stats"])

Days = Annotated[int | None, Query(ge=1, le=3650)]


# مبلغ‌های کل پلتفرم اطلاعات تجاری است: فقط ادمین
@router.get("/overview", response_model=PlatformOverview)
def read_overview(_admin: AdminUser, conn: DbConn, days: Days = None):
    return stats_service.platform_overview(conn, days)


# پرفروش‌ها و تعداد فروش دسته‌ها عمومی‌اند و مبلغی نشان نمی‌دهند
@router.get("/top-products", response_model=TopProductList)
def read_top_products(
    conn: DbConn,
    days: Days = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    return stats_service.top_products(conn, days, limit)


@router.get("/category-sales", response_model=CategorySalesList)
def read_category_sales(conn: DbConn, days: Days = None):
    return stats_service.category_sales(conn, days)
