from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

import scrapy
from scrapy.http import HtmlResponse

from catalogue.clean import Book
from catalogue.extract.spider import SITE, BookItem, BooksSpider, ExpectedCountItem

FIXTURES = Path(__file__).parent / "fixtures"


# Wrap a saved HTML page in a Scrapy response as if it had been downloaded from url.
def fixture_response(name: str, url: str) -> HtmlResponse:
    return HtmlResponse(url=url, body=(FIXTURES / name).read_bytes(), encoding="utf-8")


# Split spider output into requests and items, keyed by callback name for requests.
def split(results: list) -> tuple[dict[str, list[str]], list]:
    requests: dict[str, list[str]] = {}
    items = []
    for result in results:
        if isinstance(result, scrapy.Request):
            requests.setdefault(result.callback.__name__, []).append(result.url)
        else:
            items.append(result)
    return requests, items


# The home page yields the site total, 50 category requests, 20 books and the next page.
def test_home_page() -> None:
    requests, items = split(list(BooksSpider().parse(fixture_response("home.html", SITE))))
    assert items == [ExpectedCountItem("site", "All products", 1000)]
    assert len(requests["parse_category"]) == 50
    assert len(requests["parse_book"]) == 20
    assert requests["parse_listing"] == [f"{SITE}catalogue/page-2.html"]


# A middle listing page links 20 books and the following page.
def test_listing_page_follows_next() -> None:
    url = f"{SITE}catalogue/page-1.html"
    requests, _ = split(
        list(BooksSpider().parse_listing(fixture_response("listing_page1.html", url)))
    )
    assert len(requests["parse_book"]) == 20
    assert requests["parse_listing"] == [f"{SITE}catalogue/page-2.html"]
    assert all(u.startswith(f"{SITE}catalogue/") for u in requests["parse_book"])


# The last listing page stops pagination.
def test_last_listing_page_stops() -> None:
    url = f"{SITE}catalogue/page-50.html"
    requests, _ = split(
        list(BooksSpider().parse_listing(fixture_response("listing_page50.html", url)))
    )
    assert len(requests["parse_book"]) == 20
    assert "parse_listing" not in requests


# A category page yields its name and the site's stated book count.
def test_category_count() -> None:
    url = f"{SITE}catalogue/category/books/poetry_23/index.html"
    items = list(BooksSpider().parse_category(fixture_response("category_poetry.html", url)))
    assert items == [ExpectedCountItem("category", "Poetry", 19)]


# A product page yields raw fields that validate into a fully typed Book.
def test_detail_page_validates() -> None:
    url = f"{SITE}catalogue/a-light-in-the-attic_1000/index.html"
    [item] = BooksSpider().parse_book(fixture_response("detail_normal.html", url))
    assert isinstance(item, BookItem)
    book = Book(**asdict(item))
    assert book.upc == "a897fe39b1053632"
    assert book.title == "A Light in the Attic"
    assert book.price == Decimal("51.77")
    assert book.rating == 3
    assert book.category == "Poetry"
    assert book.stock == 22
    assert book.description.startswith("It's hard to imagine a world without")
    assert not book.description.endswith("...more")
    assert book.description.count("It's hard to imagine a world without") == 1
    assert book.url == url


# Fields come from the main product block, not the "recommended" books further down.
def test_detail_ignores_recommended_block() -> None:
    url = f"{SITE}catalogue/alice-in-wonderland-alices-adventures-in-wonderland-1_5/index.html"
    [item] = BooksSpider().parse_book(fixture_response("detail_no_description.html", url))
    assert item.price == "£55.53"
    assert item.rating == "One"
    assert item.stock == "In stock (1 available)"


# A product page with no description still validates, with description set to None.
def test_detail_without_description() -> None:
    url = f"{SITE}catalogue/alice-in-wonderland-alices-adventures-in-wonderland-1_5/index.html"
    [item] = BooksSpider().parse_book(fixture_response("detail_no_description.html", url))
    book = Book(**asdict(item))
    assert book.description is None
    assert book.upc == "cd2a2a70dd5d176d"
