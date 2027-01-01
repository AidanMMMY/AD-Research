"""Exercise the actual host-side deployment guards without a Docker daemon."""

import os
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "aliyun-ecs"


@pytest.mark.parametrize("revision", ["de98c78", "f21c2fbb", "123456789abc", "a" * 40])
def test_build_identity_matches_exact_rollout_tag(monkeypatch, revision):
    from app.main import _resolve_git_sha

    monkeypatch.setenv("GIT_SHA", f" {revision}\n")
    assert _resolve_git_sha() == revision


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
            assert result.stdout.index("switch rollout") < result.stdout.index(
                "stop old application"
            )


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


def test_schema_diff_from_compose_directory_uses_serving_version(tmp_path):
    # Simulate a checkout that advanced before the previous rollout succeeded.
    subdir = tmp_path / "deploy" / "aliyun-ecs"
    subdir.mkdir(parents=True)
    migrations = tmp_path / "alembic" / "versions"
    migrations.mkdir(parents=True)

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=tmp_path,
            text=True,
            timeout=5,
        ).strip()

    git("init", "-q")
    (tmp_path / "alembic.ini").write_text("[alembic]")
    git("add", ".")
    git("commit", "-qm", "base")
    old = git("rev-parse", "--short", "HEAD")
    (migrations / "new.py").write_text("# migration")
    git("add", ".")
    git("commit", "-qm", "schema")
    after = git("rev-parse", "--short", "HEAD")
    (tmp_path / "README").write_text("retry")
    git("add", ".")
    git("commit", "-qm", "retry")
    script = """
    set -euo pipefail
    source "$1/rollout.sh"
    PROJECT_ROOT="$2"
    BACKEND_CONTAINER=backend
    DEPLOY_PREVIOUS_SHA="$3"
    docker() { echo "ad-research:$ACTIVE"; }
    previous=$(resolve_serving_commit)
    schema_switch_mode "$previous"
    """
    for active, mode in [(old, "migration"), (after, "rolling"), ("latest", "rolling")]:
        result = subprocess.check_output(
            ["bash", "-c", script, "test", str(DEPLOY), str(tmp_path), after],
            cwd=subdir,
            env={**os.environ, "ACTIVE": active},
            text=True,
            timeout=5,
        )
        assert result.strip() == mode
    (tmp_path / "alembic.ini").write_text("changed")
    git("commit", "-qam", "alembic config")
    result = subprocess.check_output(
        ["bash", "-c", script, "test", str(DEPLOY), str(tmp_path), after],
        cwd=subdir,
        env={**os.environ, "ACTIVE": after},
        text=True,
        timeout=5,
    )
    assert result.strip() == "migration"


def test_forward_migration_rejects_an_unknown_version_before_stopping():
    import sys

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = DEPLOY.parents[1]
    chain = ScriptDirectory.from_config(Config(str(root / "alembic.ini")))
    head = chain.get_current_head()
    script = """
    set -euo pipefail
    source "$1/rollout.sh"
    docker() {
        if [[ "$1" == exec ]]; then printf '%s\\n' "$REV"; return; fi
        [[ "$1" == run && "$3" == --network && "$4" == none ]] || exit 8
        while [[ "$1" != -c ]]; do shift; done
        "$PYTHON" "$@"
    }
    check_upgrade_path test-image
    """
    for rev, ok in [
        (head, True),
        ("d4acb92018a1", True),
        ("unknown", False),
        ("", False),
        ("a\nb", False),
    ]:
        proc = subprocess.run(
            ["bash", "-c", script, "test", str(DEPLOY)],
            cwd=root,
            env={**os.environ, "PYTHON": sys.executable, "REV": rev},
            capture_output=True,
            timeout=12,
        )
        assert (proc.returncode == 0) is ok, proc.stderr


@pytest.mark.parametrize(
    ("clock", "delay"),
    [
        ("3 19 57 29", 0),
        ("3 19 57 30", 240),
        ("3 19 59 59", 91),
        ("3 20 01 30", 0),
        ("6 19 59 59", 0),
        ("7 06 29 08", 142),
        ("1 08 00 09", 81),
        ("4 15 59 59", 91),
        ("4 16 29 30", 120),
    ],
)
def test_scheduler_handoff_window(clock, delay):
    result = subprocess.run(
        ["bash", "-c", 'source "$1/wait-for-dispatch.sh"; shift; dispatch_delay "$@"',
         "test", str(DEPLOY), *clock.split()],
        check=True, capture_output=True, text=True,
    )
    assert int(result.stdout) == delay
    script = (DEPLOY / "update.sh").read_text()
    assert script.index("wait-for-dispatch.sh") < script.rindex("wait-for-tasks.sh") < script.index(
        "docker compose stop -t"
    )


@pytest.mark.parametrize(("locks", "exit_code"), [(1, 75), (0, 0)])
def test_last_probe_waits_for_scheduler_lease(tmp_path, locks, exit_code):
    import sys

    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/bash
if [ "$1" = ps ]; then echo alloyresearch-celery-worker-indicator; exit; fi
shift 5
exec "$PYTHON" -B "${@:2}"
""")
    docker.chmod(0o700)
    core = tmp_path / "app/core"
    llm = tmp_path / "app/services/llm"
    core.mkdir(parents=True)
    llm.mkdir(parents=True)
    (tmp_path / "app/__init__.py").touch()
    (core / "celery_app.py").write_text(
        "from unittest.mock import Mock\ncelery_app = Mock()\n"
        "celery_app.control.inspect.return_value.active.return_value={'a': []}\n"
    )
    (llm / "trial.py").write_text("PREFIX = 'test:'\n")
    (core / "redis_client.py").write_text(
        "class Client:\n"
        "    def exists(self, *keys):\n"
        "        assert keys == ('lock:m3_scheduled_news','lock:daily_digest','test:inflight','lock:ashare_archive','lock:a_stock_daily_pipeline','lock:a_stock_fundamental_pipeline','lock:futures_daily','lock:etf_holdings','lock:etf_holdings_quarterly','lock:futures_contracts_refresh','lock:futures_refresh','lock:monthly_opportunity_radar','lock:quarterly_opportunity_radar','lock:shfe_supplement','lock:daily_pipeline')\n"
        f"        return {locks}\n"
        "def get_redis_client(): return Client()\n"
    )
    result = subprocess.run(
        ["bash", str(DEPLOY / "wait-for-tasks.sh"), "0", "handoff"],
        env={**os.environ, "PYTHON": sys.executable, "PATH": f"{tmp_path}:{os.getenv('PATH')}"},
        cwd=tmp_path,
        capture_output=True,
    )
    assert result.returncode == exit_code, result.stderr
    assert 'wait-for-tasks.sh" 120 handoff' in (DEPLOY / "update.sh").read_text()


def test_rollback_also_guards_scheduler_before_reset():
    script = (DEPLOY.parents[1] / "scripts/rollback.sh").read_text()
    assert (
        script.index("docker build")
        < script.index("wait-for-dispatch.sh")
        < script.index('wait-for-tasks.sh" 30 handoff')
        < script.index('git -C "$PROJECT_ROOT" reset --hard')
    )
