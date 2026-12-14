from pathlib import Path

from catalogue.clean import validate
from catalogue.config import Config
from catalogue.extract.crawl import run_crawl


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


# Run every stage in order, stopping at the first one that fails.
def run(config: Config, dev: bool = False) -> bool:
    run_crawl(config, dev)
    return validate_stage(config)
