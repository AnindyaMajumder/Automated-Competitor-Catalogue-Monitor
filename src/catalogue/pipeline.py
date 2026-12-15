import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from catalogue.ai import (
    AI_FIELDS,
    PROMPT_VERSION,
    allowed_categories,
    classify,
    enrich,
    load_cache,
    make_client,
    save_cache,
)
from catalogue.ai_eval import (
    REVIEW_FIELDS,
    eval_is_current,
    gold_sample,
    review_rows,
    review_sample,
    run_eval,
    save_json,
    score_review,
)
from catalogue.clean import FIELDS, read_csv_rows, validate, write_csv_rows
from catalogue.config import ROOT, Config, load_env_file
from catalogue.extract.crawl import run_crawl
from catalogue.monitor import (
    CHANGE_FIELDS,
    count_changes,
    demo_last_week,
    describe_changes,
    diff,
    previous_snapshot,
    summary_markdown,
)


# Find the newest raw crawl feed and its matching expected-count file.
def latest_raw(raw_dir: Path) -> tuple[Path, Path]:
    feeds = sorted(raw_dir.glob("????-??-??.jsonl"))
    if not feeds:
        raise FileNotFoundError(f"no raw crawl in {raw_dir}; run `catalogue crawl` first")
    return feeds[-1], feeds[-1].with_name(f"{feeds[-1].stem}_expected.json")


# Validate the newest crawl, print a one-line verdict, and return whether it is complete.
def validate_stage(config: Config) -> bool:
    paths = config.paths
    report = validate(*latest_raw(paths.raw_dir), paths.clean_csv, paths.validation_report)
    failed = [name for name, check in report["checks"].items() if not check["passed"]]
    stated = report["checks"]["total_matches_site"]["stated"]
    verdict = "COMPLETE" if report["complete"] else f"INCOMPLETE (failed: {', '.join(failed)})"
    print(
        f"validate: {report['rows_clean']}/{stated} books, "
        f"{report['duplicates_removed']} duplicates removed, "
        f"{len(report['rejected'])} rejected -> {verdict}"
    )
    return report["complete"]


# Label vague-category books missing from the cache, then add AI columns to the clean CSV.
def classify_stage(config: Config) -> bool:
    paths, ai = config.paths, config.ai
    rows = read_csv_rows(paths.clean_csv)
    allowed = allowed_categories((row["category"] for row in rows), ai.vague_categories)
    cache = load_cache(paths.ai_cache)
    usable_models = {ai.model, ai.fallback_model}
    current = {
        upc: label
        for upc, label in cache.items()
        if label["model"] in usable_models and label["prompt_version"] == PROMPT_VERSION
    }
    vague = [row for row in rows if row["category"] in ai.vague_categories]
    todo = [row for row in vague if row["upc"] not in current]
    failed: list[str] = []
    if todo:
        load_env_file()
        try:
            client = make_client(ai)
        except RuntimeError as error:
            print(f"classify: {error}")
            return False
        labels, failed = classify(todo, allowed, client, ai, paths.prompt_log)
        cache.update(labels)
        save_cache(cache, paths.ai_cache)
        current.update(labels)
    enriched = enrich(rows, current, ai.vague_categories)
    write_csv_rows(enriched, paths.clean_csv, FIELDS + AI_FIELDS)
    print(
        f"classify: {len(vague)} vague books, {len(vague) - len(todo)} from cache, "
        f"{len(todo) - len(failed)} newly labelled, {len(failed)} failed"
    )
    return not failed


# Format an accuracy dict as "7/10 = 70.0%" (or "n/a" for an empty group).
def describe(result: dict) -> str:
    if result["accuracy"] is None:
        return "n/a"
    return f"{result['correct']}/{result['n']} = {result['accuracy']:.1%}"


# Measure accuracy on a blind gold set (reusing saved results if nothing changed) and gate on it.
def eval_stage(config: Config) -> bool:
    paths, ai = config.paths, config.ai
    rows = read_csv_rows(paths.clean_csv)
    allowed = allowed_categories((row["category"] for row in rows), ai.vague_categories)
    gold = gold_sample(rows, ai.vague_categories, config.eval.gold_size, config.eval.seed)
    saved = json.loads(paths.eval_results.read_text()) if paths.eval_results.exists() else {}
    if eval_is_current(saved, gold, ai):
        results, source = saved, "cached"
    else:
        load_env_file()
        try:
            client = make_client(ai)
        except RuntimeError as error:
            print(f"eval: {error}")
            return False
        results, source = run_eval(gold, allowed, client, ai, paths.prompt_log), "new run"
        save_json(results, paths.eval_results)
    overall = results["overall"]
    passed = overall["accuracy"] is not None and overall["accuracy"] >= config.eval.min_accuracy
    bands = ", ".join(f"{band} {describe(r)}" for band, r in results["by_confidence"].items())
    print(
        f"eval ({source}): {describe(overall)} on {len(gold)} gold books | {bands} | "
        f"{len(results['failed'])} unlabelled | gate >= {config.eval.min_accuracy:.0%} -> "
        f"{'PASS' if passed else 'FAIL'}"
    )
    return passed


# Create the manual review sheet, or score it once the verdict column is filled in.
def review_stage(config: Config, score: bool = False) -> bool:
    paths = config.paths
    if score:
        results = score_review(read_csv_rows(paths.manual_review))
        save_json(results, paths.review_results)
        bands = ", ".join(f"{band} {describe(r)}" for band, r in results["by_confidence"].items())
        print(
            f"review: {describe(results['overall'])} | {bands} | {len(results['pending'])} pending"
        )
        return not results["pending"]
    if paths.manual_review.exists():
        print(
            f"review: {paths.manual_review.name} already exists; fill in `verdict` (Y/N), "
            "then run `catalogue review --score`"
        )
        return True
    sample = review_sample(
        read_csv_rows(paths.clean_csv), config.eval.review_sample, config.eval.seed
    )
    write_csv_rows(review_rows(sample), paths.manual_review, REVIEW_FIELDS)
    counts = ", ".join(
        f"{band} {sum(r['ai_confidence'] == band for r in sample)}/{wanted}"
        for band, wanted in config.eval.review_sample.items()
    )
    print(
        f"review: wrote {len(sample)} books ({counts}) to {paths.manual_review.name}; "
        "fill in `verdict` (Y/N), then run `catalogue review --score`"
    )
    return True


# Save this week's snapshot and flag new, removed and repriced products against last week's.
def monitor_stage(config: Config, today: str | None = None) -> bool:
    paths = config.paths
    today = today or datetime.now(UTC).date().isoformat()
    paths.snapshots_dir.mkdir(parents=True, exist_ok=True)
    snapshot = paths.snapshots_dir / f"{today}.csv"
    shutil.copyfile(paths.clean_csv, snapshot)
    previous = previous_snapshot(paths.snapshots_dir, today)
    if previous is None:
        print(
            f"monitor: saved {snapshot.name} as the first baseline; changes flagged from next run"
        )
        return True
    changes = diff(read_csv_rows(previous), read_csv_rows(snapshot))
    report = paths.changes_dir / f"{today}.csv"
    write_csv_rows(changes, report, CHANGE_FIELDS)
    print(f"monitor: {describe_changes(changes)} vs {previous.stem} -> {report.name}")
    return True


# Demonstrate change detection on an edited copy of this week's data and check the counts.
def demo_stage(config: Config) -> bool:
    paths, demo = config.paths, config.monitor.demo
    current = read_csv_rows(paths.clean_csv)
    last_week = demo_last_week(current, demo)
    write_csv_rows(last_week, paths.demo_dir / "last_week.csv", list(current[0]))
    changes = diff(last_week, current)
    write_csv_rows(changes, paths.demo_dir / "changes.csv", CHANGE_FIELDS)
    expected = {"new": demo.new, "removed": demo.removed, "price_changed": demo.price_changes}
    passed = count_changes(changes) == expected
    print(
        f"demo: {describe_changes(changes)} flagged on an edited copy of the data "
        f"(expected {demo.new}/{demo.removed}/{demo.price_changes}) -> "
        f"{'PASS' if passed else 'FAIL'}"
    )
    return passed


# Print this week's results as Markdown (the weekly GitHub run page shows it to the manager).
def summary_stage(config: Config, today: str | None = None) -> bool:
    paths = config.paths
    today = today or datetime.now(UTC).date().isoformat()
    snapshot = paths.snapshots_dir / f"{today}.csv"
    rows = read_csv_rows(snapshot)
    previous = previous_snapshot(paths.snapshots_dir, today)
    changes_file = paths.changes_dir / f"{today}.csv"
    changes = read_csv_rows(changes_file) if previous and changes_file.exists() else []
    relative = (
        snapshot.relative_to(ROOT) if snapshot.is_relative_to(ROOT) else snapshot
    ).as_posix()
    repo = os.environ.get("GITHUB_REPOSITORY")
    link = f"[{relative}](https://github.com/{repo}/blob/main/{relative})" if repo else relative
    validation = json.loads(paths.validation_report.read_text())
    print(
        summary_markdown(
            today,
            products=len(rows),
            ai_labelled=sum(1 for row in rows if row.get("ai_category")),
            validation=validation,
            previous_date=previous.stem if previous else None,
            changes=changes,
            dataset_link=link,
        ),
        end="",
    )
    return True


# Run every stage in order, stopping at the first one that fails.
def run(config: Config, dev: bool = False) -> bool:
    run_crawl(config, dev)
    return validate_stage(config) and classify_stage(config) and monitor_stage(config)
