import argparse

from catalogue.config import load_config
from catalogue.extract.crawl import run_crawl


# Parse command-line arguments and dispatch to the requested pipeline stage.
def main() -> None:
    parser = argparse.ArgumentParser(prog="catalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    crawl_cmd = commands.add_parser("crawl", help="crawl books.toscrape.com into data/raw/")
    crawl_cmd.add_argument("--dev", action="store_true", help="cache responses on disk")
    args = parser.parse_args()
    config = load_config()
    if args.command == "crawl":
        run_crawl(config, args.dev)
