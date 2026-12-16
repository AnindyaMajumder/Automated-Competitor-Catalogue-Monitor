import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

import httpx2
from google import genai
from google.genai import errors, types

from catalogue.config import AIConfig
from catalogue.console import progress_bar

SYSTEM_PROMPT = """You are a retail merchandiser assigning books to catalogue categories.
For each book, choose the single best category from the allowed list,
using its title and description.
Rules:
- Use only the allowed categories, spelled exactly as given.
- confidence: High = the evidence clearly fits one category; Medium = plausible, but another \
category could also fit; Low = little evidence (no or vague description, ambiguous title).
- reason: one line, at most 20 words, citing the evidence from the title or description.
- Return exactly one result per book, using its id unchanged."""
PROMPT_VERSION = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:8]
CONFIDENCE_LEVELS = ["High", "Medium", "Low"]
RATE_LIMIT_CODE = 429
OVERLOAD_CODES = {500, 502, 503, 504}
AI_FIELDS = ["ai_category", "ai_confidence", "ai_reason", "category_final"]


# Create a Gemini client from GEMINI_API_KEY with a per-request timeout.
def make_client(ai: AIConfig) -> genai.Client:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set (add it to .env or the environment)")
    timeout_ms = int(ai.request_timeout_seconds * 1000)
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_ms))


# The allowed labels: every category seen on the site except the vague ones.
def allowed_categories(categories: Iterable[str], vague: list[str]) -> list[str]:
    return sorted(set(categories) - set(vague))


# JSON schema that forces one valid id, category, confidence and reason per book.
def response_schema(ids: list[str], allowed: list[str]) -> dict:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "enum": ids},
                "category": {"type": "string", "enum": allowed},
                "confidence": {"type": "string", "enum": CONFIDENCE_LEVELS},
                "reason": {"type": "string"},
            },
            "required": ["id", "category", "confidence", "reason"],
        },
    }


# Render one batch of books (each with a short batch id) as the prompt the model classifies.
def batch_prompt(batch: list[dict], allowed: list[str], description_chars: int) -> str:
    lines = [f"Allowed categories: {'; '.join(allowed)}", "", "Books:"]
    for book in batch:
        description = (book["description"] or "")[:description_chars] or "(no description)"
        entry = {"id": book["id"], "title": book["title"], "description": description}
        lines.append(json.dumps(entry, ensure_ascii=False))
    return "\n".join(lines)


# Append one request/response record to the JSONL prompt log.
def log_call(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


# A 429 for a per-day quota: waiting minutes cannot help, only another model can.
def daily_quota_exhausted(error: Exception) -> bool:
    return getattr(error, "code", None) == RATE_LIMIT_CODE and "PerDay" in str(error)


# Call Gemini for one batch: switch to the fallback model on overload or a used-up daily quota,
# back off on other rate limits. Returns the parsed answers and the model that produced them.
def call_model(
    client,
    ai: AIConfig,
    model: str,
    prompt: str,
    schema: dict,
    log_path: Path,
    sleep: Callable = time.sleep,
) -> tuple[list, str]:
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        temperature=ai.temperature,
        seed=ai.seed,
        top_p=ai.top_p,
        top_k=ai.top_k,
        max_output_tokens=ai.max_output_tokens,
        thinking_config=types.ThinkingConfig(thinking_level=ai.thinking_level)
        if ai.thinking_level
        else None,
        response_mime_type="application/json",
        response_json_schema=schema,
    )
    for attempt in range(ai.max_retries + 1):
        record = {
            "at": datetime.now(UTC).isoformat(),
            "model": model,
            "prompt_version": PROMPT_VERSION,
            "attempt": attempt + 1,
            "system": SYSTEM_PROMPT,
            "prompt": prompt,
        }
        try:
            response = client.models.generate_content(model=model, contents=prompt, config=config)
        except (errors.APIError, httpx2.TransportError) as error:
            code = getattr(error, "code", None)
            log_call(log_path, {**record, "error": f"{code or type(error).__name__} {error}"})
            daily = daily_quota_exhausted(error)
            switch = code in OVERLOAD_CODES or isinstance(error, httpx2.TransportError) or daily
            if not (switch or code == RATE_LIMIT_CODE) or attempt == ai.max_retries:
                raise
            if switch and ai.fallback_model and model != ai.fallback_model:
                model = ai.fallback_model
            elif daily:
                raise
            else:
                sleep(min(ai.backoff_base_seconds * 2**attempt, ai.backoff_max_seconds))
            continue
        log_call(log_path, {**record, "response": response.text})
        try:
            return json.loads(response.text or "[]"), model
        except json.JSONDecodeError:
            return [], model
    return [], model


# Keep only well-formed answers for ids in this batch, keyed by UPC (first answer wins).
def match_results(results: object, id_to_upc: dict[str, str], allowed: list[str]) -> dict:
    labels: dict[str, dict] = {}
    for result in results if isinstance(results, list) else []:
        if not isinstance(result, dict):
            continue
        upc = id_to_upc.get(result.get("id"))
        reason = " ".join(str(result.get("reason", "")).split())
        if (
            upc
            and upc not in labels
            and result.get("category") in allowed
            and result.get("confidence") in CONFIDENCE_LEVELS
            and reason
        ):
            labels[upc] = {
                "ai_category": result["category"],
                "ai_confidence": result["confidence"],
                "ai_reason": reason,
            }
    return labels


# Classify books in paced batches; return labels by UPC and the UPCs that never got a valid label.
def classify(
    books: list[dict],
    allowed: list[str],
    client,
    ai: AIConfig,
    log_path: Path,
    sleep: Callable = time.sleep,
) -> tuple[dict[str, dict], list[str]]:
    labels: dict[str, dict] = {}
    pending = list(books)
    model = ai.model  # becomes the fallback for the rest of the run once the primary is overloaded
    calls = 0
    for _ in range(1 + ai.retry_rounds):  # later rounds retry books skipped or answered badly
        batches = [pending[i : i + ai.batch_size] for i in range(0, len(pending), ai.batch_size)]
        for batch in progress_bar("classify", len(batches)).iter(batches):
            if calls:
                sleep(60 / ai.requests_per_minute)
            calls += 1
            id_to_upc = {f"b{n}": book["upc"] for n, book in enumerate(batch, start=1)}
            numbered = [{**book, "id": f"b{n}"} for n, book in enumerate(batch, start=1)]
            prompt = batch_prompt(numbered, allowed, ai.description_chars)
            schema = response_schema(list(id_to_upc), allowed)
            results, model = call_model(client, ai, model, prompt, schema, log_path, sleep)
            stamp = {
                "model": model,
                "prompt_version": PROMPT_VERSION,
                "classified_at": datetime.now(UTC).isoformat(),
            }
            for upc, label in match_results(results, id_to_upc, allowed).items():
                labels[upc] = {**label, **stamp}
        pending = [book for book in pending if book["upc"] not in labels]
        if not pending:
            break
    return labels, [book["upc"] for book in pending]


# Add AI columns to every row; category_final is the AI label for vague books, else the original.
def enrich(rows: list[dict], labels: dict[str, dict], vague: list[str]) -> list[dict]:
    enriched = []
    for row in rows:
        label = labels.get(row["upc"]) if row["category"] in vague else None
        enriched.append(
            {
                **row,
                "ai_category": label["ai_category"] if label else "",
                "ai_confidence": label["ai_confidence"] if label else "",
                "ai_reason": label["ai_reason"] if label else "",
                "category_final": label["ai_category"] if label else row["category"],
            }
        )
    return enriched


# Read the label cache (UPC -> label), or an empty cache on first run.
def load_cache(path: Path) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# Write the label cache sorted by UPC so weekly diffs stay small.
def save_cache(cache: dict[str, dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cache, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
