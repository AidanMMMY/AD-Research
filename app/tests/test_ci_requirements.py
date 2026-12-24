import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ({}, "pending"),
        ({"gitleaks": "success"}, "pending"),
        ({"gitleaks": "success", "Backend pytest": "skipped"}, "failure"),
        ({"gitleaks": "failure", "Backend pytest": "success"}, "failure"),
        ({"gitleaks": "success", "Backend pytest": "success"}, "success"),
    ],
)
def test_ci_gate_requires_registered_checks(results, expected):
    checks = [{"name": "deploy", "status": "in_progress"}]
    checks.extend(
        {"name": name, "app": {"slug": "github-actions"}, "status": "completed", "conclusion": result}
        for name, result in results.items()
    )
    output = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci_gate_parse.py"), "deploy", "Backend pytest"],
        input=json.dumps({"total_count": len(checks), "check_runs": checks}),
        capture_output=True,
        text=True,
        check=True,
    )
    assert output.stdout.strip() == expected
