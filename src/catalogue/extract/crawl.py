from datetime import UTC, datetime
from pathlib import Path

from scrapy import signals
from scrapy.crawler import CrawlerProcess
from scrapy.settings import Settings

from catalogue.config import ROOT, Config
from catalogue.console import progress_bar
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
            "LOG_FILE": str(config.paths.log_dir / "crawl.log"),
            "LOG_FILE_APPEND": False,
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
    config.paths.log_dir.mkdir(parents=True, exist_ok=True)
    process = CrawlerProcess(scrapy_settings(config, books_feed, expected_feed, dev))
    crawler = process.create_crawler(BooksSpider)
    bar = progress_bar("crawl", 0)

    # Advance the bar per book; size it once the site's total product count is read.
    def on_item(item: object, **_: object) -> None:
        if isinstance(item, ExpectedCountItem) and item.scope == "site":
            bar.max = item.count
        elif isinstance(item, BookItem):
            bar.next()

    crawler.signals.connect(on_item, signal=signals.item_scraped)
    process.crawl(crawler)
    process.start()
    bar.finish()
    errors = crawler.stats.get_value("log_count/ERROR", 0)
    log_file = (config.paths.log_dir / "crawl.log").relative_to(ROOT)
    print(f"crawl: {bar.index} books, {errors} errors (log: {log_file})")
    return books_feed, expected_feed
