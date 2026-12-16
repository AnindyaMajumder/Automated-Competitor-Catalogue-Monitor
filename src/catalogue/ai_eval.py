import json
import random
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from catalogue.ai import CONFIDENCE_LEVELS, PROMPT_VERSION, classify
from catalogue.config import AIConfig

REVIEW_FIELDS = [
    "upc",
    "title",
    "original_category",
    "description",
    "ai_category",
    "ai_confidence",
    "ai_reason",
    "verdict",
    "correct_category",
    "notes",
]


# Pick a seeded gold set of known-category books, spread evenly across categories (round-robin).
def gold_sample(rows: list[dict], vague: list[str], size: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    by_category: dict[str, list[dict]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r["upc"]):
        if row["category"] not in vague:
            by_category[row["category"]].append(row)
    queues = [by_category[name] for name in sorted(by_category)]
    for queue in queues:
        rng.shuffle(queue)
    picked: list[dict] = []
    while len(picked) < size and any(queues):
        for queue in queues:
            if queue and len(picked) < size:
                picked.append(queue.pop())
    return picked


# Accuracy for a group of scored items (None when the group is empty).
def accuracy(items: list[dict]) -> dict:
    correct = sum(item["correct"] for item in items)
    return {
        "n": len(items),
        "correct": correct,
        "accuracy": round(correct / len(items), 3) if items else None,
    }


# Summarise accuracy overall, per confidence band and per model, plus the commonest confusions.
def summarise(items: list[dict], top_confusions: int) -> dict:
    confusions = Counter((i["true"], i["predicted"]) for i in items if not i["correct"])
    return {
        "overall": accuracy(items),
        "by_confidence": {
            band: accuracy([i for i in items if i["confidence"] == band])
            for band in CONFIDENCE_LEVELS
        },
        "by_model": {
            model: accuracy([i for i in items if i["model"] == model])
            for model in sorted({i["model"] for i in items})
        },
        "top_confusions": [
            {"true": true, "predicted": predicted, "count": count}
            for (true, predicted), count in confusions.most_common(top_confusions)
        ],
    }


# Classify the gold set blind (only title and description are sent) and score each prediction.
def run_eval(
    gold: list[dict], allowed: list[str], client, ai: AIConfig, log_path: Path, top_confusions: int
) -> dict:
    labels, failed = classify(gold, allowed, client, ai, log_path)
    items = [
        {
            "upc": book["upc"],
            "title": book["title"],
            "true": book["category"],
            "predicted": labels[book["upc"]]["ai_category"],
            "confidence": labels[book["upc"]]["ai_confidence"],
            "reason": labels[book["upc"]]["ai_reason"],
            "model": labels[book["upc"]]["model"],
            "correct": labels[book["upc"]]["ai_category"] == book["category"],
        }
        for book in gold
        if book["upc"] in labels
    ]
    return {
        "evaluated_at": datetime.now(UTC).isoformat(),
        "model": ai.model,
        "fallback_model": ai.fallback_model,
        "prompt_version": PROMPT_VERSION,
        "gold_upcs": sorted(book["upc"] for book in gold),
        **summarise(items, top_confusions),
        "failed": failed,
        "mistakes": [item for item in items if not item["correct"]],
        "items": items,
    }


# True when saved results were produced by the same prompt, models and gold set.
def eval_is_current(results: dict, gold: list[dict], ai: AIConfig) -> bool:
    return (
        results.get("prompt_version") == PROMPT_VERSION
        and results.get("model") == ai.model
        and results.get("fallback_model") == ai.fallback_model
        and results.get("gold_upcs") == sorted(book["upc"] for book in gold)
    )


# Pick a seeded sample of AI-labelled books per confidence band, taking all if a band is short.
def review_sample(rows: list[dict], mix: dict[str, int], seed: int) -> list[dict]:
    rng = random.Random(seed)
    labelled = sorted((r for r in rows if r["ai_category"]), key=lambda r: r["upc"])
    sample = []
    for band, count in mix.items():
        pool = [row for row in labelled if row["ai_confidence"] == band]
        sample.extend(rng.sample(pool, min(count, len(pool))))
    return sample


# Turn sampled catalogue rows into review-sheet rows with blank columns for the human verdict.
def review_rows(sample: list[dict]) -> list[dict]:
    return [
        {
            "upc": row["upc"],
            "title": row["title"],
            "original_category": row["category"],
            "description": row["description"],
            "ai_category": row["ai_category"],
            "ai_confidence": row["ai_confidence"],
            "ai_reason": row["ai_reason"],
            "verdict": "",
            "correct_category": "",
            "notes": "",
        }
        for row in sample
    ]


# Score Y/N verdicts: accuracy overall and per confidence band, counting blanks as pending.
def score_review(rows: list[dict]) -> dict:
    verdicts = {"y": True, "yes": True, "n": False, "no": False}
    scored = [
        {"confidence": row["ai_confidence"], "correct": verdicts[row["verdict"].strip().lower()]}
        for row in rows
        if row["verdict"].strip().lower() in verdicts
    ]
    pending = [row["upc"] for row in rows if row["verdict"].strip().lower() not in verdicts]
    return {
        "scored_at": datetime.now(UTC).isoformat(),
        "overall": accuracy(scored),
        "by_confidence": {
            band: accuracy([s for s in scored if s["confidence"] == band])
            for band in CONFIDENCE_LEVELS
        },
        "pending": pending,
    }


# Write a JSON results file with stable formatting.
def save_json(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
