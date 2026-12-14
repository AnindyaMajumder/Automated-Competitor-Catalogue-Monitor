import re
from decimal import Decimal, InvalidOperation

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

RATING_WORDS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
IN_STOCK = re.compile(r"In stock \((\d+) available\)")
BOOK_URL = re.compile(r"https://books\.toscrape\.com/catalogue/[^/]+/index\.html")


class Book(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    upc: str = Field(min_length=1)
    title: str = Field(min_length=1)
    price: Decimal = Field(gt=0, decimal_places=2)
    rating: int = Field(ge=1, le=5)
    category: str = Field(min_length=1)
    stock: int = Field(ge=0)
    description: str | None = None
    url: str
    scraped_at: AwareDatetime

    # Turn a scraped price like "£51.77" (or mis-encoded "Â£51.77") into an exact Decimal.
    @field_validator("price", mode="before")
    @classmethod
    def parse_price(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        digits = re.sub(r"[^0-9.]", "", value)
        try:
            return Decimal(digits)
        except InvalidOperation:
            raise ValueError(f"unparseable price: {value!r}") from None

    # Map the site's star-rating word ("Three") to an integer, rejecting unknown words.
    @field_validator("rating", mode="before")
    @classmethod
    def parse_rating(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if value not in RATING_WORDS:
            raise ValueError(f"unknown rating word: {value!r}")
        return RATING_WORDS[value]

    # Extract the stock count from availability text; "Out of stock" means zero.
    @field_validator("stock", mode="before")
    @classmethod
    def parse_stock(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if text == "Out of stock":
            return 0
        match = IN_STOCK.fullmatch(text)
        if not match:
            raise ValueError(f"unrecognised availability text: {value!r}")
        return int(match.group(1))

    # Drop the site's "...more" truncation marker and store blank descriptions as None.
    @field_validator("description", mode="before")
    @classmethod
    def clean_description(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip().removesuffix("...more").strip()
        return text or None

    # Ensure the URL is an absolute books.toscrape.com product page.
    @field_validator("url")
    @classmethod
    def check_product_url(cls, value: str) -> str:
        if not BOOK_URL.fullmatch(value):
            raise ValueError(f"not a product URL: {value!r}")
        return value
