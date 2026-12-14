from dataclasses import asdict
from urllib.request import Request, urlopen

import pytest
from scrapy.http import HtmlResponse

from catalogue.clean import Book
from catalogue.config import load_config
from catalogue.extract.spider import SITE, BooksSpider

URL = f"{SITE}catalogue/a-light-in-the-attic_1000/index.html"


# One real product page still parses and validates, catching site markup drift.
@pytest.mark.live
def test_live_detail_page_still_parses() -> None:
    request = Request(URL, headers={"User-Agent": load_config().crawl.user_agent})
    with urlopen(request, timeout=30) as page:
        response = HtmlResponse(url=URL, body=page.read(), encoding="utf-8")
    [item] = BooksSpider().parse_book(response)
    book = Book(**asdict(item))
    assert book.upc and book.price > 0 and 1 <= book.rating <= 5
