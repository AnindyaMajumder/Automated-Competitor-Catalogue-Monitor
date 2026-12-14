from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from catalogue.clean import Book


# Build a valid raw book dict as the spider would yield it, with optional overrides.
def raw_book(**overrides: object) -> dict:
    book = {
        "upc": "a897fe39b1053632",
        "title": "A Light in the Attic",
        "price": "£51.77",
        "rating": "Three",
        "category": "Poetry",
        "stock": "In stock (22 available)",
        "description": "It's hard to imagine a world without A Light in the Attic.",
        "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
        "scraped_at": datetime(2026, 12, 14, tzinfo=UTC),
    }
    return {**book, **overrides}


# A fully valid raw book normalises every field to its typed value.
def test_valid_book_is_normalised() -> None:
    book = Book(**raw_book())
    assert book.price == Decimal("51.77")
    assert book.rating == 3
    assert book.stock == 22
    assert book.category == "Poetry"


# Price text with currency symbols or encoding artifacts parses to an exact Decimal.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("£51.77", "51.77"), ("Â£10.00", "10.00"), (" £9.5 ", "9.5"), ("53.74", "53.74")],
)
def test_price_parsing(raw: str, expected: str) -> None:
    assert Book(**raw_book(price=raw)).price == Decimal(expected)


# Prices that are empty, zero, negative-looking, or over 2dp are rejected.
@pytest.mark.parametrize("raw", ["£", "", "£0.00", "£1.234", "£1.2.3"])
def test_bad_price_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(price=raw))


# Every rating word maps to its number; unknown words are rejected.
@pytest.mark.parametrize(("word", "stars"), [("One", 1), ("Two", 2), ("Four", 4), ("Five", 5)])
def test_rating_words(word: str, stars: int) -> None:
    assert Book(**raw_book(rating=word)).rating == stars


# A rating word the site has never used fails validation instead of guessing.
@pytest.mark.parametrize("word", ["Zero", "three", "Six", ""])
def test_unknown_rating_rejected(word: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(rating=word))


# Availability text converts to a stock count, with "Out of stock" meaning zero.
@pytest.mark.parametrize(
    ("text", "count"),
    [("In stock (22 available)", 22), ("  In stock (1 available) ", 1), ("Out of stock", 0)],
)
def test_stock_parsing(text: str, count: int) -> None:
    assert Book(**raw_book(stock=text)).stock == count


# Unrecognised availability text is rejected so markup drift surfaces loudly.
@pytest.mark.parametrize("text", ["In stock", "Available", "In stock (many available)"])
def test_bad_stock_rejected(text: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(stock=text))


# Blank or absent descriptions become None while the row is kept.
@pytest.mark.parametrize("value", ["", "   ", None])
def test_blank_description_is_none(value: str | None) -> None:
    assert Book(**raw_book(description=value)).description is None


# Missing required identity fields reject the row.
@pytest.mark.parametrize("field", ["upc", "title", "price"])
def test_missing_required_field_rejected(field: str) -> None:
    data = raw_book()
    del data[field]
    with pytest.raises(ValidationError):
        Book(**data)


# Blank required strings are rejected, not stored as empty values.
@pytest.mark.parametrize("field", ["upc", "title", "category"])
def test_blank_required_string_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(**{field: "  "}))


# Unexpected extra fields are forbidden by the strict model.
def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(tax="£0.00"))


# Only absolute product-page URLs on the allowed site are accepted.
@pytest.mark.parametrize(
    "url",
    [
        "/catalogue/a-light-in-the-attic_1000/index.html",
        "https://example.com/catalogue/x/index.html",
        "https://books.toscrape.com/catalogue/page-2.html",
    ],
)
def test_bad_url_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(url=url))


# A naive timestamp is rejected so every snapshot time is unambiguous UTC-aware.
def test_naive_scraped_at_rejected() -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(scraped_at=datetime(2026, 12, 14)))


# The site's "...more" truncation marker is removed from descriptions.
def test_more_marker_stripped() -> None:
    book = Book(**raw_book(description="A fine poetry collection. ...more"))
    assert book.description == "A fine poetry collection."
