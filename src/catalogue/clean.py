import csv
import json
import re
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

from catalogue.console import progress_bar

RATING_WORDS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
IN_STOCK = re.compile(r"In stock \((\d+) available\)")
INVISIBLE_CHARS = str.maketrans("", "", "\xad\ufeff\u200b")  # soft hyphen, BOM, zero-width space
BOOK_URL = re.compile(r"https://books\.toscrape\.com/catalogue/[^/]+/index\.html")


# The site prints a truncated preview (200+ chars) before the full text; keep only the full text.
def drop_repeated_preview(text: str) -> str:
    start = text.find(text[:50], 200)
    no_space = re.compile(r"\s+")
    preview, full = no_space.sub("", text[:start]), no_space.sub("", text[start:])
    if start > 0 and full.startswith(preview[:150]):
        return text[start:]
    return text


class Book(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    upc: str = Field(min_length=1)
    title: str = Field(min_length=1)
    price: Decimal = Field(gt=0, decimal_places=2)
    rating: int = Field(ge=1, le=5)
    category: str = Field(min_length=1)
    stock: int = Field(ge=0)
    description: str | None = None
    url: str
    scraped_at: AwareDatetime

    # Turn a scraped price like "£51.77" (or mis-encoded "Â£51.77") into an exact Decimal.
    @field_validator("price", mode="before")
    @classmethod
    def parse_price(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        digits = re.sub(r"[^0-9.]", "", value)
        try:
            return Decimal(digits)
        except InvalidOperation:
            raise ValueError(f"unparseable price: {value!r}") from None

    # Map the site's star-rating word ("Three") to an integer, rejecting unknown words.
    @field_validator("rating", mode="before")
    @classmethod
    def parse_rating(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if value not in RATING_WORDS:
            raise ValueError(f"unknown rating word: {value!r}")
        return RATING_WORDS[value]

    # Extract the stock count from availability text; "Out of stock" means zero.
    @field_validator("stock", mode="before")
    @classmethod
    def parse_stock(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if text == "Out of stock":
            return 0
        match = IN_STOCK.fullmatch(text)
        if not match:
            raise ValueError(f"unrecognised availability text: {value!r}")
        return int(match.group(1))

    # Normalise whitespace, drop the "...more" marker and the preview copy; blanks become None.
    @field_validator("description", mode="before")
    @classmethod
    def clean_description(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        visible = value.translate(INVISIBLE_CHARS)
        text = " ".join(visible.split()).removesuffix("...more").strip()
        return drop_repeated_preview(text) or None

    # Ensure the URL is an absolute books.toscrape.com product page.
    @field_validator("url")
    @classmethod
    def check_product_url(cls, value: str) -> str:
        if not BOOK_URL.fullmatch(value):
            raise ValueError(f"not a product URL: {value!r}")
        return value


FIELDS = list(Book.model_fields)


# Parse raw rows into Books, recording the line and reasons for every rejected row.
def parse_rows(rows: Iterable[dict]) -> tuple[list[Book], list[dict]]:
    books, rejected = [], []
    for line, row in enumerate(rows, start=1):
        try:
            books.append(Book(**row))
        except ValidationError as error:
            reasons = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]
            rejected.append({"line": line, "url": row.get("url"), "errors": reasons})
    return books, rejected


# Keep the first copy of each UPC; return dropped-copy count and UPCs whose copies disagree.
def dedupe(books: list[Book]) -> tuple[list[Book], int, list[str]]:
    first: dict[str, Book] = {}
    conflicts = set()
    for book in books:
        kept = first.setdefault(book.upc, book)
        if kept is not book and kept.model_dump(exclude={"scraped_at"}) != book.model_dump(
            exclude={"scraped_at"}
        ):
            conflicts.add(book.upc)
    return list(first.values()), len(books) - len(first), sorted(conflicts)


# Count missing values per field so gaps are reported rather than hidden.
def null_counts(books: list[Book]) -> dict[str, int]:
    return {field: sum(getattr(b, field) is None for b in books) for field in FIELDS}


# Compare the clean dataset with the site's own stated totals to prove nothing is missing.
def completeness_checks(
    books: list[Book], expected: list[dict], rejected: int, conflicts: int
) -> dict[str, dict]:
    site_total = next(e["count"] for e in expected if e["scope"] == "site")
    stated = {e["name"]: e["count"] for e in expected if e["scope"] == "category"}
    scraped = Counter(book.category for book in books)
    mismatches = {
        name: {"stated": stated.get(name, 0), "scraped": scraped.get(name, 0)}
        for name in sorted(stated.keys() | scraped.keys())
        if stated.get(name, 0) != scraped.get(name, 0)
    }
    return {
        "total_matches_site": {
            "stated": site_total,
            "scraped": len(books),
            "passed": len(books) == site_total,
        },
        "categories_match_site": {
            "categories": len(stated),
            "mismatches": mismatches,
            "passed": not mismatches,
        },
        "no_rejected_rows": {"rejected": rejected, "passed": rejected == 0},
        "no_conflicting_duplicates": {"conflicts": conflicts, "passed": conflicts == 0},
    }


# Read a CSV file into a list of row dicts.
def read_csv_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


# Write row dicts to CSV with the given column order.
def write_csv_rows(rows: Iterable[dict], path: Path, fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


# Write books to CSV, sorted for stable diffs, with prices and ratings as plain numbers.
def write_csv(books: list[Book], path: Path) -> None:
    ordered = sorted(books, key=lambda b: (b.category, b.title, b.upc))
    write_csv_rows((book.model_dump(mode="json") for book in ordered), path, FIELDS)


# Validate a raw crawl into the clean CSV plus a JSON report that proves completeness.
def validate(raw_file: Path, expected_file: Path, csv_path: Path, report_path: Path) -> dict:
    with raw_file.open(encoding="utf-8", newline="\n") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    expected = json.loads(expected_file.read_text(encoding="utf-8"))
    books, rejected = parse_rows(progress_bar("validate", len(rows)).iter(rows))
    books, duplicates, conflicts = dedupe(books)
    checks = completeness_checks(books, expected, len(rejected), len(conflicts))
    report = {
        "raw_file": raw_file.name,
        "rows_raw": len(rows),
        "rows_clean": len(books),
        "duplicates_removed": duplicates,
        "conflicting_duplicates": conflicts,
        "rejected": rejected,
        "nulls": null_counts(books),
        "checks": checks,
        "complete": all(check["passed"] for check in checks.values()),
    }
    write_csv(books, csv_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
