from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class ConnectCatalog(BaseModel):
    catalog_id: str = Field(pattern=r"^\d{5,30}$")


class ProductBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: str | None = Field(default=None, min_length=1, max_length=100)  # None: a new product
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=5000)
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    image_link: HttpUrl
    link: HttpUrl
    availability: Literal["in stock", "out of stock", "available for order", "discontinued"] = "in stock"
    condition: Literal["new", "refurbished", "used"] = "new"
    brand: str = Field(default="", max_length=100)
