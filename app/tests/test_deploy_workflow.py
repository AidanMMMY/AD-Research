"""Exercise deployment step commands without building or restarting containers."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/deploy.yml"


@pytest.fixture
def deploy_steps(tmp_path):
    deploy_dir = tmp_path / "deploy" / "aliyun-ecs"
    deploy_dir.mkdir(parents=True)
    (deploy_dir / "update.sh").write_text(
        'printf "update arguments=<%s>\n" "$*"\nexit "$UPDATE_EXIT"\n', encoding="utf-8"
    )
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "dump_backend_health.sh").write_text(
        "printf 'backend diagnostics collected\\n'\n", encoding="utf-8"
    )
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy"]["steps"]

    def run(step_id: str, skip_migrations: str, update_exit: str = "0"):
        step = next(step for step in steps if step.get("id") == step_id)
        expression = "${{ inputs.skip_migrations }}"
        script = step["run"].replace(expression, skip_migrations)
        env = {
            **os.environ,
            **{key: str(value).replace(expression, skip_migrations) for key, value in step["env"].items()},
            "PROJECT_ROOT": str(tmp_path),
            "UPDATE_EXIT": update_exit,
        }
        return subprocess.run(
            ["bash", "-e", "-c", "sleep() { :; }\ndocker() { :; }\n" + script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )

    return run


@pytest.mark.parametrize("step_id", ["update_sh", "update_sh_retry"])
@pytest.mark.parametrize(
    ("skip_migrations", "expected_args"), [("true", "--no-db"), ("false", ""), ("", "")]
)
def test_deploy_attempt_forwards_skip_migrations(deploy_steps, step_id, skip_migrations, expected_args):
    result = deploy_steps(step_id, skip_migrations)

    assert result.returncode == 0, result.stderr
    assert f"update arguments=<{expected_args}>" in result.stdout
    assert not result.stderr


def test_first_deploy_attempt_collects_diagnostics_before_returning_failure(deploy_steps):
    result = deploy_steps("update_sh", "false", update_exit="23")

    assert result.returncode == 23
    assert "backend diagnostics collected" in result.stdout


def test_retry_preserves_update_failure_exit_code(deploy_steps):
    assert deploy_steps("update_sh_retry", "true", update_exit="23").returncode == 23
