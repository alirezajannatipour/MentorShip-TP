from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.common import Pagination


class ReviewCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class ReviewOut(BaseModel):
    id: int
    username: str
    rating: int
    comment: str | None
    is_verified_purchase: bool
    created_at: datetime


class ReviewList(BaseModel):
    items: list[ReviewOut]
    pagination: Pagination
