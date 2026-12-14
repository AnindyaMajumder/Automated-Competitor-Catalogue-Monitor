import json
from pathlib import Path

import pytest

from catalogue.config import Config, PathsConfig, load_config
from catalogue.pipeline import latest_raw, validate_stage


# A config whose data paths all point into a temporary directory.
def tmp_config(tmp_path: Path) -> Config:
    paths = PathsConfig(
        raw_dir=tmp_path / "raw",
        clean_csv=tmp_path / "clean" / "catalogue.csv",
        validation_report=tmp_path / "validation_report.json",
        log_dir=tmp_path / "logs",
        ai_cache=tmp_path / "ai" / "ai_cache.json",
        prompt_log=tmp_path / "logs" / "prompt_log.jsonl",
    )
    base = load_config()
    return Config(crawl=base.crawl, ai=base.ai, paths=paths)


# The newest dated crawl is chosen and paired with its expected-count file.
def test_latest_raw_picks_newest(tmp_path: Path) -> None:
    for name in ["2026-12-07.jsonl", "2026-12-14.jsonl", "2026-12-14_expected.json"]:
        (tmp_path / name).touch()
    assert latest_raw(tmp_path) == (
        tmp_path / "2026-12-14.jsonl",
        tmp_path / "2026-12-14_expected.json",
    )


# A clear error tells the user to crawl first when no raw data exists.
def test_latest_raw_requires_a_crawl(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="crawl"):
        latest_raw(tmp_path)


# An incomplete crawl makes the validate stage report failure so CI goes red.
def test_validate_stage_fails_on_incomplete_crawl(tmp_path: Path, capsys) -> None:
    config = tmp_config(tmp_path)
    config.paths.raw_dir.mkdir()
    (config.paths.raw_dir / "2026-12-14.jsonl").write_text("")
    expected = [{"scope": "site", "name": "All products", "count": 1000}]
    (config.paths.raw_dir / "2026-12-14_expected.json").write_text(json.dumps(expected))
    assert validate_stage(config) is False
    assert "INCOMPLETE" in capsys.readouterr().out
