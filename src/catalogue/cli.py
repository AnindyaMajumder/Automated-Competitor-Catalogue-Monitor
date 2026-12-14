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
        ("crawl", "crawl books.toscrape.com into data/raw/"),
        ("run", "run the full pipeline end to end"),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--dev", action="store_true", help="cache responses on disk")
    commands.add_parser("validate", help="clean the newest crawl and prove it is complete")
    commands.add_parser("classify", help="label vague-category books with Gemini")
    args = parser.parse_args()
    config = load_config()
    if args.command == "crawl":
        run_crawl(config, args.dev)
        ok = True
    elif args.command == "validate":
        ok = pipeline.validate_stage(config)
    elif args.command == "classify":
        ok = pipeline.classify_stage(config)
    else:
        ok = pipeline.run(config, args.dev)
    sys.exit(0 if ok else 1)
