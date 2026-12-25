from pathlib import Path

import pytest

from pipefault.reporting import github, write_github_summary

NOTICE = (
    "This summary was shortened to fit GitHub's size limit. "
    "The full report is report.md in the run directory."
)


@pytest.fixture
def summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    return path


def limit(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    monkeypatch.setattr(github, "SUMMARY_LIMIT", size)


@pytest.mark.parametrize("value", [None, ""])
def test_without_a_path_nothing_is_written(
    value: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    if value is None:
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    else:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", value)

    assert write_github_summary("## Passed\n") is False
    assert list(tmp_path.iterdir()) == []


def test_markdown_that_fits_is_written_exactly(summary: Path) -> None:
    markdown = "## Passed: żółć\n\nEverything held.\n"

    assert write_github_summary(markdown) is True
    assert summary.read_bytes() == markdown.encode()


@pytest.mark.parametrize(
    ("before", "separator"),
    [("", ""), ("old", "\n\n"), ("old\n", "\n"), ("old\n\n", ""), ("\n", "\n")],
)
def test_appends_after_a_blank_line(summary: Path, before: str, separator: str) -> None:
    summary.write_bytes(before.encode())

    assert write_github_summary("## Passed\n") is True
    assert summary.read_bytes() == f"{before}{separator}## Passed\n".encode()


def test_exactly_at_the_limit_is_not_shortened(
    summary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary.write_bytes(b"old")
    markdown = "ż\n" * 100
    limit(monkeypatch, len(f"old\n\n{markdown}".encode()))

    assert write_github_summary(markdown) is True
    assert summary.read_bytes() == f"old\n\n{markdown}".encode()


def test_one_byte_over_the_limit_is_shortened(
    summary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary.write_bytes(b"old")
    markdown = "ż\n" * 100
    limit(monkeypatch, len(f"old\n\n{markdown}".encode()) - 1)

    assert write_github_summary(markdown) is True
    text = summary.read_bytes().decode()
    assert text.endswith(f"ż\n\n{NOTICE}\n")
    assert len(text.encode()) <= github.SUMMARY_LIMIT


@pytest.mark.parametrize("spare", [0, 1, 2, 3])
def test_keeps_as_many_whole_lines_as_fit(
    summary: Path, monkeypatch: pytest.MonkeyPatch, spare: int
) -> None:
    summary.write_bytes(b"old\n")
    expected = f"old\n\n## Failed\nżółć\n\n{NOTICE}\n".encode()
    limit(monkeypatch, len(expected) + spare)

    assert write_github_summary("## Failed\nżółć\n" + "żółć\n" * 50) is True
    assert summary.read_bytes() == expected


def test_a_cut_after_a_blank_line_leaves_only_one(
    summary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = f"## Failed\n\n{NOTICE}\n"
    limit(monkeypatch, len(expected) + 1)

    assert write_github_summary("## Failed\n\n" + "x" * 200 + "\n") is True
    assert summary.read_bytes() == expected.encode()


@pytest.mark.parametrize("size", [len("old\n\n## Failed\n\n") + len(NOTICE), 60, 2])
def test_a_file_without_room_for_the_verdict_is_left_alone(
    summary: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    """A notice alone would hide that the run failed."""
    summary.write_bytes(b"old\n")
    limit(monkeypatch, size)

    with pytest.raises(OSError, match="already full"):
        write_github_summary("## Failed\n" + "x" * 500 + "\n")
    assert summary.read_bytes() == b"old\n"


def test_the_real_limit(summary: Path) -> None:
    summary.write_bytes(b"old\n")
    markdown = "## Failed\n" + "| żółć ✓ |\n" * 100_000

    assert github.SUMMARY_LIMIT == 1_000_000
    assert write_github_summary(markdown) is True
    data = summary.read_bytes()
    assert 999_900 < len(data) <= 1_000_000
    assert data.decode().startswith("old\n\n## Failed\n")
    assert data.decode().endswith(f"| żółć ✓ |\n\n{NOTICE}\n")


def test_an_unwritable_path_raises_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "missing" / "summary.md"))

    with pytest.raises(FileNotFoundError):
        write_github_summary("## Passed\n")
