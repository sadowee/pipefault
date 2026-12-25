"""Run a suite as a pytest test. It uses the same runner as ``pipefault run``."""

from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from pipefault.config import load_config
from pipefault.models import EXIT_CODES, Status, SuiteReport, SuiteStatus
from pipefault.reporting import render_console, render_failure
from pipefault.runner import run_suite


class PipefaultWarning(UserWarning):
    """A suite passed, but a non-blocking check failed or something was not checked."""


def check_suite(
    config: str | Path = "pipefault.yaml", *, include_error_messages: bool = False
) -> SuiteReport:
    """Fail the current test unless ``pipefault run`` would succeed.

    Skips the test if the suite checked nothing. Writes no report files.

    Your code is imported afresh for every call, as ``pipefault run`` would, unless it is
    installed in site-packages. So a change the test made to one of your modules has no effect,
    and code that cannot be imported twice in one process fails the test. A stub the test put in
    ``sys.modules`` is still used. Warnings your code raises are shown, but are never errors.

    This imports and runs the Python function named in the config, so use it only with
    code you trust.
    """
    __tracebackhide__ = True
    failure = None
    try:
        with warnings.catch_warnings():
            # pytest may turn a warning into an error, which would pass for a rejection.
            warnings.resetwarnings()
            report = run_suite(
                load_config(Path(config)), include_error_messages=include_error_messages
            )
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        failure = render_failure(error, include_error_messages=include_error_messages)
    if failure is not None:  # outside the handler, so pytest does not print the error itself
        pytest.fail(failure, pytrace=False)

    text = render_console(report)
    if EXIT_CODES[report.status]:
        pytest.fail(text, pytrace=False)
    if all(scenario.status is Status.SKIPPED for scenario in report.scenarios):
        if report.status is SuiteStatus.WARNING:
            warnings.warn(text, PipefaultWarning, stacklevel=2)
        pytest.skip("pipefault: nothing was checked")
    statuses = [c.status for c in report.baseline.assertions]
    statuses += [c.status for s in report.scenarios for c in s.assertions]
    statuses += [c.status for c in report.drift.checks] if report.drift else []
    crashed = any(d.outcome is None for s in report.scenarios for d in s.drift)
    if report.status is SuiteStatus.WARNING or Status.SKIPPED in statuses or crashed:
        warnings.warn(text, PipefaultWarning, stacklevel=2)
    return report
