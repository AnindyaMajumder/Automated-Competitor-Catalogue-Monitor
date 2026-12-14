from datetime import UTC, datetime
from pathlib import Path

from scrapy.crawler import CrawlerProcess
from scrapy.settings import Settings

from catalogue.config import Config
from catalogue.extract.spider import BookItem, BooksSpider, ExpectedCountItem


# Build Scrapy settings from fixed policy plus the tunable values in config.yml.
def scrapy_settings(config: Config, books_feed: Path, expected_feed: Path, dev: bool) -> Settings:
    settings = Settings()
    settings.setmodule("catalogue.extract.settings")
    crawl = config.crawl
    settings.setdict(
        {
            "USER_AGENT": crawl.user_agent,
            "CONCURRENT_REQUESTS_PER_DOMAIN": crawl.concurrent_requests,
            "DOWNLOAD_DELAY": crawl.download_delay,
            "AUTOTHROTTLE_START_DELAY": crawl.autothrottle_start_delay,
            "AUTOTHROTTLE_TARGET_CONCURRENCY": crawl.autothrottle_target_concurrency,
            "RETRY_TIMES": crawl.retry_times,
            "HTTPCACHE_ENABLED": dev,
            "FEEDS": {
                str(books_feed): {
                    "format": "jsonlines",
                    "item_classes": [BookItem],
                    "overwrite": True,
                },
                str(expected_feed): {
                    "format": "json",
                    "item_classes": [ExpectedCountItem],
                    "overwrite": True,
                    "indent": 2,
                },
            },
        }
    )
    return settings


# Crawl the whole site into today's raw book feed and expected-count feed; return both paths.
def run_crawl(config: Config, dev: bool = False) -> tuple[Path, Path]:
    today = datetime.now(UTC).date().isoformat()
    books_feed = config.paths.raw_dir / f"{today}.jsonl"
    expected_feed = config.paths.raw_dir / f"{today}_expected.json"
    process = CrawlerProcess(scrapy_settings(config, books_feed, expected_feed, dev))
    process.crawl(BooksSpider)
    process.start()
    return books_feed, expected_feed
