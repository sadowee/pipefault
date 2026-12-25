"""Run the drift benchmark: ``python -m benchmarks.run``.

Each comparison asks whether one column changed (null hypothesis: the reference and the current
sample come from one source). Only ``Outcome.DRIFT`` is an alarm. "Not enough data" and "not
compared" raise none, and are counted apart so that they are not read as "no drift". Bins,
smoothing and missing values are the detectors' own, at their default settings.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import math
import multiprocessing
import os
import platform
import sys
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import scipy

import pipefault
from benchmarks.effects import true_effects
from benchmarks.generate import CASES, UNCHANGED
from benchmarks.metrics import Confusion, latency, median_latency, wilson
from pipefault.detectors.base import DriftCheck, Outcome, decide
from pipefault.detectors.binning import bin_counts, chance, psi
from pipefault.detectors.jensen_shannon import JensenShannon
from pipefault.detectors.ks import KS
from pipefault.detectors.psi import PSI
from pipefault.detectors.robust_zscore import RobustZScore

SIZES = (50, 100, 200, 500, 1000, 5000)
PSI_SIZES = (50, 100, 200, 500)
SUMMARY_SIZE = 1000
# The PSI table and the latency runs scale with --trials: 4,000 and 500 at the default of 1,000.
PSI_TRIALS_PER_TRIAL = 4
TRIALS_PER_SEQUENCE = 2
BATCH_ROWS = 500
CHANGE_AT = 11
AFTER = 20
FLOOR = 0.0001
DETECTORS: dict[str, DriftCheck] = {
    check.type: check
    for check in (
        check_type(columns=["value"]) for check_type in (PSI, JensenShannon, KS, RobustZScore)
    )
}


def scored(case: str) -> list[str]:
    """The detectors that are fairly scored on a case."""
    names = ["psi", "jensen_shannon"]
    if CASES[case].kind == "number":
        names.append("ks")
    if case in ("none", "outliers"):
        names.append("robust_zscore")
    return names


def generator(seed: int, cell: str) -> np.random.Generator:
    """A cell's own generator, so that neither the order nor the processes change its data."""
    digest = hashlib.sha256(cell.encode()).digest()[:8]
    return np.random.default_rng([seed, int.from_bytes(digest, "big")])


def outcome(detector: str, reference: pl.Series, current: pl.Series) -> Outcome:
    check = DETECTORS[detector]
    return check.compare(reference.to_frame(), current.to_frame(), "value").outcome


def detection_cell(seed: int, case: str, rows: int, trials: int) -> dict[str, Counter[str]]:
    """How often each detector gave each outcome. All of them see the same samples."""
    rng = generator(seed, f"detection/{case}/{rows}")
    unchanged, changed = CASES[UNCHANGED[CASES[case].kind]], CASES[case]
    counts: dict[str, Counter[str]] = {name: Counter() for name in scored(case)}
    for _ in range(trials):
        reference, current = unchanged.draw(rng, rows), changed.draw(rng, rows)
        for name, found in counts.items():
            found[outcome(name, reference, current).value] += 1
    return counts


def psi_row(seed: int, rows: int, trials: int) -> dict[str, str]:
    """How often an unchanged normal column of this many rows a side looks like drift by PSI."""
    rng = generator(seed, f"psi_rule/{rows}")
    draw = CASES["none"].draw
    check = PSI(columns=["value"])
    counts: Counter[str] = Counter()
    estimate = 0.0
    for _ in range(trials):
        bins = bin_counts(draw(rng, rows), draw(rng, rows), check.bins)
        value = psi(bins.reference, bins.current)
        found = decide(value, check.threshold, chance(value, bins)[1], check.alpha)
        counts["added_half"] += value > check.threshold
        counts["floored"] += _floored_psi(bins.reference, bins.current) > check.threshold
        counts["pipefault"] += found == Outcome.DRIFT
        counts["not_enough_data"] += found == Outcome.NOT_ENOUGH_DATA
        estimate += chance(check.threshold, bins)[1]
    row = {"rows": str(rows), "trials": str(trials)}
    for method in ("added_half", "floored", "pipefault"):
        row |= _rate(method, counts[method], trials)
    row["chi_square_estimate"] = f"{estimate / trials:.6f}"
    row["pipefault_not_enough_data"] = str(counts["not_enough_data"])
    return row


def _floored_psi(reference: np.ndarray[Any, Any], current: np.ndarray[Any, Any]) -> float:
    """PSI with empty bins set to a small share. The product adds 0.5 to each bin instead."""
    p, q = (np.maximum(side / side.sum(), FLOOR) for side in (reference, current))
    return float(np.sum((q - p) * np.log(q / p)))


def latency_cell(seed: int, case: str, sequences: int) -> dict[str, list[tuple[int | None, bool]]]:
    """For each sequence: batches to the first alarm, and whether one came before the change."""
    rng = generator(seed, f"latency/{case}")
    unchanged, changed = CASES[UNCHANGED[CASES[case].kind]], CASES[case]
    results: dict[str, list[tuple[int | None, bool]]] = {name: [] for name in scored(case)}
    for _ in range(sequences):
        reference = unchanged.draw(rng, BATCH_ROWS)
        # All drawn first, so that what a detector finds cannot change the data that follows.
        batches = [
            (unchanged if number < CHANGE_AT else changed).draw(rng, BATCH_ROWS)
            for number in range(1, CHANGE_AT + AFTER)
        ]
        for name, found in results.items():
            alarms: list[bool] = []
            for number, batch in enumerate(batches, start=1):
                # After one early alarm, the other batches before the change cannot add anything.
                skip = number < CHANGE_AT and any(alarms)
                alarms.append(not skip and outcome(name, reference, batch) == Outcome.DRIFT)
                if number >= CHANGE_AT and alarms[-1]:
                    break
            found.append(latency(alarms, CHANGE_AT))
    return results


def _rate(name: str, count: int, trials: int) -> dict[str, str]:
    low, high = wilson(count, trials)
    return {
        name: str(count),
        f"{name}_rate": f"{count / trials:.4f}",
        f"{name}_low": f"{low:.4f}",
        f"{name}_high": f"{high:.4f}",
    }


def _score(value: float | None) -> str:
    return "" if value is None else f"{value:.4f}"


def detection_rows(
    counts: dict[tuple[str, int], dict[str, Counter[str]]], trials: int
) -> list[dict[str, str]]:
    rows = []
    for detector in DETECTORS:
        for (case, size), cell in counts.items():
            if detector not in cell:
                continue
            found, kind = cell[detector], CASES[case].kind
            alarms = found[Outcome.DRIFT]
            shifted = case != UNCHANGED[kind]
            row = {"detector": detector, "case": case, "kind": kind}
            row |= {"shifted": "yes" if shifted else "no", "rows": str(size), "trials": str(trials)}
            row |= _rate("alarm", alarms, trials)
            row["alarms"] = row.pop("alarm")
            for why in (Outcome.NOT_ENOUGH_DATA, Outcome.NOT_COMPARED):
                row[why.value] = str(found[why])
                row[f"{why.value}_share"] = f"{found[why] / trials:.4f}"
            row |= {"precision": "", "f1": ""}
            if shifted:
                # One changed and one unchanged comparison in equal numbers, so a mix of 1 to 1.
                false = counts[UNCHANGED[kind], size][detector][Outcome.DRIFT]
                scores = Confusion(alarms, false, trials - false, trials - alarms)
                row |= {"precision": _score(scores.precision), "f1": _score(scores.f1)}
            rows.append(row)
    return rows


def effect_rows(effects: dict[str, dict[str, float]]) -> list[dict[str, str]]:
    return [
        {
            "detector": detector,
            "case": case,
            "threshold": f"{check.threshold:g}",
            "true_effect": f"{cell[detector]:.4f}" if math.isfinite(cell[detector]) else "",
        }
        for detector, check in DETECTORS.items()
        for case, cell in effects.items()
        if detector in scored(case)
    ]


def latency_rows(
    results: dict[str, dict[str, list[tuple[int | None, bool]]]], sequences: int
) -> list[dict[str, str]]:
    rows = []
    for detector in DETECTORS:
        for case, cell in results.items():
            if detector not in cell:
                continue
            first = [found for found, _ in cell[detector]]
            median = median_latency(first)
            row = {"detector": detector, "case": case, "batch_rows": str(BATCH_ROWS)}
            row["sequences"] = str(sequences)
            row["median_batches"] = "" if median is None else f"{median:g}"
            row |= _rate("never_detected", first.count(None), sequences)
            row |= _rate("early_alarm", sum(early for _, early in cell[detector]), sequences)
            rows.append(row)
    return rows


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _markdown(block: str, head: list[str], rows: Iterable[list[str]]) -> list[str]:
    """A table between two marks, so that other documents can copy it exactly."""
    lines = [head, ["---"] * len(head), *rows]
    table = [f"| {' | '.join(line)} |" for line in lines]
    return [f"<!-- benchmark: {block} -->", *table, f"<!-- end benchmark: {block} -->", ""]


def _percent(row: dict[str, str], name: str) -> str:
    rate, low, high = (float(row[f"{name}_{part}"]) * 100 for part in ("rate", "low", "high"))
    return f"{rate:.1f}% ({low:.1f} to {high:.1f})"


def _share(value: str) -> str:
    return f"{float(value):.1%}"


def _tiny(value: str) -> str:
    # Printed as 0.000% it would read as "never".
    return "under 0.001%" if float(value) < 0.00001 else f"{float(value):.3%}"


def effect_table(effects: list[dict[str, str]]) -> list[list[str]]:
    found = {(row["case"], row["detector"]): row["true_effect"] or "no limit" for row in effects}
    limits = ["Threshold", *(f"{check.threshold:g}" for check in DETECTORS.values())]
    cases = dict.fromkeys(case for case, _ in found)
    return [
        limits,
        *([case, *(found.get((case, name), "not scored") for name in DETECTORS)] for case in cases),
    ]


def summary(detection: list[dict[str, str]]) -> list[list[str]]:
    """The alarm rate of every detector on every case, at one size."""
    rates = {
        (row["case"], row["detector"]): _share(row["alarm_rate"])
        for row in detection
        if row["rows"] == str(SUMMARY_SIZE)
    }
    cases = dict.fromkeys(case for case, _ in rates)
    return [
        [case, *(rates.get((case, detector), "not scored") for detector in DETECTORS)]
        for case in cases
    ]


def report(
    seed: int,
    trials: int,
    detection: list[dict[str, str]],
    rule: list[dict[str, str]],
    batches: list[dict[str, str]],
    effects: list[dict[str, str]],
) -> str:
    settings = [
        f"- `{name}`: "
        + ", ".join(
            f"{key} {value}"
            for key, value in check.model_dump().items()
            if key not in ("type", "columns", "blocking")
        )
        for name, check in DETECTORS.items()
    ]
    lines = [
        "# Drift benchmark",
        "",
        "Every number here was produced by `benchmarks/run.py`. Do not edit this file by hand.",
        "",
        "## How to run it again",
        "",
        "```bash",
        f"python -m benchmarks.run --seed {seed} --trials {trials}",
        "```",
        "",
        f"Seed {seed}. pipefault {pipefault.__version__}, Python {platform.python_version()}, "
        f"NumPy {np.__version__}, SciPy {scipy.__version__}, Polars {pl.__version__}.",
        "",
        "The CSV files beside this report hold the same results with counts. A different NumPy "
        "version may draw other random numbers or place bin edges differently, and a different "
        "SciPy version may move a p-value across the limit. Then some counts change.",
        "",
        "## What was measured",
        "",
        "Each comparison is between a fresh reference sample and a fresh current sample of one "
        "column, with the same number of rows on each side. An alarm means the detector said "
        "drift. It says drift only when the difference is above its threshold and the p-value is "
        "below alpha. The detectors ran at their default settings:",
        "",
        *settings,
        "",
        '"Not enough data" means the difference was above the threshold but chance could explain '
        'it. "Not compared" means the detector could not compare at all. Neither raises an alarm, '
        "and neither means that the column is unchanged.",
        "",
        *_markdown(
            "cases",
            ["Case", "Column", "What changes in the current sample"],
            ([case.name, case.kind, case.changed] for case in CASES.values()),
        ),
        "## What was not measured",
        "",
        "- All data is synthetic. No real data was used.",
        "- Numbers have one shape, the normal distribution. No skewed or long-tailed columns.",
        "- Only default thresholds. Other thresholds give other results.",
        "- One column at a time. Checking many columns raises the chance of a false alarm.",
        "- No seasonality, trend, or dependence between rows.",
        "- Running time of the detectors. Latency below is counted in batches.",
        "- `ks` is scored on number cases only. `robust_zscore` is scored only on `outliers` "
        "against `none`.",
        "- `ks` and `robust_zscore` leave missing values out, by design. `psi` and "
        "`jensen_shannon` count them. So `ks` is not expected to see the `missing` case.",
        "",
        "## How large each change is",
        "",
        "The effect of each change as each detector measures it, worked out from the "
        "distributions without sampling. Read this before the alarm rates:",
        "",
        *_markdown(
            "effects", ["Case", *(f"`{name}`" for name in DETECTORS)], effect_table(effects)
        ),
        "- **Above the threshold, the alarm rate tends to 100% as rows grow. Below it, to 0%.** "
        "So more rows can lower an alarm rate.",
        "- **Close to the threshold, the rate depends strongly on the number of rows.** An alarm "
        "is then partly luck, not a sign that the detector suits the change.",
        "- **The rates do not rank the detectors.** They mostly show how the default thresholds "
        "relate to these particular changes.",
        "- **An effect near zero means the detector cannot see that change.** Its alarms, and its "
        "detections under Latency, are then false alarms.",
        '- **"No limit" for `psi`** means the change fills a bin that is empty in the reference. '
        "Only the 0.5 added to every bin keeps PSI finite, so it keeps rising with the rows.",
        "- With few rows, the new category in `new_category` is usually counted together with "
        "other rare ones, so the detectors hardly see it.",
        "",
        "## Detection",
        "",
        f"{trials:,} trials for each case and size. The alarm rate is the false-positive rate "
        "for the unchanged cases (`none`, `none_categories`) and the true-positive rate for the "
        "others. Intervals are 95% Wilson intervals. Precision and F1 assume one changed "
        "comparison for every unchanged one; with fewer changes, precision is lower. "
        '"Undefined" means there were no alarms to judge, and with few alarms both are mostly '
        "noise.",
        "",
        "`jensen_shannon` takes its p-value from the chi-square test of `psi`. With few rows that "
        "test decides for both, so their alarm rates are then the same.",
        "",
        f"Alarm rates with {SUMMARY_SIZE:,} rows a side:",
        "",
        *_markdown("summary", ["Case", *(f"`{name}`" for name in DETECTORS)], summary(detection)),
    ]
    for detector in DETECTORS:
        lines += [f"### {detector}", ""]
        lines += _markdown(
            f"detection {detector}",
            [
                "Case",
                "Rows a side",
                "Alarm rate (95% interval)",
                "Not enough data",
                "Not compared",
                "Precision",
                "F1",
            ],
            (
                [
                    row["case"],
                    row["rows"],
                    _percent(row, "alarm"),
                    _share(row["not_enough_data_share"]),
                    _share(row["not_compared_share"]),
                    *(
                        f"{float(row[key]):.2f}"
                        if row[key]
                        else ("undefined" if row["shifted"] == "yes" else "-")
                        for key in ("precision", "f1")
                    ),
                ]
                for row in detection
                if row["detector"] == detector
            ),
        )
    usual = PSI(columns=["value"])
    lines += [
        "## The usual PSI rule on unchanged data",
        "",
        f"Both sides are drawn from normal(0, 1), so every alarm is false. {rule[0]['trials']} "
        f"trials for each size, {usual.bins} bins at the reference's quantiles, threshold "
        f"{usual.threshold:g}. The first two columns use the threshold alone, with two ways of "
        f"treating empty bins: add 0.5 to every bin, or set an empty bin's share to {FLOOR}. The "
        "estimate is the chi-square approximation that `psi` reports. The last two columns are "
        "pipefault's rule. The 0.2 threshold is a convention; on your data, the number of rows "
        "decides what it means.",
        "",
        *_markdown(
            "psi rule",
            [
                "Rows a side",
                "Above threshold, 0.5 added",
                "Above threshold, floored",
                "Chi-square estimate",
                "pipefault alarms",
                "pipefault not enough data",
            ],
            (
                [
                    row["rows"],
                    _percent(row, "added_half"),
                    _percent(row, "floored"),
                    _tiny(row["chi_square_estimate"]),
                    _percent(row, "pipefault"),
                    f"{int(row['pipefault_not_enough_data']) / int(row['trials']):.1%}",
                ]
                for row in rule
            ),
        ),
        "## Latency",
        "",
        f"Each sequence has one reference of {BATCH_ROWS} rows and batches of {BATCH_ROWS} rows. "
        f"The change starts at batch {CHANGE_AT} and stays for {AFTER} batches. "
        f"{batches[0]['sequences']} sequences for each case. A latency of 1 means the first "
        "changed batch raised an alarm. The median is over all sequences, with a sequence that "
        "never detected counted as later than any other. The last column is the share of "
        f"sequences with at least one false alarm in the {CHANGE_AT - 1} batches before the "
        "change.",
        "",
    ]
    lines += _markdown(
        "latency",
        ["Detector", "Case", "Median batches", "Never detected", "Alarm before the change"],
        (
            [
                row["detector"],
                row["case"],
                row["median_batches"] or f"more than {AFTER}",
                _percent(row, "never_detected"),
                _percent(row, "early_alarm"),
            ]
            for row in batches
        ),
    )
    return "\n".join(lines)


def run(seed: int, trials: int, output: Path, workers: int) -> None:
    sequences = max(1, trials // TRIALS_PER_SEQUENCE)
    cells = [(case, size) for size in SIZES for case in CASES]
    changed = [name for name, case in CASES.items() if name != UNCHANGED[case.kind]]
    # One thread for each process, or every process would start one per core.
    os.environ.setdefault("POLARS_MAX_THREADS", "1")
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(workers, mp_context=spawn) as pool:
        # The large cells first, so that no process is left to finish one alone.
        counted = {
            (case, size): pool.submit(detection_cell, seed, case, size, trials)
            for case, size in reversed(cells)
        }
        timed = {case: pool.submit(latency_cell, seed, case, sequences) for case in changed}
        ruled = [
            pool.submit(psi_row, seed, size, trials * PSI_TRIALS_PER_TRIAL) for size in PSI_SIZES
        ]
        detection = detection_rows({cell: counted[cell].result() for cell in cells}, trials)
        batches = latency_rows({case: timed[case].result() for case in changed}, sequences)
        rule = [future.result() for future in ruled]
    effects = effect_rows({case: true_effects(CASES[case]) for case in changed})
    output.mkdir(parents=True, exist_ok=True)
    _write(output / "detection.csv", detection)
    _write(output / "psi_rule.csv", rule)
    _write(output / "latency.csv", batches)
    _write(output / "effects.csv", effects)
    text = report(seed, trials, detection, rule, batches, effects)
    (output / "report.md").write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.run", description=__doc__)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--trials", type=int, default=1000)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/results"))
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    if args.trials < 1 or args.workers < 1 or args.seed < 0:
        parser.error("--trials and --workers must be at least 1, and --seed at least 0")
    run(args.seed, args.trials, args.output, args.workers)
    sys.stdout.write(f"Wrote the results to {args.output}\n")


if __name__ == "__main__":
    main()
