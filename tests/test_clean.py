import csv
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from catalogue.clean import (
    Book,
    completeness_checks,
    dedupe,
    null_counts,
    parse_rows,
    validate,
)


# Build a valid raw book dict as the spider would yield it, with optional overrides.
def raw_book(**overrides: object) -> dict:
    book = {
        "upc": "a897fe39b1053632",
        "title": "A Light in the Attic",
        "price": "£51.77",
        "rating": "Three",
        "category": "Poetry",
        "stock": "In stock (22 available)",
        "description": "It's hard to imagine a world without A Light in the Attic.",
        "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
        "scraped_at": datetime(2026, 12, 14, tzinfo=UTC),
    }
    return {**book, **overrides}


# A fully valid raw book normalises every field to its typed value.
def test_valid_book_is_normalised() -> None:
    book = Book(**raw_book())
    assert book.price == Decimal("51.77")
    assert book.rating == 3
    assert book.stock == 22
    assert book.category == "Poetry"


# Price text with currency symbols or encoding artifacts parses to an exact Decimal.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("£51.77", "51.77"), ("Â£10.00", "10.00"), (" £9.5 ", "9.5"), ("53.74", "53.74")],
)
def test_price_parsing(raw: str, expected: str) -> None:
    assert Book(**raw_book(price=raw)).price == Decimal(expected)


# Prices that are empty, zero, negative-looking, or over 2dp are rejected.
@pytest.mark.parametrize("raw", ["£", "", "£0.00", "£1.234", "£1.2.3"])
def test_bad_price_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(price=raw))


# Every rating word maps to its number; unknown words are rejected.
@pytest.mark.parametrize(("word", "stars"), [("One", 1), ("Two", 2), ("Four", 4), ("Five", 5)])
def test_rating_words(word: str, stars: int) -> None:
    assert Book(**raw_book(rating=word)).rating == stars


# A rating word the site has never used fails validation instead of guessing.
@pytest.mark.parametrize("word", ["Zero", "three", "Six", ""])
def test_unknown_rating_rejected(word: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(rating=word))


# Availability text converts to a stock count, with "Out of stock" meaning zero.
@pytest.mark.parametrize(
    ("text", "count"),
    [("In stock (22 available)", 22), ("  In stock (1 available) ", 1), ("Out of stock", 0)],
)
def test_stock_parsing(text: str, count: int) -> None:
    assert Book(**raw_book(stock=text)).stock == count


# Unrecognised availability text is rejected so markup drift surfaces loudly.
@pytest.mark.parametrize("text", ["In stock", "Available", "In stock (many available)"])
def test_bad_stock_rejected(text: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(stock=text))


# Blank or absent descriptions become None while the row is kept.
@pytest.mark.parametrize("value", ["", "   ", None])
def test_blank_description_is_none(value: str | None) -> None:
    assert Book(**raw_book(description=value)).description is None


# Missing required identity fields reject the row.
@pytest.mark.parametrize("field", ["upc", "title", "price"])
def test_missing_required_field_rejected(field: str) -> None:
    data = raw_book()
    del data[field]
    with pytest.raises(ValidationError):
        Book(**data)


# Blank required strings are rejected, not stored as empty values.
@pytest.mark.parametrize("field", ["upc", "title", "category"])
def test_blank_required_string_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(**{field: "  "}))


# Unexpected extra fields are forbidden by the strict model.
def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(tax="£0.00"))


# Only absolute product-page URLs on the allowed site are accepted.
@pytest.mark.parametrize(
    "url",
    [
        "/catalogue/a-light-in-the-attic_1000/index.html",
        "https://example.com/catalogue/x/index.html",
        "https://books.toscrape.com/catalogue/page-2.html",
    ],
)
def test_bad_url_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(url=url))


# A naive timestamp is rejected so every snapshot time is unambiguous UTC-aware.
def test_naive_scraped_at_rejected() -> None:
    with pytest.raises(ValidationError):
        Book(**raw_book(scraped_at=datetime(2026, 12, 14)))


# The site's truncated preview copy is removed, leaving the full description once.
def test_repeated_preview_removed() -> None:
    full = "People think they know me. " * 12 + "They do not."
    preview = full[:250]
    assert Book(**raw_book(description=f"{preview} {full} ...more")).description == full.strip()


# A preview that dropped non-breaking spaces still matches the full text it repeats.
def test_repeated_preview_with_nbsp_removed() -> None:
    full = (
        "An unflinching study of how we look at poverty in America\xa0In this book. " * 5 + "End."
    )
    preview = full.replace("\xa0", "")[:240]
    cleaned = Book(**raw_book(description=f"{preview} {full}")).description
    assert cleaned == " ".join(full.split())


# Invisible characters (soft hyphens, byte-order marks) are removed from descriptions.
def test_invisible_characters_removed() -> None:
    book = Book(**raw_book(description="keeps con\xadfi\xaddences.\ufeffA beautiful book"))
    assert book.description == "keeps confidences.A beautiful book"


# Descriptions without a preview copy, or that merely repeat a phrase, are left unchanged.
@pytest.mark.parametrize(
    "text",
    ["A short blurb.", "Love is patient. Love is kind. " * 12 + "And then the story ends."],
)
def test_description_without_preview_unchanged(text: str) -> None:
    assert Book(**raw_book(description=text)).description == text.strip()


# The site's "...more" truncation marker is removed from descriptions.
def test_more_marker_stripped() -> None:
    book = Book(**raw_book(description="A fine poetry collection. ...more"))
    assert book.description == "A fine poetry collection."


# Build raw rows for distinct books in one category, as the spider would yield them.
def raw_books(count: int, category: str = "Poetry") -> list[dict]:
    return [
        raw_book(
            upc=f"upc{i:03d}",
            title=f"Book {i}",
            category=category,
            url=f"https://books.toscrape.com/catalogue/book-{i}_{i}/index.html",
        )
        for i in range(count)
    ]


# Expected counts in the spider's format: one site total plus per-category counts.
def expected_counts(**categories: int) -> list[dict]:
    total = {"scope": "site", "name": "All products", "count": sum(categories.values())}
    return [total] + [{"scope": "category", "name": n, "count": c} for n, c in categories.items()]


# Invalid rows are rejected with their line number, URL and reasons; valid rows pass.
def test_parse_rows_records_rejections() -> None:
    rows = raw_books(3)
    rows[1]["price"] = "£"
    books, rejected = parse_rows(rows)
    assert len(books) == 2
    assert rejected[0]["line"] == 2
    assert rejected[0]["url"] == rows[1]["url"]
    assert any(reason.startswith("price") for reason in rejected[0]["errors"])


# Identical duplicates collapse silently; duplicates with different data are flagged.
def test_dedupe_counts_and_flags_conflicts() -> None:
    books, _ = parse_rows(raw_books(2) + raw_books(1) + [raw_book(upc="upc001", price="£1.00")])
    unique, dropped, conflicts = dedupe(books)
    assert [b.upc for b in unique] == ["upc000", "upc001"]
    assert dropped == 2
    assert conflicts == ["upc001"]


# Missing descriptions are counted per field instead of being hidden.
def test_null_counts() -> None:
    rows = raw_books(3)
    rows[0]["description"] = None
    books, _ = parse_rows(rows)
    assert null_counts(books)["description"] == 1
    assert null_counts(books)["price"] == 0


# A crawl matching every stated count passes all completeness checks.
def test_completeness_passes_when_counts_match() -> None:
    books, _ = parse_rows(raw_books(2))
    checks = completeness_checks(books, expected_counts(Poetry=2), rejected=0, conflicts=0)
    assert all(check["passed"] for check in checks.values())


# A missing book fails both the site-total and per-category checks, naming the category.
def test_completeness_fails_on_missing_book() -> None:
    books, _ = parse_rows(raw_books(2))
    checks = completeness_checks(books, expected_counts(Poetry=3), rejected=0, conflicts=0)
    assert not checks["total_matches_site"]["passed"]
    assert checks["categories_match_site"]["mismatches"] == {"Poetry": {"stated": 3, "scraped": 2}}


# Rejected rows or conflicting duplicates fail completeness even if totals match.
def test_completeness_fails_on_rejections_and_conflicts() -> None:
    books, _ = parse_rows(raw_books(1))
    checks = completeness_checks(books, expected_counts(Poetry=1), rejected=1, conflicts=1)
    assert not checks["no_rejected_rows"]["passed"]
    assert not checks["no_conflicting_duplicates"]["passed"]


# End to end: raw files in, numeric CSV and a passing report out.
def test_validate_writes_csv_and_report(tmp_path: Path) -> None:
    rows = raw_books(3)
    rows[2]["description"] = "Line\u2028separator and next\x85line inside text."
    for row in rows:
        row["scraped_at"] = row["scraped_at"].isoformat()
    raw = tmp_path / "raw.jsonl"
    lines = (json.dumps(row, ensure_ascii=False) for row in rows)
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps(expected_counts(Poetry=3)))
    csv_path, report_path = tmp_path / "clean" / "catalogue.csv", tmp_path / "report.json"

    report = validate(raw, expected, csv_path, report_path)

    assert report["complete"] is True
    assert json.loads(report_path.read_text())["rows_clean"] == 3
    with csv_path.open() as file:
        first = next(csv.DictReader(file))
    assert first["price"] == "51.77"
    assert first["rating"] == "3"
    assert first["stock"] == "22"
