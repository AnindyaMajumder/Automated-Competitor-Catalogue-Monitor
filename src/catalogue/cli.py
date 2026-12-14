import argparse
from datetime import UTC, datetime
from pathlib import Path

from scrapy.crawler import CrawlerProcess
from scrapy.settings import Settings

from catalogue.extract.spider import BookItem, BooksSpider, ExpectedCountItem

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"


# Crawl the whole site into today's raw book feed and expected-count feed.
def crawl(dev: bool) -> None:
    today = datetime.now(UTC).date().isoformat()
    settings = Settings()
    settings.setmodule("catalogue.extract.settings")
    settings.set(
        "FEEDS",
        {
            str(RAW_DIR / f"{today}.jsonl"): {
                "format": "jsonlines",
                "item_classes": [BookItem],
                "overwrite": True,
            },
            str(RAW_DIR / f"{today}_expected.json"): {
                "format": "json",
                "item_classes": [ExpectedCountItem],
                "overwrite": True,
                "indent": 2,
            },
        },
    )
    if dev:
        settings.set("HTTPCACHE_ENABLED", True)
    process = CrawlerProcess(settings)
    process.crawl(BooksSpider)
    process.start()


# Parse command-line arguments and dispatch to the requested pipeline stage.
def main() -> None:
    parser = argparse.ArgumentParser(prog="catalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    crawl_cmd = commands.add_parser("crawl", help="crawl books.toscrape.com into data/raw/")
    crawl_cmd.add_argument("--dev", action="store_true", help="cache responses on disk")
    args = parser.parse_args()
    if args.command == "crawl":
        crawl(args.dev)
