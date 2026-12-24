"""The machine-readable report."""

import json

from pipefault.models import SuiteReport


def render_json(report: SuiteReport) -> str:
    """Indented JSON with sorted keys, so identical results give identical text."""
    data = json.loads(report.model_dump_json())
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
