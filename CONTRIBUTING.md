# Contributing

Bug reports and pull requests are welcome. For a new feature, please open an issue first, so we can agree on it before you spend time on it.

Use synthetic data only, in issues, tests and examples. Never include real customer or company data.

## Set up

You need Python 3.11 or newer and pip 25.1 or newer.

```bash
git clone https://github.com/sadowee/pipefault.git
cd pipefault
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e . --group dev
```

On Windows, use `python` instead of `python3`, and activate with `.venv\Scripts\activate`. If PowerShell refuses to run it, use Command Prompt.

## Spark tests

The Spark tests need the extra and Java 17, 21 or 25. Without them they are skipped, with the reason.

What Snowflake returns for an expression is listed in `tests/unit/snowflake_cases.py`. To compare the list with Snowflake itself, paste the output of this into a worksheet of your own trial account. It needs no data, and lists the expressions that Snowflake disagrees with:

```bash
.venv/bin/python -m tests.unit.snowflake_cases
```

```bash
pip install -e ".[spark]" --group dev
pytest -m spark -rs
```

Spark uses the Java in `JAVA_HOME`. On a Mac, select one with `export JAVA_HOME=$(/usr/libexec/java_home -v 21)`.

## Before you open a pull request

Add a test that fails without your change. Then run what CI runs:

```bash
ruff check . && ruff format --check . && mypy && pytest
```

Commit subjects follow [Conventional Commits](https://www.conventionalcommits.org): `feat:`, `fix:`, `docs:`, `test:` or `chore:`.

The [design](docs/superpowers/specs/2026-12-24-foundation-design.md) explains how the parts fit together. Two rules matter most: a failure, skip or error is never reported as a pass, and the user's input file is never modified.

## Releasing

For maintainers:

1. Set `__version__` in `src/pipefault/__init__.py`, add the version to `CHANGELOG.md`, and merge that.
2. Publish a GitHub release from `main` with the tag `v` plus the version, such as `v0.1.0`. This uploads the package to PyPI.
