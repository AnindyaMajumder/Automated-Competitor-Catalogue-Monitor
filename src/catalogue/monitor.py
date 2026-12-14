import random
from collections import Counter
from decimal import Decimal
from pathlib import Path

from catalogue.config import DemoConfig

PRICE_FACTORS = [Decimal("0.80"), Decimal("0.90"), Decimal("1.10"), Decimal("1.25")]

CHANGE_TYPES = ["new", "removed", "price_changed"]
CHANGE_FIELDS = [
    "change_type",
    "upc",
    "title",
    "category_final",
    "old_price",
    "new_price",
    "change_gbp",
    "change_pct",
    "url",
]


# Build one change record; prices and the price delta are filled only where they exist.
def change_record(kind: str, old: dict | None, new: dict | None) -> dict:
    row = new or old
    old_price = Decimal(old["price"]) if old else None
    new_price = Decimal(new["price"]) if new else None
    delta = new_price - old_price if old_price is not None and new_price is not None else None
    return {
        "change_type": kind,
        "upc": row["upc"],
        "title": row["title"],
        "category_final": row.get("category_final") or row["category"],
        "old_price": "" if old_price is None else str(old_price),
        "new_price": "" if new_price is None else str(new_price),
        "change_gbp": "" if delta is None else str(delta),
        "change_pct": "" if delta is None else f"{delta / old_price * 100:.1f}",
        "url": row["url"],
    }


# Compare two weekly datasets by UPC and list new, removed and repriced products.
def diff(previous: list[dict], current: list[dict]) -> list[dict]:
    before = {row["upc"]: row for row in previous}
    after = {row["upc"]: row for row in current}
    changes = [
        change_record("new", None, after[upc]) for upc in sorted(after.keys() - before.keys())
    ]
    changes += [
        change_record("removed", before[upc], None) for upc in sorted(before.keys() - after.keys())
    ]
    changes += [
        change_record("price_changed", before[upc], after[upc])
        for upc in sorted(after.keys() & before.keys())
        if Decimal(before[upc]["price"]) != Decimal(after[upc]["price"])
    ]
    return changes


# Count changes per type, always listing all three types.
def count_changes(changes: list[dict]) -> dict[str, int]:
    counts = Counter(change["change_type"] for change in changes)
    return {kind: counts.get(kind, 0) for kind in CHANGE_TYPES}


# Describe change counts as "3 new, 2 removed, 5 price changes".
def describe_changes(changes: list[dict]) -> str:
    counts = count_changes(changes)
    return (
        f"{counts['new']} new, {counts['removed']} removed, {counts['price_changed']} price changes"
    )


# Find the newest dated snapshot strictly older than `today` (None on the first run).
def previous_snapshot(snapshots_dir: Path, today: str) -> Path | None:
    older = [path for path in sorted(snapshots_dir.glob("????-??-??.csv")) if path.stem < today]
    return older[-1] if older else None


# A clearly labelled fake product that existed only in the demo's "last week" copy.
def fake_product(template: dict, number: int) -> dict:
    fake = {
        "upc": f"demo-removed-{number}",
        "title": f"[DEMO] Discontinued title {number}",
        "price": "12.99",
        "category": "Default",
        "category_final": "Default",
        "url": f"https://books.toscrape.com/catalogue/demo-removed-{number}_0/index.html",
    }
    return {field: fake.get(field, "") for field in template}


# Edit a copy of this week's rows into a fake "last week": drop rows, add fakes, change prices.
def demo_last_week(rows: list[dict], demo: DemoConfig) -> list[dict]:
    rng = random.Random(demo.seed)
    ordered = sorted(rows, key=lambda r: r["upc"])
    picked = rng.sample(ordered, demo.new + demo.price_changes)
    dropped = {row["upc"] for row in picked[: demo.new]}
    repriced = {row["upc"] for row in picked[demo.new :]}
    last_week = []
    for row in ordered:
        if row["upc"] in dropped:
            continue
        if row["upc"] in repriced:
            old_price = Decimal(row["price"]) * rng.choice(PRICE_FACTORS)
            row = {**row, "price": str(old_price.quantize(Decimal("0.01")))}
        last_week.append(row)
    return last_week + [fake_product(ordered[0], n) for n in range(1, demo.removed + 1)]
