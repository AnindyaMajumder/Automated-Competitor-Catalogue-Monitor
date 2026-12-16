import json
from pathlib import Path

import httpx2
import pytest
from google.genai import errors

from catalogue.ai import (
    CONFIDENCE_LEVELS,
    PROMPT_VERSION,
    allowed_categories,
    batch_prompt,
    classify,
    daily_quota_exhausted,
    enrich,
    load_cache,
    make_client,
    match_results,
    response_schema,
    save_cache,
)
from catalogue.config import load_config, load_env_file

load_env_file()
ALLOWED = ["Fantasy", "Poetry", "Romance"]
AI = load_config().ai.model_copy(
    update={"batch_size": 2, "requests_per_minute": 60, "max_retries": 3}
)
REAL_ALLOWED = ["Business", "Food and Drink", "Mystery", "Poetry", "Travel"]
REAL_BOOKS = [
    {
        "upc": "p1",
        "title": "Leaves of Grass",
        "description": "Walt Whitman's celebrated collection of poems in free verse.",
        "category": "Default",
    },
    {
        "upc": "p2",
        "title": "The Joy of Cooking",
        "description": "The classic kitchen reference with thousands of recipes and techniques.",
        "category": "Default",
    },
    {"upc": "p3", "title": "Untitled Notes", "description": None, "category": "Add a comment"},
]


# A well-formed model answer for one batch id.
def label(batch_id: str, category: str = "Poetry", confidence: str = "High") -> dict:
    return {"id": batch_id, "category": category, "confidence": confidence, "reason": "Verse."}


# Read every record from a JSONL prompt log.
def log_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


# Only a 429 for a per-day quota counts as exhausted; per-minute limits and other errors do not.
def test_daily_quota_exhausted_detects_per_day_429() -> None:
    def quota_error(code: int, quota_id: str) -> errors.APIError:
        body = {
            "error": {
                "code": code,
                "status": "RESOURCE_EXHAUSTED",
                "details": [{"violations": [{"quotaId": quota_id}]}],
            }
        }
        return errors.ClientError(code, body)

    assert daily_quota_exhausted(
        quota_error(429, "GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    )
    assert not daily_quota_exhausted(
        quota_error(429, "GenerateRequestsPerMinutePerProjectPerModel")
    )
    assert not daily_quota_exhausted(quota_error(400, "GenerateRequestsPerDayPerProjectPerModel"))
    assert not daily_quota_exhausted(httpx2.ConnectError("offline"))


# The vague categories are excluded from the labels the model may choose.
def test_allowed_categories_excludes_vague() -> None:
    cats = ["Poetry", "Default", "Fantasy", "Add a comment", "Poetry"]
    assert allowed_categories(cats, ["Default", "Add a comment"]) == ["Fantasy", "Poetry"]


# The schema pins ids, categories and confidence levels to closed lists.
def test_response_schema_uses_enums() -> None:
    props = response_schema(["b1", "b2"], ALLOWED)["items"]["properties"]
    assert props["id"]["enum"] == ["b1", "b2"]
    assert props["category"]["enum"] == ALLOWED
    assert props["confidence"]["enum"] == ["High", "Medium", "Low"]


# The prompt lists the categories and every book, marking and truncating descriptions.
def test_batch_prompt_content() -> None:
    books = [
        {"id": "b1", "title": "Odes", "description": None},
        {"id": "b2", "title": "Saga", "description": "x" * 50},
    ]
    prompt = batch_prompt(books, ALLOWED, description_chars=10)
    assert "Allowed categories: Fantasy; Poetry; Romance" in prompt
    assert '"(no description)"' in prompt
    assert '"xxxxxxxxxx"' in prompt and "x" * 11 not in prompt


# Unknown ids, off-list categories, bad confidence and blank reasons are all discarded.
def test_match_results_filters_bad_answers() -> None:
    results = [
        label("b1"),
        label("b1", category="Fantasy"),
        label("b2", category="Cooking"),
        label("b3", confidence="Certain"),
        {**label("b4"), "reason": "  "},
        label("b9"),
        "garbage",
    ]
    ids = {"b1": "u1", "b2": "u2", "b3": "u3", "b4": "u4"}
    assert match_results(results, ids, ALLOWED) == {
        "u1": {"ai_category": "Poetry", "ai_confidence": "High", "ai_reason": "Verse."}
    }


# Vague books get AI columns and a final category; others keep their original category.
def test_enrich_adds_ai_columns() -> None:
    rows = [{"upc": "u1", "category": "Default"}, {"upc": "u2", "category": "Travel"}]
    rows.append({"upc": "u3", "category": "Add a comment"})
    labels = {"u1": {"ai_category": "Poetry", "ai_confidence": "Low", "ai_reason": "Verse."}}
    out = enrich(rows, labels, ["Default", "Add a comment"])
    assert out[0]["category_final"] == "Poetry" and out[0]["ai_confidence"] == "Low"
    assert out[1]["category_final"] == "Travel" and out[1]["ai_category"] == ""
    assert out[2]["category_final"] == "Add a comment"


# The cache round-trips through disk and starts empty on first run.
def test_cache_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "ai" / "cache.json"
    assert load_cache(path) == {}
    save_cache({"u1": {"ai_category": "Poetry"}}, path)
    assert load_cache(path) == {"u1": {"ai_category": "Poetry"}}


# Real Gemini labels every book in two paced batches with valid, stamped, logged answers.
@pytest.mark.gemini
def test_classify_with_real_gemini(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    labels, failed = classify(REAL_BOOKS, REAL_ALLOWED, make_client(AI), AI, log)
    assert failed == []
    assert labels["p1"]["ai_category"] == "Poetry"
    assert labels["p2"]["ai_category"] == "Food and Drink"
    for result in labels.values():
        assert result["ai_category"] in REAL_ALLOWED
        assert result["ai_confidence"] in CONFIDENCE_LEVELS
        assert result["ai_reason"]
        assert result["model"] in (AI.model, AI.fallback_model)
        assert result["prompt_version"] == PROMPT_VERSION
    assert len([r for r in log_records(log) if "response" in r]) == 2


# Every generation setting from config.yml is accepted by real Gemini on both models.
@pytest.mark.gemini
@pytest.mark.parametrize("model", [AI.model, AI.fallback_model])
def test_generation_settings_accepted_by_real_gemini(tmp_path: Path, model: str) -> None:
    ai = AI.model_copy(
        update={
            "model": model,
            "fallback_model": None,
            "seed": 7,
            "top_p": 0.9,
            "top_k": 20,
            "max_output_tokens": 2048,
            "thinking_level": "LOW",
        }
    )
    try:
        labels, failed = classify(REAL_BOOKS[:1], REAL_ALLOWED, make_client(ai), ai, tmp_path / "l")
    except errors.ClientError as error:
        if daily_quota_exhausted(error):
            pytest.skip(f"{model}: free-tier daily quota used up (an account limit, not a bug)")
        raise
    assert failed == []
    assert labels["p1"]["ai_category"] == "Poetry"
    assert labels["p1"]["model"] == model


# Real Gemini rejects a bad API key, and the error surfaces at once without retries.
@pytest.mark.gemini
def test_invalid_key_raises_without_retry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "invalid-key")
    log = tmp_path / "log.jsonl"
    with pytest.raises(errors.APIError) as error:
        classify(REAL_BOOKS[:1], REAL_ALLOWED, make_client(AI), AI, log)
    assert error.value.code in (400, 401, 403)
    assert len(log_records(log)) == 1


# An unknown model id fails fast with a 404 instead of retrying.
@pytest.mark.gemini
def test_unknown_model_raises_without_retry(tmp_path: Path) -> None:
    ai = AI.model_copy(update={"model": "gemini-model-that-does-not-exist"})
    log = tmp_path / "log.jsonl"
    with pytest.raises(errors.APIError) as error:
        classify(REAL_BOOKS[:1], REAL_ALLOWED, make_client(ai), ai, log)
    assert error.value.code == 404
    assert len(log_records(log)) == 1


# A primary-model timeout (real network) switches straight to the fallback model, without waiting.
@pytest.mark.gemini
def test_overload_switches_to_fallback(tmp_path: Path) -> None:
    ai = AI.model_copy(update={"request_timeout_seconds": 0.001, "max_retries": 1})
    log = tmp_path / "log.jsonl"
    with pytest.raises(httpx2.TransportError):
        classify(REAL_BOOKS[:1], REAL_ALLOWED, make_client(ai), ai, log, sleep=pytest.fail)
    assert [r["model"] for r in log_records(log)] == [ai.model, ai.fallback_model]


# A missing API key stops with a clear message before any request is made.
def test_make_client_requires_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        make_client(AI)
