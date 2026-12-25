"""The benchmark is reproducible, scores fairly, and its committed results hold."""

import csv
from pathlib import Path

import pytest

from benchmarks import run
from benchmarks.generate import CASES

RESULTS = Path(__file__).parents[2] / "benchmarks" / "results"
FILES = ["detection.csv", "effects.csv", "latency.csv", "psi_rule.csv", "report.md"]


def table(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def test_small_run_depends_on_the_seed_and_not_on_the_processes(tmp_path: Path) -> None:
    for folder, seed, workers in (("one", 0, 1), ("four", 0, 4), ("other", 1, 4)):
        run.main(
            [
                *("--seed", str(seed), "--trials", "3", "--workers", str(workers)),
                *("--output", str(tmp_path / folder)),
            ]
        )
    one = contents(tmp_path / "one")
    assert sorted(one) == FILES
    assert contents(tmp_path / "four") == one
    other = contents(tmp_path / "other")
    for name in ("detection.csv", "latency.csv", "psi_rule.csv"):  # effects need no random data
        assert other[name] != one[name], name

    rows = table(tmp_path / "one" / "detection.csv")
    scored = {(row["detector"], row["case"]) for row in rows}
    assert {case for detector, case in scored if detector == "robust_zscore"} == {
        "none",
        "outliers",
    }
    assert {row["kind"] for row in rows if row["detector"] == "ks"} == {"number"}
    assert len({case for detector, case in scored if detector == "psi"}) == 10
    assert {row["rows"] for row in rows} == {"50", "100", "200", "500", "1000", "5000"}
    for row in rows:
        outcomes = int(row["alarms"]) + int(row["not_enough_data"]) + int(row["not_compared"])
        assert outcomes <= int(row["trials"]) == 3
        if row["shifted"] == "no":
            assert row["precision"] == row["f1"] == ""


def test_a_detector_that_cannot_compare_is_not_counted_as_quiet() -> None:
    # One outlier in 50 values is already 2%, so with none the robust z-score compares nothing.
    counts = run.detection_cell(0, "none", 50, 20)["robust_zscore"]
    assert counts["not_compared"] > 0


@pytest.mark.parametrize("rows", [50, 100])
def test_committed_psi_cells_can_be_made_again(rows: int) -> None:
    committed = {row["rows"]: row for row in table(RESULTS / "psi_rule.csv")}
    assert committed[str(rows)]["trials"] == "4000"
    assert run.psi_row(0, rows, 4000) == committed[str(rows)]


@pytest.mark.parametrize("case", CASES)
def test_committed_detection_cells_can_be_made_again(case: str) -> None:
    """At 50 rows, with every detector. A new default setting makes the results out of date."""
    committed = [
        r for r in table(RESULTS / "detection.csv") if (r["case"], r["rows"]) == (case, "50")
    ]
    counts = run.detection_cell(0, case, 50, 1000)
    assert {row["detector"] for row in committed} == set(counts)
    for row in committed:
        found = counts[row["detector"]]
        assert row["trials"] == "1000"
        assert int(row["alarms"]) == found["drift"]
        assert int(row["not_enough_data"]) == found["not_enough_data"]
        assert int(row["not_compared"]) == found["not_compared"]


def test_a_committed_latency_cell_can_be_made_again() -> None:
    case = "mean_shift_medium"
    committed = [row for row in table(RESULTS / "latency.csv") if row["case"] == case]
    assert run.latency_rows({case: run.latency_cell(0, case, 500)}, 500) == committed
    assert any(int(row["early_alarm"]) > 0 for row in committed)


def test_committed_false_alarm_rates_are_at_most_two_percent() -> None:
    unshifted = [row for row in table(RESULTS / "detection.csv") if row["shifted"] == "no"]
    # psi and jensen_shannon on both kinds, ks and robust_zscore on numbers, at six sizes.
    assert len(unshifted) == 6 * 6
    too_high = {
        (row["detector"], row["case"], row["rows"]): row["alarm_rate"]
        for row in unshifted
        if int(row["alarms"]) > 0.02 * int(row["trials"])
    }
    assert too_high == {}
