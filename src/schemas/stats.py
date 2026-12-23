from pydantic import BaseModel


class ShopTopProduct(BaseModel):
    product_id: int
    title: str
    units_sold: int
    revenue: int


class ShopStats(BaseModel):
    shop_id: int
    days: int | None
    orders_count: int
    total_sales: int
    average_order_value: int
    orders_by_status: dict[str, int]
    top_products: list[ShopTopProduct]


class PlatformOverview(BaseModel):
    days: int | None
    orders_count: int
    checkouts_count: int
    total_sales: int
    average_cart_value: int


class TopProduct(BaseModel):
    product_id: int
    title: str
    units_sold: int


class TopProductList(BaseModel):
    days: int | None
    items: list[TopProduct]


class CategorySales(BaseModel):
    category_id: int
    name: str
    units_sold: int
    orders_count: int


class CategorySalesList(BaseModel):
    days: int | None
    items: list[CategorySales]
