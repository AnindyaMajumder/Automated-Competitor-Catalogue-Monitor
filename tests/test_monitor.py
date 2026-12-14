from pathlib import Path

from test_pipeline import clean_row, tmp_config

from catalogue.clean import FIELDS, read_csv_rows, write_csv_rows
from catalogue.config import DemoConfig
from catalogue.monitor import (
    count_changes,
    demo_last_week,
    describe_changes,
    diff,
    previous_snapshot,
)
from catalogue.pipeline import demo_stage, monitor_stage


# A catalogue row with a given UPC and price.
def row(upc: str, price: str) -> dict:
    return {**clean_row(upc, f"Book {upc}", "Poetry", "d"), "price": price}


# New, removed and repriced products are each flagged once; unchanged products are ignored.
def test_diff_flags_each_change_type() -> None:
    previous = [row("a", "10.00"), row("b", "20.00"), row("gone", "5.00")]
    current = [row("a", "10.00"), row("b", "25.00"), row("fresh", "7.50")]
    changes = {c["upc"]: c for c in diff(previous, current)}
    assert set(changes) == {"b", "gone", "fresh"}
    assert changes["fresh"]["change_type"] == "new" and changes["fresh"]["new_price"] == "7.50"
    assert changes["fresh"]["old_price"] == ""
    assert changes["gone"]["change_type"] == "removed" and changes["gone"]["old_price"] == "5.00"
    repriced = changes["b"]
    assert repriced["change_type"] == "price_changed"
    assert (repriced["old_price"], repriced["new_price"]) == ("20.00", "25.00")
    assert (repriced["change_gbp"], repriced["change_pct"]) == ("5.00", "25.0")


# Prices compare as exact decimals, so formatting differences are not price changes.
def test_diff_ignores_price_formatting() -> None:
    assert diff([row("a", "10.10")], [row("a", "10.1")]) == []


# A price drop gives a negative delta and percentage.
def test_price_drop_is_negative() -> None:
    [change] = diff([row("a", "40.00")], [row("a", "30.00")])
    assert (change["change_gbp"], change["change_pct"]) == ("-10.00", "-25.0")


# The AI-improved category is reported when available.
def test_change_uses_final_category() -> None:
    current = [{**row("a", "1.00"), "category": "Default", "category_final": "Horror"}]
    assert diff([], current)[0]["category_final"] == "Horror"


# Counts and the console summary always cover all three change types.
def test_count_and_describe() -> None:
    changes = diff([row("a", "1.00")], [row("b", "1.00")])
    assert count_changes(changes) == {"new": 1, "removed": 1, "price_changed": 0}
    assert describe_changes(changes) == "1 new, 1 removed, 0 price changes"


# The comparison baseline is the newest snapshot strictly older than today.
def test_previous_snapshot(tmp_path: Path) -> None:
    for name in ["2026-11-30.csv", "2026-12-07.csv", "2026-12-14.csv", "notes.csv"]:
        (tmp_path / name).touch()
    assert previous_snapshot(tmp_path, "2026-12-14") == tmp_path / "2026-12-07.csv"
    assert previous_snapshot(tmp_path, "2026-11-30") is None


# First run saves a baseline only; next week's run writes a dated change report.
def test_monitor_stage_baseline_then_changes(tmp_path: Path, capsys) -> None:
    config = tmp_config(tmp_path)
    write_csv_rows([row("a", "10.00"), row("b", "20.00")], config.paths.clean_csv, FIELDS)
    assert monitor_stage(config, today="2026-12-07") is True
    assert "first baseline" in capsys.readouterr().out
    assert not config.paths.changes_dir.exists()

    write_csv_rows([row("a", "12.00"), row("c", "30.00")], config.paths.clean_csv, FIELDS)
    assert monitor_stage(config, today="2026-12-14") is True
    assert "1 new, 1 removed, 1 price changes vs 2026-12-07" in capsys.readouterr().out
    report = read_csv_rows(config.paths.changes_dir / "2026-12-14.csv")
    assert {(c["change_type"], c["upc"]) for c in report} == {
        ("new", "c"),
        ("removed", "b"),
        ("price_changed", "a"),
    }
    assert (config.paths.snapshots_dir / "2026-12-14.csv").exists()


# Re-running on the same day compares against last week, never against itself.
def test_monitor_stage_same_day_rerun(tmp_path: Path, capsys) -> None:
    config = tmp_config(tmp_path)
    write_csv_rows([row("a", "10.00")], config.paths.clean_csv, FIELDS)
    monitor_stage(config, today="2026-12-07")
    write_csv_rows([row("a", "11.00")], config.paths.clean_csv, FIELDS)
    monitor_stage(config, today="2026-12-14")
    monitor_stage(config, today="2026-12-14")
    assert capsys.readouterr().out.count("1 price changes vs 2026-12-07") == 2


DEMO = DemoConfig(seed=7, new=3, removed=2, price_changes=5)


# The edited copy produces exactly the configured 3 new / 2 removed / 5 price changes.
def test_demo_copy_yields_exact_counts() -> None:
    current = [row(f"u{i:02d}", f"{10 + i}.00") for i in range(30)]
    changes = diff(demo_last_week(current, DEMO), current)
    assert count_changes(changes) == {"new": 3, "removed": 2, "price_changed": 5}
    assert all(c["upc"].startswith("demo-") for c in changes if c["change_type"] == "removed")


# The demo is reproducible and never modifies the real rows it copies.
def test_demo_is_seeded_and_leaves_input_untouched() -> None:
    current = [row(f"u{i:02d}", f"{10 + i}.00") for i in range(30)]
    original = [dict(r) for r in current]
    assert demo_last_week(current, DEMO) == demo_last_week(list(reversed(current)), DEMO)
    assert current == original


# The demo stage writes the edited copy and its change report, and passes on exact counts.
def test_demo_stage(tmp_path: Path, capsys) -> None:
    config = tmp_config(tmp_path)
    write_csv_rows([row(f"u{i:02d}", "15.00") for i in range(20)], config.paths.clean_csv, FIELDS)
    assert demo_stage(config) is True
    assert "3 new, 2 removed, 5 price changes" in capsys.readouterr().out
    assert len(read_csv_rows(config.paths.demo_dir / "last_week.csv")) == 20 - 3 + 2
    assert len(read_csv_rows(config.paths.demo_dir / "changes.csv")) == 10
