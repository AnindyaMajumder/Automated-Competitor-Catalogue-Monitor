from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import scrapy
from scrapy.http import Response

SITE = "https://books.toscrape.com/"


@dataclass
class BookItem:
    upc: str | None
    title: str | None
    price: str | None
    rating: str | None
    category: str | None
    stock: str | None
    description: str | None
    url: str
    scraped_at: str


@dataclass
class ExpectedCountItem:
    scope: str  # "site" for the whole catalogue, "category" for one category
    name: str
    count: int


# Read the "N results" figure the site prints above every listing.
def result_count(response: Response) -> int:
    return int(response.css("form.form-horizontal strong::text").get())


# Collapse runs of whitespace and newlines into single spaces.
def squash(text: str) -> str:
    return " ".join(text.split())


class BooksSpider(scrapy.Spider):
    name = "books"
    start_urls = [SITE]

    # Home page: record the site total, queue every category count, and crawl it as listing page 1.
    def parse(self, response: Response) -> Iterator:
        yield ExpectedCountItem("site", "All products", result_count(response))
        for href in response.css(".side_categories ul ul a::attr(href)").getall():
            yield response.follow(href, self.parse_category)
        yield from self.parse_listing(response)

    # Category page 1: record how many books the site says the category holds.
    def parse_category(self, response: Response) -> Iterator[ExpectedCountItem]:
        name = response.css(".page-header h1::text").get()
        yield ExpectedCountItem("category", name, result_count(response))

    # Listing page: follow every product link, then the next page if there is one.
    def parse_listing(self, response: Response) -> Iterator[scrapy.Request]:
        for href in response.css("article.product_pod h3 a::attr(href)").getall():
            yield response.follow(href, self.parse_book)
        next_page = response.css("li.next a::attr(href)").get()
        if next_page:
            yield response.follow(next_page, self.parse_listing)

    # Product page: capture raw field text for the Book model to clean and validate.
    def parse_book(self, response: Response) -> Iterator[BookItem]:
        main = response.css(".product_main")
        rating_class = main.css(".star-rating::attr(class)").get()
        yield BookItem(
            upc=response.xpath('//th[text()="UPC"]/following-sibling::td/text()').get(),
            title=main.css("h1::text").get(),
            price=main.css(".price_color::text").get(),
            rating=rating_class.split()[-1] if rating_class else None,
            category=response.css(".breadcrumb li:nth-child(3) a::text").get(),
            stock=squash(" ".join(main.css(".availability::text").getall())),
            description=response.css("#product_description + p::text").get(),
            url=response.url,
            scraped_at=datetime.now(UTC).isoformat(),
        )
