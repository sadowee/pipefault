"""Render a suite report as JSON, Markdown or console text, and save it."""

from pathlib import Path

from pipefault.models import SuiteReport
from pipefault.reporting.console import render_console, render_failure
from pipefault.reporting.github import write_github_summary
from pipefault.reporting.json import render_json
from pipefault.reporting.markdown import render_failure_markdown, render_markdown

__all__ = [
    "render_console",
    "render_failure",
    "render_failure_markdown",
    "render_json",
    "render_markdown",
    "write_github_summary",
    "write_reports",
]


def write_reports(report: SuiteReport, output_dir: Path) -> Path:
    """Write report.json and report.md to a new ``<output_dir>/<run id>/``.

    Raises FileExistsError, changing nothing, if that directory already exists.
    """
    documents = {"report.json": render_json(report), "report.md": render_markdown(report)}
    directory = output_dir / report.run.id
    directory.mkdir(parents=True)
    for name, text in documents.items():
        (directory / name).write_text(text, encoding="utf-8", newline="\n")
    return directory
