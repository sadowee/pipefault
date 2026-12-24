"""Append the Markdown report to the GitHub Actions job summary."""

import os
from pathlib import Path

# Bytes. GitHub's limit is 1 MiB, and it drops some summaries just below that.
SUMMARY_LIMIT = 1_000_000

_NOTICE = (
    b"This summary was shortened to fit GitHub's size limit. "
    b"The full report is report.md in the run directory.\n"
)


def write_github_summary(markdown: str) -> bool:
    """Append to the file named by ``$GITHUB_STEP_SUMMARY``, within ``SUMMARY_LIMIT`` bytes.

    False if it is not set. Raises OSError if the file cannot be written, or has no room for
    the first line, which holds the verdict.
    """
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return False
    with Path(path).open("a+b") as file:
        size = file.seek(0, os.SEEK_END)
        file.seek(max(size - 2, 0))
        tail = file.read()
        # Start on a new line, after a blank one.
        separator = b"\n" * (2 - (len(tail) - len(tail.rstrip(b"\n")))) if tail else b""
        room = SUMMARY_LIMIT - size - len(separator)
        data = markdown.encode("utf-8")
        if len(data) > room:
            # One byte of the room is for the blank line before the notice.
            budget = max(room - len(_NOTICE) - 1, 0)
            kept = data[: data.rfind(b"\n", 0, budget) + 1].rstrip(b"\n")
            if not kept:
                raise OSError("the GitHub summary is already full")
            data = kept + b"\n\n" + _NOTICE
        file.write(separator + data)
    return True
