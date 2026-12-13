from typing import Annotated, Literal

from fastapi import APIRouter, Query

from src.api.dependencies import CurrentUser, DbConn
from src.schemas.products import ProductCreate, ProductDetail, ProductList
from src.schemas.reviews import ReviewCreate, ReviewList, ReviewOut
from src.services import products as products_service
from src.services import reviews as reviews_service

router = APIRouter(prefix="/products", tags=["products"])


@router.get("", response_model=ProductList)
def list_products(
    conn: DbConn,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category_id: int | None = None,
    shop_id: int | None = None,
    min_price: Annotated[int | None, Query(ge=0, le=1_000_000_000_000)] = None,
    max_price: Annotated[int | None, Query(ge=0, le=1_000_000_000_000)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    city: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    sort: Literal["price", "-price", "-sold_count", "-created_at"] = "-created_at",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return products_service.list_products(
        conn,
        q=q,
        category_id=category_id,
        shop_id=shop_id,
        min_price=min_price,
        max_price=max_price,
        min_rating=min_rating,
        city=city,
        sort=sort,
        page=page,
        limit=limit,
    )


@router.post("", status_code=201, response_model=ProductDetail)
def create_product(payload: ProductCreate, user: CurrentUser, conn: DbConn):
    return products_service.create_product(conn, user, payload)


@router.get("/{product_id}", response_model=ProductDetail)
def read_product(product_id: int, conn: DbConn):
    return products_service.get_product(conn, product_id)


@router.get("/{product_id}/reviews", response_model=ReviewList)
def list_product_reviews(
    product_id: int,
    conn: DbConn,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return reviews_service.list_reviews(conn, product_id, page, limit)


@router.post("/{product_id}/reviews", status_code=201, response_model=ReviewOut)
def create_product_review(
    product_id: int, payload: ReviewCreate, user: CurrentUser, conn: DbConn
):
    return reviews_service.create_review(conn, user, product_id, payload)
