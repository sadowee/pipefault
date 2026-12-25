"""How the runner compares, counts and scores. Expected values are worked out by hand."""

import math
from collections import Counter

import numpy as np
import pytest

from benchmarks import run
from pipefault.detectors.base import Outcome


def test_a_changed_sample_is_compared_with_an_unchanged_reference() -> None:
    # If both samples had 10% nulls, there would be nothing to find.
    assert run.detection_cell(0, "missing", 1000, 5)["psi"] == {"drift": 5}


def test_scores_combine_the_changed_case_with_the_unchanged_one() -> None:
    counts = {
        ("none", 50): {"ks": Counter({"drift": 2, "no_drift": 5, "not_enough_data": 3})},
        ("missing", 50): {"ks": Counter({"drift": 6, "no_drift": 1, "not_compared": 3})},
    }

    unchanged, changed = run.detection_rows(counts, trials=10)

    assert (unchanged["alarms"], unchanged["alarm_rate"]) == ("2", "0.2000")
    assert (unchanged["precision"], unchanged["f1"]) == ("", "")
    assert (changed["alarms"], changed["not_enough_data"], changed["not_compared"]) == (
        "6",
        "0",
        "3",
    )
    # Precision 6 / (6 + 2), and F1 2 * 6 / (2 * 6 + 2 + 4).
    assert (changed["precision"], changed["f1"]) == ("0.7500", "0.6667")


def test_empty_bins_are_floored() -> None:
    # Shares 0.5, 0.5 against 1, 0, with the 0 raised to 0.0001.
    expected = 0.5 * math.log(2) + (0.0001 - 0.5) * math.log(0.0001 / 0.5)

    found = run._floored_psi(np.array([50, 50]), np.array([100, 0]))

    assert found == pytest.approx(expected)


def test_the_change_starts_at_batch_eleven() -> None:
    # 10% nulls in 500 rows are found at once, and nothing is found before them.
    assert run.latency_cell(0, "missing", 5)["psi"] == [(1, False)] * 5


def test_an_early_alarm_does_not_stop_the_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "outcome", lambda *_: Outcome.DRIFT)

    assert run.latency_cell(0, "missing", 2)["psi"] == [(1, True)] * 2


def test_latency_rows_count_every_sequence() -> None:
    found: list[tuple[int | None, bool]] = [(1, False), (4, True), (None, False), (2, False)]

    (row,) = run.latency_rows({"missing": {"psi": found}}, sequences=4)

    assert row["median_batches"] == "3"
    assert (row["never_detected"], row["never_detected_rate"]) == ("1", "0.2500")
    assert (row["early_alarm"], row["early_alarm_rate"]) == ("1", "0.2500")


def test_the_summary_has_a_row_per_case_and_a_column_per_detector() -> None:
    unchanged, changed = Counter({"drift": 0, "no_drift": 10}), Counter({"drift": 5})
    counts = {
        ("none", 1000): {"psi": unchanged, "ks": unchanged},
        ("missing", 1000): {"psi": changed, "ks": unchanged},
        ("none", 50): {"psi": changed, "ks": changed},
        ("missing", 50): {"psi": unchanged, "ks": changed},
    }

    assert run.summary(run.detection_rows(counts, trials=10)) == [
        ["none", "0.0%", "not scored", "0.0%", "not scored"],
        ["missing", "50.0%", "not scored", "0.0%", "not scored"],
    ]


def test_effects_are_shown_beside_the_threshold() -> None:
    rows = run.effect_rows(
        {"missing": {"psi": math.inf, "jensen_shannon": 0.05, "ks": 0.09948, "robust_zscore": 0.0}}
    )

    assert [(row["detector"], row["threshold"], row["true_effect"]) for row in rows] == [
        ("psi", "0.2", ""),
        ("jensen_shannon", "0.04", "0.0500"),
        ("ks", "0.1", "0.0995"),
    ]
