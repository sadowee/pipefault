# Drift checks

A drift check compares a column of your input with the same column in a **reference**: data from a period you trust. It answers a different question from the other checks. They ask whether your pipeline's *output* keeps its contract; a drift check asks whether the *input* still looks like the data the pipeline was built for.

See also [configuration and checks](configuration.md) and [scenarios](scenarios.md).

## Setting it up

```yaml
drift:
  reference: data/orders-march.parquet
  checks:
    - type: ks
      columns: [amount]
    - type: psi
      columns: [amount, status]
    - type: robust_zscore
      columns: [amount]
      blocking: true
```

The reference is a `.parquet` or `.csv` file with the same column names. A relative path starts from the config file's folder. It is never modified. Do not use the input itself: that compares nothing, and is reported as skipped.

Each column gets its own result, named like `ks(amount)`. pipefault compares twice:

- **The clean input against the reference.** This can affect the run.
- **Each faulted input against the reference.** The report says which detectors noticed the fault. This never affects the run. It shows what your monitoring would and would not catch.

## How a check decides

A check reports drift only if both are true:

1. **The difference is large enough to matter:** the measure is above `threshold`.
2. **Chance is an unlikely explanation:** with no real change, a difference this large would appear in fewer than `alpha` of samples.

With many rows, tiny and harmless differences pass the second test. With few rows, large ones appear by chance. That is why it takes both.

| Outcome | Shown as | Exit code |
|---|---|---|
| Both true | `warning`, or `failed` with `blocking: true` | 0, or 1 if it blocks |
| Large, but chance could explain it | `skipped (not enough data)` | 0 |
| Not above the threshold | `passed` | 0 |
| The columns cannot be compared | `skipped (not compared)`, with the reason | 0 |
| The detector itself failed | `error` | 4 |

`passed` means that no difference above the threshold was found. It does not prove that nothing changed.

## Settings every drift check has

| Setting | Default | Meaning |
|---|---|---|
| `type` | required | The detector, one of the headings below |
| `columns` | required | One or more column names, each once |
| `threshold` | depends on the detector | The smallest difference that matters to you, above 0 |
| `alpha` | 0.01 | How often chance alone may look like drift, for one column |
| `blocking` | `false` | `true` makes drift fail the run |

The same detector may check a column only once. Column names must exist in the reference and in the input, with the same kind of values: numbers, text or true/false. Dates and nested types are not supported. All of this is checked before anything runs.

## Choosing a detector

| Question | Detector | Columns |
|---|---|---|
| Have the numbers moved or spread out? | [`ks`](#ks) | numbers |
| Have the shares of categories, ranges or missing values changed? | [`psi`](#psi) or [`jensen_shannon`](#jensen_shannon) | numbers, text, true/false |
| Are there more extreme values than before? | [`robust_zscore`](#robust_zscore) | numbers |

`ks` and `robust_zscore` ignore missing values (null, NaN and infinity). To notice a rise in those, use `psi` or `jensen_shannon`.

## `ks`

The two-sample Kolmogorov-Smirnov test. D is the largest gap between the two cumulative distributions: 0 means equal, 1 means no overlap. A D of 0.1 means that for some value, the share of rows at or below it differs by 10 percentage points.

| Setting | Default | Limits |
|---|---|---|
| `threshold` | 0.1 | Above 0, below 1 |

```yaml
- type: ks
  columns: [amount]
  threshold: 0.15
```

The chance test assumes that both datasets come from the same distribution. The p-value is exact when the larger side has up to 1,000 values, and a large-sample approximation above that. It assumes that no two values are equal. Many repeated values, as in ratings or rounded prices, can hide drift; `psi` suits those better.

## `psi`

The population stability index. Rows are counted in bins, and PSI adds up how far the shares have moved. It is 0 when they are equal and has no upper limit.

| Setting | Default | Limits |
|---|---|---|
| `threshold` | 0.2 | Above 0 |
| `bins` | 10 | 2 to 100 |

```yaml
- type: psi
  columns: [amount, status]
  threshold: 0.25
  bins: 5
```

How the bins are made:

- **Numbers** are cut at the reference's quantiles. A number common enough to fill a bin gets its own.
- **Text, true/false, and numbers with at most `bins` distinct values** get a bin per value.
- **Rare categories** are counted together in one bin: those expected fewer than 5 times in the smaller dataset.
- **Missing values** get a bin of their own.

0.5 is added to every bin, so that an empty one does not make PSI infinite.

**The usual rule, "above 0.2 is drift", does not hold on small data.** Chance alone often passes it. pipefault therefore also asks whether chance explains the result, and says how often chance passes your threshold when that is more than 1% of samples.

**IDs:** a text column where nearly every value is different has no shares to compare. It is skipped, unless its share of missing values has clearly changed. A numeric ID is binned like any other number, so IDs that keep counting up look like drift. Do not check those.

Fewer than 5 rows on either side are not compared.

The chance test assumes that both datasets have the same share of rows in every bin. If so, PSI divided by (1/n + 1/m), for n and m rows, roughly follows a chi-square distribution.

## `jensen_shannon`

The Jensen-Shannon divergence of the same bins, in bits: 0 means equal shares, 1 means no overlap. It is the divergence, not its square root, which some libraries call the distance.

| Setting | Default | Limits |
|---|---|---|
| `threshold` | 0.04 | Above 0, below 1 |
| `bins` | 10 | 2 to 100 |

```yaml
- type: jensen_shannon
  columns: [status]
  threshold: 0.02
```

Nothing is added to the bins for the divergence itself. The chance test is the one from `psi`, on the same bins, so the two mostly differ in scale. The advantage of this one is that it has an upper limit. You rarely need both.

## `robust_zscore`

Counts outliers, and reports how much their share of rows has risen. A value is an outlier if its robust Z-score is above `cutoff`: its distance from the reference's median, divided by a spread that a few extreme values cannot distort.

| Setting | Default | Limits |
|---|---|---|
| `threshold` | 0.01 | Above 0, below 1. The rise in the share: 0.01 is one percentage point |
| `cutoff` | 3.5 | Above 0 |

```yaml
- type: robust_zscore
  columns: [amount]
  threshold: 0.02
  blocking: true
```

The chance test is Fisher's exact test, and assumes that both datasets have the same share of outliers. Only a rise counts; fewer outliers are never drift. It is not compared when about half or more of the reference's values are the same, because that leaves no spread to measure. The same goes for an input with no outliers and too few rows to show a rise as small as `threshold`.

It looks at extreme values only. If every value moves a little, use `ks`.

## Checking many columns

Every comparison may raise a false alarm. With 50 columns that have not changed and `alpha: 0.01`, the risk of at least one false alarm in a run is up to 40% (1 - 0.99^50). The threshold lowers it, but not by much on small data.

To keep the chance of any false alarm in a run at about 1%, divide 0.01 by the number of comparisons. A comparison is one detector on one column:

```yaml
- type: ks
  columns: [amount, quantity, discount, weight, distance]
  alpha: 0.002        # 0.01 / 5
```

The price is that small real changes need more rows to show. It is often better to check fewer columns: the ones your pipeline depends on. Keep `blocking: true` for the few where drift must stop the run.

## Reading the results

- **"Not noticed" is not always a miss.** A detector on `amount` has nothing to notice when a fault changes `status`, or only shuffles the rows.
- **"No answer"** means that there is no telling: the fault removed the column or changed its type, the clean input already drifts, there is too little data, or the detector could not compare the column or could not run.
- **A pass depends on your threshold.** Look at the measured value too.
- **The tests assume independent rows.** Many rows from one customer or one day look like more evidence than they are, which causes false alarms.
- **The report holds no data values:** only counts, column names, your settings and the statistics.

## Choosing a threshold

The defaults are starting points. 0.2 for PSI is a widespread convention, not a law, and 0.04 for the Jensen-Shannon divergence was picked to be roughly as strict. To find your own:

1. Take two periods you trust, one as the reference and one as the input.
2. Run the checks and read the measured values. That is how much your data moves when nothing is wrong.
3. Set the threshold above that, and below the smallest change that would hurt you.

**More rows do not find a difference that is below the threshold.** They only remove doubt about differences above it.

## How well the detectors work

A [benchmark](../benchmarks/results/report.md) measures them on synthetic data with known changes and default settings. The report describes each case.

Start with how large each change really is, as each detector measures it:

<!-- benchmark: effects -->
| Case | `psi` | `jensen_shannon` | `ks` | `robust_zscore` |
| --- | --- | --- | --- | --- |
| Threshold | 0.2 | 0.04 | 0.1 | 0.01 |
| mean_shift_small | 0.0598 | 0.0107 | 0.0995 | not scored |
| mean_shift_medium | 0.2377 | 0.0419 | 0.1974 | not scored |
| variance_shift | 0.1935 | 0.0344 | 0.0968 | not scored |
| outliers | 0.0060 | 0.0011 | 0.0250 | 0.0500 |
| missing | no limit | 0.0519 | 0.0000 | not scored |
| new_category | no limit | 0.0255 | not scored | not scored |
| imbalance | 0.0979 | 0.0176 | not scored | not scored |
| missing_categories | no limit | 0.0519 | not scored | not scored |
<!-- end benchmark: effects -->

With enough rows, changes above the threshold are found and changes below it are not. Close to the threshold, either can happen. "No limit" means that PSI keeps rising with the number of rows, because the change fills a bin that is empty in the reference.

This is how often each detector reported drift with 1,000 rows a side, in 1,000 trials per case. The report has the 95% intervals. For `none` and `none_categories` nothing changed, so every alarm is false:

<!-- benchmark: summary -->
| Case | `psi` | `jensen_shannon` | `ks` | `robust_zscore` |
| --- | --- | --- | --- | --- |
| none | 0.0% | 0.0% | 0.0% | 0.0% |
| mean_shift_small | 0.0% | 0.0% | 79.1% | not scored |
| mean_shift_medium | 88.5% | 74.2% | 100.0% | not scored |
| variance_shift | 57.3% | 34.6% | 90.6% | not scored |
| outliers | 0.0% | 0.0% | 0.0% | 100.0% |
| missing | 100.0% | 99.9% | 0.0% | not scored |
| none_categories | 0.0% | 0.0% | not scored | not scored |
| new_category | 86.1% | 0.0% | not scored | not scored |
| imbalance | 0.1% | 0.0% | not scored | not scored |
| missing_categories | 100.0% | 99.3% | not scored | not scored |
<!-- end benchmark: summary -->

How to read the two together:

- **These rates do not rank the detectors.** They mostly show how the default thresholds relate to these changes. `ks` reports `mean_shift_small` often, but only because the change is just below its threshold and chance lifts it over. With many more rows, the rate falls.
- **Each detector is blind to something.** `ks` leaves out missing values and hardly reacts to a few outliers. `psi` and `jensen_shannon` hardly react to outliers either. `robust_zscore` looks at nothing else.
- **A small new category is easy to miss.** For `jensen_shannon` it is below the default threshold. `psi` finds it reliably only with many rows. On small data the new category is counted together with other rare ones, and after that PSI needs more rows to rise above the threshold. If new categories matter, check them with `allowed_values`, or lower the threshold.
- **With 50 rows a side, most changes are missed.** Collect more rows before you rely on a drift check.

The usual PSI rule looks only at the threshold. Nothing changed in this data, so every alarm is false:

<!-- benchmark: psi rule -->
| Rows a side | Above threshold, 0.5 added | Above threshold, floored | Chi-square estimate | pipefault alarms | pipefault not enough data |
| --- | --- | --- | --- | --- | --- |
| 50 | 74.3% (72.9 to 75.6) | 85.3% (84.2 to 86.4) | 83.431% | 0.4% (0.3 to 0.7) | 73.8% |
| 100 | 29.5% (28.1 to 30.9) | 38.4% (36.9 to 39.9) | 35.048% | 0.9% (0.6 to 1.2) | 28.6% |
| 200 | 1.6% (1.2 to 2.0) | 2.1% (1.7 to 2.6) | 1.791% | 0.8% (0.6 to 1.2) | 0.8% |
| 500 | 0.0% (0.0 to 0.1) | 0.0% (0.0 to 0.1) | under 0.001% | 0.0% (0.0 to 0.1) | 0.0% |
<!-- end benchmark: psi rule -->

Ranges in brackets are 95% intervals from 4,000 trials per size. "0.5 added" and "floored" are two common ways to treat empty bins: add 0.5 to every bin, or set an empty bin's share to 0.0001. "Chi-square estimate" is how often pipefault expects chance to pass the threshold. The last two columns are what pipefault does with the same data.

**What the benchmark does not show:** how the detectors do on your data. It uses normally distributed numbers and one set of categories, one column at a time, with independent rows. Your thresholds and row counts matter more than these figures.

To run it again, from a clone of the repository with the package installed:

```bash
python -m benchmarks.run --seed 0 --trials 1000
```
