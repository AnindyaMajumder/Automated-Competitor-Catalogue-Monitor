from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from catalogue.config import CONFIG_FILE, ROOT, load_config
from catalogue.extract.crawl import scrapy_settings


# The committed config.yml loads and its paths resolve inside the repository.
def test_repo_config_loads() -> None:
    config = load_config()
    assert config.crawl.concurrent_requests >= 1
    assert config.paths.raw_books == ROOT / "staging" / "books.jsonl"


# A misspelled key fails at startup instead of being silently ignored.
def test_unknown_key_rejected(tmp_path: Path) -> None:
    data = yaml.safe_load(CONFIG_FILE.read_text())
    data["crawl"]["concurency"] = 99
    bad = tmp_path / "config.yml"
    bad.write_text(yaml.safe_dump(data))
    with pytest.raises(ValidationError):
        load_config(bad)


# robots.txt obedience cannot be switched off from config.yml.
def test_ignoring_robots_txt_rejected(tmp_path: Path) -> None:
    data = yaml.safe_load(CONFIG_FILE.read_text())
    data["crawl"]["obey_robots_txt"] = False
    bad = tmp_path / "config.yml"
    bad.write_text(yaml.safe_dump(data))
    with pytest.raises(ValidationError):
        load_config(bad)


# A thinking level Gemini does not know is rejected at startup, not mid-run.
def test_unknown_thinking_level_rejected(tmp_path: Path) -> None:
    data = yaml.safe_load(CONFIG_FILE.read_text())
    data["ai"]["thinking_level"] = "TURBO"
    bad = tmp_path / "config.yml"
    bad.write_text(yaml.safe_dump(data))
    with pytest.raises(ValidationError):
        load_config(bad)


# An out-of-range crawl rate is rejected.
def test_excessive_concurrency_rejected(tmp_path: Path) -> None:
    data = yaml.safe_load(CONFIG_FILE.read_text())
    data["crawl"]["concurrent_requests"] = 100
    bad = tmp_path / "config.yml"
    bad.write_text(yaml.safe_dump(data))
    with pytest.raises(ValidationError):
        load_config(bad)


# Config values reach Scrapy, including the polite-crawl policy.
def test_scrapy_settings_follow_config(tmp_path: Path) -> None:
    config = load_config()
    settings = scrapy_settings(config, tmp_path / "b.jsonl", tmp_path / "e.json", dev=True)
    assert settings.getint("CONCURRENT_REQUESTS_PER_DOMAIN") == config.crawl.concurrent_requests
    assert settings.get("USER_AGENT") == config.crawl.user_agent
    assert settings.getbool("ROBOTSTXT_OBEY") is True
    assert settings.getbool("AUTOTHROTTLE_ENABLED") is config.crawl.autothrottle
    assert settings.get("FEED_EXPORT_ENCODING") == "utf-8"
    assert settings.getbool("HTTPCACHE_ENABLED") is True
    assert len(settings.getdict("FEEDS")) == 2


# Scrapy logs go to a file so they do not garble the terminal progress bar.
def test_scrapy_logs_to_file(tmp_path: Path) -> None:
    config = load_config()
    settings = scrapy_settings(config, tmp_path / "b.jsonl", tmp_path / "e.json", dev=False)
    assert settings.get("LOG_FILE") == str(config.paths.log_dir / "crawl.log")
    assert settings.getbool("HTTPCACHE_ENABLED") is False
