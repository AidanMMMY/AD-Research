"""Exercise the actual host-side deployment guards without a Docker daemon."""

import os
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "aliyun-ecs"


@pytest.fixture
def check(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text(
        """#!/bin/bash
set -eu
case "$1 $2" in
    'compose ps')
        test "$3" = "-a"
        echo alloyresearch-backend
        if [[ "$JOBS" == yes ]]; then echo aliyun-ecs-backend-run-aaa; fi ;;
    'inspect -f')
        test "$4" = "alloyresearch-backend"
        echo aliyun-ecs_reports_data ;;
    'exec alloyresearch-postgres') echo d4acb92018a1 ;;
    'run --rm') echo "$TARGET" ;;
    *) exit 12 ;;
esac
"""
    )
    docker.chmod(0o700)

    def run(script, *, jobs="yes", target="d4acb92018a1"):
        env = {
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "JOBS": jobs,
            "TARGET": target,
        }
        return subprocess.run(
            ["bash", str(DEPLOY / script), "test-image"], env=env, capture_output=True, timeout=4
        ).returncode

    return run


def test_report_copy_ignores_one_off_container(check):
    assert check("preserve-reports.sh") == 0


def test_active_job_defers_switch(check):
    assert check("check-jobs.sh") == 75
    assert check("check-jobs.sh", jobs="no") == 0


def test_refuse_unknown_schema_before_stopping_services(check):
    assert check("check-rollback.sh") == 0
    assert check("check-rollback.sh", target="ace37e584fa0") == 1
    assert check("check-rollback.sh", target="") == 1
