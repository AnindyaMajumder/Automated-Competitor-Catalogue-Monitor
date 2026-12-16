import json
from collections import Counter
from pathlib import Path

import pytest
from test_pipeline import clean_row, tmp_config

from catalogue.ai import PROMPT_VERSION, make_client
from catalogue.ai_eval import (
    eval_is_current,
    gold_sample,
    review_rows,
    review_sample,
    run_eval,
    score_review,
    summarise,
)
from catalogue.clean import FIELDS, read_csv_rows, write_csv_rows
from catalogue.config import load_config, load_env_file
from catalogue.pipeline import eval_stage, review_stage

load_env_file()
AI = load_config().ai.model_copy(update={"requests_per_minute": 60, "max_retries": 3})
VAGUE = ["Default", "Add a comment"]


# Catalogue rows: `count` books in each named category.
def catalogue(**counts: int) -> list[dict]:
    return [
        {"upc": f"{name[:3]}{i}", "title": f"{name} {i}", "category": name, "description": "x"}
        for name, count in counts.items()
        for i in range(count)
    ]


# One scored eval item.
def item(true: str, predicted: str, confidence: str = "High", model: str = "m1") -> dict:
    return {
        "true": true,
        "predicted": predicted,
        "confidence": confidence,
        "model": model,
        "correct": true == predicted,
    }


# AI-labelled catalogue rows with the given confidence bands.
def labelled(*bands: str) -> list[dict]:
    return [
        {
            **clean_row(f"u{i}", f"Book {i}", "Default", "d"),
            "ai_category": "Poetry",
            "ai_confidence": band,
            "ai_reason": "r",
            "category_final": "Poetry",
        }
        for i, band in enumerate(bands)
    ]


# The gold set skips vague books, spreads evenly across categories, and is reproducible.
def test_gold_sample_is_balanced_and_seeded() -> None:
    rows = catalogue(Poetry=10, Travel=10, Music=1, Default=10)
    gold = gold_sample(rows, VAGUE, size=7, seed=1)
    counts = Counter(book["category"] for book in gold)
    assert "Default" not in counts
    assert counts == {"Music": 1, "Poetry": 3, "Travel": 3}
    assert gold == gold_sample(list(reversed(rows)), VAGUE, size=7, seed=1)
    assert gold != gold_sample(rows, VAGUE, size=7, seed=2)


# The gold set never exceeds the available books.
def test_gold_sample_caps_at_available() -> None:
    assert len(gold_sample(catalogue(Poetry=2), VAGUE, size=50, seed=1)) == 2


# Accuracy is summarised overall, per band and per model, with confusions ranked.
def test_summarise() -> None:
    items = [
        item("Poetry", "Poetry"),
        item("Fiction", "Contemporary", "Medium"),
        item("Fiction", "Contemporary", "Medium", model="m2"),
        item("Travel", "History", "Low", model="m2"),
    ]
    summary = summarise(items, top_confusions=1)
    assert summary["overall"] == {"n": 4, "correct": 1, "accuracy": 0.25}
    assert summary["by_confidence"]["High"]["accuracy"] == 1.0
    assert summary["by_confidence"]["Medium"] == {"n": 2, "correct": 0, "accuracy": 0.0}
    assert summary["by_model"]["m2"]["n"] == 2
    assert summary["top_confusions"] == [
        {"true": "Fiction", "predicted": "Contemporary", "count": 2}
    ]


# The review sample honours the band mix, takes all of a short band, and is reproducible.
def test_review_sample_mix() -> None:
    rows = labelled(*["High"] * 8, *["Medium"] * 6, "Low") + labelled()
    rows.append(
        {**clean_row("t1", "Travel", "Travel", "d"), "ai_category": "", "ai_confidence": ""}
    )
    sample = review_sample(rows, {"High": 5, "Medium": 5, "Low": 3}, seed=42)
    assert Counter(r["ai_confidence"] for r in sample) == {"High": 5, "Medium": 5, "Low": 1}
    assert all(r["ai_category"] for r in sample)
    assert sample == review_sample(rows, {"High": 5, "Medium": 5, "Low": 3}, seed=42)


# Review rows carry the AI label and blank columns for the human verdict.
def test_review_rows_have_blank_verdicts() -> None:
    [row] = review_rows(labelled("High"))
    assert row["original_category"] == "Default"
    assert row["ai_category"] == "Poetry"
    assert row["verdict"] == row["correct_category"] == ""


# Y/N verdicts are scored per band; blanks are reported as pending.
def test_score_review() -> None:
    rows = [
        {"upc": "a", "ai_confidence": "High", "verdict": "Y"},
        {"upc": "b", "ai_confidence": "High", "verdict": " yes "},
        {"upc": "c", "ai_confidence": "Medium", "verdict": "n"},
        {"upc": "d", "ai_confidence": "Low", "verdict": ""},
    ]
    result = score_review(rows)
    assert result["overall"] == {"n": 3, "correct": 2, "accuracy": 0.667}
    assert result["by_confidence"]["High"]["accuracy"] == 1.0
    assert result["by_confidence"]["Low"]["accuracy"] is None
    assert result["pending"] == ["d"]


# Saved eval results are reused only for the same prompt, models and gold set.
def test_eval_is_current() -> None:
    gold = [{"upc": "a"}, {"upc": "b"}]
    saved = {
        "prompt_version": PROMPT_VERSION,
        "model": AI.model,
        "fallback_model": AI.fallback_model,
        "gold_upcs": ["a", "b"],
    }
    assert eval_is_current(saved, gold, AI)
    assert not eval_is_current({**saved, "prompt_version": "old"}, gold, AI)
    assert not eval_is_current(saved, [{"upc": "a"}], AI)


# Real Gemini classifies a small gold set blind, and obvious books are scored correct.
@pytest.mark.gemini
def test_run_eval_with_real_gemini(tmp_path: Path) -> None:
    gold = [
        clean_row("g1", "Leaves of Grass", "Poetry", "Walt Whitman's poems in free verse."),
        clean_row("g2", "The Joy of Cooking", "Food and Drink", "Thousands of classic recipes."),
    ]
    allowed = ["Food and Drink", "Mystery", "Poetry", "Travel"]
    results = run_eval(
        gold, allowed, make_client(AI), AI, tmp_path / "log.jsonl", top_confusions=10
    )
    assert results["overall"] == {"n": 2, "correct": 2, "accuracy": 1.0}
    assert results["mistakes"] == [] and results["failed"] == []
    assert results["gold_upcs"] == ["g1", "g2"]
    prompts = [json.loads(line)["prompt"] for line in (tmp_path / "log.jsonl").open()]
    assert all('"category"' not in prompt.split("Books:")[1] for prompt in prompts)


# The eval stage gates on accuracy and reuses saved results instead of calling Gemini again.
@pytest.mark.gemini
def test_eval_stage_gates_and_caches(tmp_path: Path, capsys) -> None:
    config = tmp_config(tmp_path)
    config.eval.gold_size = 2
    config.eval.min_accuracy = 0.5
    rows = [
        clean_row("g1", "Leaves of Grass", "Poetry", "Walt Whitman's poems in free verse."),
        clean_row("g2", "The Joy of Cooking", "Food and Drink", "Thousands of classic recipes."),
        clean_row("v1", "Odes", "Default", "Poems."),
    ]
    write_csv_rows(rows, config.paths.clean_csv, FIELDS)
    assert eval_stage(config) is True
    calls = len(config.paths.prompt_log.read_text().splitlines())
    assert eval_stage(config) is True
    assert len(config.paths.prompt_log.read_text().splitlines()) == calls
    assert "eval (cached)" in capsys.readouterr().out
    saved = json.loads(config.paths.eval_results.read_text())
    saved["overall"]["accuracy"] = 0.4
    config.paths.eval_results.write_text(json.dumps(saved))
    assert eval_stage(config) is False


# The review stage writes the sheet once, never overwrites it, and scores filled verdicts.
def test_review_stage_flow(tmp_path: Path) -> None:
    config = tmp_config(tmp_path)
    write_csv_rows(
        labelled("High", "Medium", "Low"),
        config.paths.clean_csv,
        FIELDS + ["ai_category", "ai_confidence", "ai_reason", "category_final"],
    )
    assert review_stage(config) is True
    sheet = read_csv_rows(config.paths.manual_review)
    assert len(sheet) == 3
    for row, verdict in zip(sheet, ["Y", "N", "Y"], strict=True):
        row["verdict"] = verdict
    write_csv_rows(sheet, config.paths.manual_review, list(sheet[0]))
    assert review_stage(config) is True
    assert [r["verdict"] for r in read_csv_rows(config.paths.manual_review)] == ["Y", "N", "Y"]
    assert review_stage(config, score=True) is True
    scored = json.loads(config.paths.review_results.read_text())
    assert scored["overall"] == {"n": 3, "correct": 2, "accuracy": 0.667}
