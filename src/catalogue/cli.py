import argparse
import sys

from catalogue import pipeline
from catalogue.config import load_config
from catalogue.extract.crawl import run_crawl


# Parse command-line arguments, run the requested stage, and exit non-zero on failure.
def main() -> None:
    parser = argparse.ArgumentParser(prog="catalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in [
        ("crawl", "crawl books.toscrape.com into staging/books.jsonl"),
        ("run", "run the full pipeline end to end"),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--dev", action="store_true", help="cache responses on disk")
    commands.add_parser("validate", help="clean the newest crawl and prove it is complete")
    commands.add_parser("classify", help="label vague-category books with Gemini")
    commands.add_parser("eval", help="measure AI accuracy on a blind gold set and gate on it")
    commands.add_parser("monitor", help="snapshot this week and flag changes vs last week")
    commands.add_parser("summary", help="print this week's results as Markdown")
    commands.add_parser("demo", help="demonstrate change flags on an edited copy of the data")
    review_cmd = commands.add_parser("review", help="create the manual review sheet")
    review_cmd.add_argument("--score", action="store_true", help="score the filled-in verdicts")
    args = parser.parse_args()
    config = load_config()
    if args.command == "crawl":
        run_crawl(config, args.dev)
        ok = True
    elif args.command == "validate":
        ok = pipeline.validate_stage(config)
    elif args.command == "classify":
        ok = pipeline.classify_stage(config)
    elif args.command == "eval":
        ok = pipeline.eval_stage(config)
    elif args.command == "monitor":
        ok = pipeline.monitor_stage(config)
    elif args.command == "summary":
        ok = pipeline.summary_stage(config)
    elif args.command == "demo":
        ok = pipeline.demo_stage(config)
    elif args.command == "review":
        ok = pipeline.review_stage(config, args.score)
    else:
        ok = pipeline.run(config, args.dev)
    sys.exit(0 if ok else 1)
