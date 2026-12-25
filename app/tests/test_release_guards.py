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


def test_rollout_only_routes_after_readiness_and_keeps_primary_on_failure():
    script = """
    set -euo pipefail
    source "$1/rollout.sh"
    SCRIPT_DIR="$1"
    GIT_SHA=1234567
    BACKEND_CONTAINER=alloyresearch-backend
    docker() {
        case "$1 $2" in
            "exec alloyresearch-nginx") cat nginx.conf ;;
            "compose ps") echo alloyresearch-backend ;;
            *) echo "$*" ;;
        esac
    }
    export -f docker
    check_route() { [[ "$1" == backend ]]; }
    wait_ready() { echo "ready $1"; return "$TEST_STATUS"; }
    route_to() { echo "switch $1"; }
    prepare_rollout
    echo "stop old application"
    routing=primary
    """
    for status in [0, 1]:
        result = subprocess.run(
            ["bash", "-c", script, "test", str(DEPLOY)],
            cwd=DEPLOY,
            env={**os.environ, "TEST_STATUS": str(status)},
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == status, result.stderr
        assert "ready alloyresearch-rollout" in result.stdout
        assert "rm -f rollout" in result.stdout
        if status:
            assert "switch rollout" not in result.stdout
            assert "stop old application" not in result.stdout
        else:
            assert result.stdout.index("switch rollout") < result.stdout.index("stop old application")


def test_failed_primary_does_not_remove_serving_standby():
    script = """
    set -euo pipefail
    source "$1/rollout.sh"
    BACKEND_CONTAINER=alloyresearch-backend
    GIT_SHA=abc1234
    routing=standby
    backend_ready() { return 1; }
    check_route() { [[ "$1" == rollout && "$2" == "$GIT_SHA" ]]; }
    remove_rollout() { exit 9; }
    route_to() { exit 8; }
    rollout_cleanup
    """
    subprocess.run(["bash", "-c", script, "test", str(DEPLOY)], check=True, timeout=4)
