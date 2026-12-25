# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0, a minor version may change the configuration format or the report format.

## 0.1.0 (2026-12-25)

The first release.

- Thirteen faults: repeated, missing, late and unordered data, schema changes, and changed values. The same input, config, seed and versions inject the same faults.
- Eight checks on the output, including a comparison with the result from clean input.
- Four drift detectors for the input, which report "not enough data" when a large difference could be chance.
- `pipefault run`, `pipefault init` and `pipefault demo`, with an exit code for each kind of result.
- Console, JSON and Markdown reports that leave out data values, and a summary in GitHub Actions.
- `pipefault.testing.check_suite` for pytest.
- A reproducible benchmark of the drift detectors, in the repository.

Works with Polars dataframes on Python 3.11 and newer.
