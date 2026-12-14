import json
from pathlib import Path

import pytest

from catalogue.ai import PROMPT_VERSION, load_cache
from catalogue.clean import FIELDS, read_csv_rows, write_csv_rows
from catalogue.config import Config, PathsConfig, load_config
from catalogue.pipeline import classify_stage, latest_raw, validate_stage


# A config whose data paths all point into a temporary directory.
def tmp_config(tmp_path: Path) -> Config:
    paths = PathsConfig(
        raw_dir=tmp_path / "raw",
        clean_csv=tmp_path / "clean" / "catalogue.csv",
        validation_report=tmp_path / "validation_report.json",
        log_dir=tmp_path / "logs",
        ai_cache=tmp_path / "ai" / "ai_cache.json",
        prompt_log=tmp_path / "logs" / "prompt_log.jsonl",
        eval_results=tmp_path / "ai" / "eval_results.json",
        manual_review=tmp_path / "ai" / "manual_review.csv",
        review_results=tmp_path / "ai" / "review_results.json",
        snapshots_dir=tmp_path / "snapshots",
        changes_dir=tmp_path / "changes",
        demo_dir=tmp_path / "demo",
    )
    base = load_config()
    return Config(crawl=base.crawl, ai=base.ai, eval=base.eval, monitor=base.monitor, paths=paths)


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


# One clean-CSV row for a book in the given category.
def clean_row(upc: str, title: str, category: str, description: str) -> dict:
    return {
        "upc": upc,
        "title": title,
        "price": "10.00",
        "rating": "3",
        "category": category,
        "stock": "1",
        "description": description,
        "url": f"https://books.toscrape.com/catalogue/{upc}_1/index.html",
        "scraped_at": "2026-12-14T00:00:00+00:00",
    }


# Real Gemini labels only uncached or stale books, and the CSV gains AI columns.
@pytest.mark.gemini
def test_classify_stage_uses_cache_and_enriches_csv(tmp_path: Path) -> None:
    config = tmp_config(tmp_path)
    rows = [
        clean_row("c1", "Cached Odes", "Default", "Poems already labelled."),
        clean_row("s1", "Stale Sonnets", "Default", "A sonnet sequence about love and loss."),
        clean_row("n1", "Leaves of Grass", "Add a comment", "Walt Whitman's poems in free verse."),
        clean_row("t1", "Rome Guide", "Travel", "A city guide."),
        clean_row("t2", "Verse Book", "Poetry", "A book of poems."),
    ]
    write_csv_rows(rows, config.paths.clean_csv, FIELDS)
    stamp = {"ai_confidence": "High", "ai_reason": "Cached.", "classified_at": "x"}
    cache = {
        "c1": {"ai_category": "Poetry", "model": config.ai.model, "prompt_version": PROMPT_VERSION},
        "s1": {"ai_category": "Travel", "model": config.ai.model, "prompt_version": "old"},
    }
    config.paths.ai_cache.parent.mkdir(parents=True)
    config.paths.ai_cache.write_text(json.dumps({k: {**v, **stamp} for k, v in cache.items()}))

    assert classify_stage(config) is True

    prompts = [json.loads(line)["prompt"] for line in config.paths.prompt_log.open()]
    assert all("Cached Odes" not in p for p in prompts)
    assert any("Stale Sonnets" in p and "Leaves of Grass" in p for p in prompts)
    out = {row["upc"]: row for row in read_csv_rows(config.paths.clean_csv)}
    assert out["c1"]["category_final"] == "Poetry" and out["c1"]["ai_reason"] == "Cached."
    assert out["n1"]["category_final"] == "Poetry" and out["n1"]["ai_confidence"]
    assert out["t1"]["category_final"] == "Travel" and out["t1"]["ai_category"] == ""
    assert load_cache(config.paths.ai_cache)["s1"]["prompt_version"] == PROMPT_VERSION


# Without an API key the stage stops with a clear message and reports failure.
def test_classify_stage_needs_key(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("catalogue.pipeline.load_env_file", lambda: None)
    config = tmp_config(tmp_path)
    write_csv_rows([clean_row("n1", "Odes", "Default", "Poems.")], config.paths.clean_csv, FIELDS)
    assert classify_stage(config) is False
    assert "GEMINI_API_KEY" in capsys.readouterr().out
