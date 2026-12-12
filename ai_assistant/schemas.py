
from typing import Literal

from pydantic import BaseModel, Field


class SearchIntent(BaseModel):
    """
    Structured search information extracted from an English or Hausa request.
    All fields are required; nullable fields may contain None.
    """

    query: str = Field(
        max_length=120,
        description="Important product or service keywords. Empty if unnecessary.",
    )

    listing_type: Literal["product", "service"] | None = Field(
        description="Whether the user is searching for a product or service.",
    )

    category: str | None = Field(
        max_length=100,
        description="An exact category name from the supplied category list, or null.",
    )

    state: str | None = Field(
        max_length=100,
        description="A valid Nigerian state value from the supplied list, or null.",
    )

    location: str | None = Field(
        max_length=100,
        description="Town, city, or local area, or null.",
    )

    min_price: float | None = Field(
        ge=0,
        description="Minimum price in Nigerian Naira, or null.",
    )

    max_price: float | None = Field(
        ge=0,
        description="Maximum price in Nigerian Naira, or null.",
    )

    condition: Literal["new", "used"] | None = Field(
        description="Product condition, or null if not specified.",
    )

    sort: Literal["newest", "oldest", "price_low", "price_high"] = Field(
        description="How matching listings should be sorted.",
    )

    language: Literal["en", "ha"] = Field(
        description="en for English or ha for Hausa.",
    )
