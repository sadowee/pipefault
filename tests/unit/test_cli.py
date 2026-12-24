import subprocess
import sys

from typer.testing import CliRunner

import pipefault
from pipefault.cli import app


def test_version_prints_package_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"pipefault {pipefault.__version__}"


def test_package_runs_as_a_module() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pipefault", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == f"pipefault {pipefault.__version__}"
