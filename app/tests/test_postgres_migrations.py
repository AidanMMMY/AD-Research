"""Run the real Alembic chain against an ephemeral, socket-only PostgreSQL cluster."""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from alembic.config import Config
from alembic.script import ScriptDirectory
from app.core.database import Base
from app.models import (  # noqa: F401
    etf_scan_log,
    favorite,
    futures,
    notification,
    refresh_token,
    research,
    search_trends,
    sec_filing,
    user_article_state,
    user_device,
)
from app.services.news._model_loader import load_news_models

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def postgres():
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("initdb requires a non-root Unix user")
    initdb = shutil.which("initdb")
    if not initdb:
        pytest.skip("Put the PostgreSQL server bin directory on PATH for migration tests")

    # A short private path keeps Unix socket names under the platform limit.
    # Do not inherit any database credentials, PGHOSTADDR, service file or .env.
    with TemporaryDirectory(prefix="alloy-pg-", dir="/tmp") as directory:
        env = {
            "PATH": f"{Path(initdb).parent}:{os.environ['PATH']}",
            "HOME": directory,
            "LC_ALL": "C",
            "PYTHONPATH": str(ROOT),
            "PGHOST": directory,
            "PGUSER": "migration_test",
            "PGDATABASE": "postgres",
            "DATABASE_URL": f"postgresql+psycopg2://migration_test@/postgres?host={directory}",
            "ENABLE_SCHEDULER": "false",
        }

        def run(*args, check=True):
            result = subprocess.run(
                args, cwd=directory, env=env, capture_output=True, text=True, timeout=90
            )
            if check and result.returncode:
                log = Path(directory, "server.log")
                if log.is_file():
                    print(log.read_text()[-1000:])
                pytest.fail(f"{args[0]} failed\n{result.stdout}\n{result.stderr}")
            return result

        run("initdb", "-D", "db", "-U", "migration_test", "-A", "trust", "-E", "UTF8", "--locale=C")
        run("pg_ctl", "-D", "db", "-l", "server.log", "-o", f"-h '' -k {directory}", "start")
        try:
            yield run
        finally:
            run("pg_ctl", "-D", "db", "-m", "fast", "stop")


def test_empty_upgrade_legacy_data_and_restore(postgres):
    alembic = (sys.executable, "-m", "alembic", "-c", str(ROOT / "alembic.ini"))
    head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()

    def sql(query, database="postgres"):
        return postgres(
            "psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", query
        ).stdout.strip()

    assert not sql("SELECT tablename FROM pg_tables WHERE schemaname='public'")
    postgres(*alembic, "upgrade", "head")
    assert sql("SELECT version_num FROM alembic_version") == head

    # Two independent transactions can pass the API availability check at once.
    def create_name(name):
        return postgres(
            "psql",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "BEGIN; INSERT INTO users(username,role,password_hash,is_active,must_change_password) "
            f"VALUES ('{name}','user','fixture',true,false); SELECT pg_sleep(0.2); COMMIT",
            check=False,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(create_name, ("Race_Fold", "rAcE_FOLD")))
    assert sum(result.returncode == 0 for result in writes) == 1
    assert any("uq_users_username_folded" in result.stderr for result in writes)
    assert sql("SELECT count(*) FROM users WHERE lower(username)='race_fold'") == "1"
    sql("DELETE FROM users WHERE lower(username)='race_fold'")
    postgres(*alembic, "downgrade", "d28ed1800001")
    assert not sql("SELECT to_regclass('uq_users_username_folded')")
    assert create_name("Race_Fold").returncode == create_name("rAcE_FOLD").returncode == 0
    failed = postgres(*alembic, "upgrade", "head", check=False)
    assert failed.returncode and "Ambiguous login identifiers" in failed.stderr
    assert sql("SELECT count(*) FROM users WHERE lower(username)='race_fold'") == "2"
    sql("DELETE FROM users WHERE lower(username)='race_fold'")
    postgres(*alembic, "upgrade", "head")
    load_news_models()
    columns = sql(
        "SELECT table_name || '.' || column_name FROM information_schema.columns "
        "WHERE table_schema='public'"
    ).splitlines()
    missing = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
    } - set(columns)
    assert not missing
    assert sql("SELECT count(*) FROM etf_holding_unavailable") == "33"
    sql("SELECT * FROM etf_holding_stats LIMIT 1")

    # Simulate a pre-ownership installation with notifications populated outside Alembic.
    postgres(*alembic, "downgrade", "34ec665ad988")
    sql(
        "INSERT INTO notification_config (name, channel_type, config_json) VALUES ('old', 'email', '{}')"
    )
    sql(
        "INSERT INTO notification_log (config_id, status) SELECT id, 'sent' FROM notification_config"
    )
    postgres(*alembic, "upgrade", "head")
    postgres(*alembic, "upgrade", "head")
    legacy = (
        "SELECT name, user_id, status FROM notification_config c "
        "JOIN notification_log l ON l.config_id=c.id"
    )
    assert sql(legacy) == "old|1|sent"
    assert sql("SELECT count(*) FROM pg_index WHERE NOT indisvalid") == "0"
    postgres("pg_dump", "-Fc", "-f", "snapshot.dump")
    postgres("createdb", "restored")
    postgres("pg_restore", "--exit-on-error", "-d", "restored", "snapshot.dump")
    assert sql("SELECT version_num FROM alembic_version", "restored") == head
    assert sql(legacy, "restored") == "old|1|sent"
    sql("SELECT * FROM etf_holding_stats LIMIT 1", "restored")

    postgres(*alembic, "downgrade", "e5b671c712a0")
    sql(
        "INSERT INTO users(username,role,password_hash,is_active,must_change_password) VALUES ('Aidan','user','fixture',true,false)"
    )
    postgres(*alembic, "upgrade", "head")
    assert sql("SELECT mail_tester FROM users WHERE username='Aidan'") == "t"
    sql("INSERT INTO etf_info(code, name) VALUES ('TEST.XX', 'fixture')")
    sql(
        "INSERT INTO user_favorite(id,username,etf_code) VALUES ('Aidan_TEST.XX','Aidan','TEST.XX')"
    )
    sql("UPDATE users SET username='renamed' WHERE username='Aidan'")
    assert sql("SELECT username FROM user_favorite WHERE etf_code='TEST.XX'") == "renamed"
    sql(
        "INSERT INTO users(username,role,password_hash,is_active,must_change_password) VALUES ('Aidan','user','fixture',true,false)"
    )
    assert sql("SELECT username FROM users WHERE mail_tester") == "renamed"
    assert (
        sql("SELECT confupdtype FROM pg_constraint WHERE conname='fk_user_favorite_owner'") == "c"
    )
    assert sql("SELECT count(*) FROM user_favorite WHERE username='Aidan'") == "0"
    sql("DELETE FROM etf_info WHERE code='TEST.XX'")
    sql("DELETE FROM users WHERE username IN ('renamed','Aidan')")

    # Existing accounts must keep their credentials, even when email is NULL.
    previous = "d4acb92018a1"
    postgres(*alembic, "downgrade", previous)
    sql(
        "INSERT INTO users (username, role, password_hash, is_active, must_change_password) "
        "VALUES ('legacy_migration', 'admin', 'unchanged_fixture', true, true)"
    )
    postgres(*alembic, "upgrade", "head")
    assert (
        sql(
            "SELECT role, is_active, password_hash, must_change_password, email IS NULL, "
            "opening_status IS NULL, opening_expires_at IS NULL, opening_version IS NULL, "
            "opening_attempted_at IS NULL FROM users WHERE username='legacy_migration'"
        )
        == "admin|t|unchanged_fixture|t|t|t|t|t|t"
    )
    sql(
        "UPDATE users SET opening_status='failed', opening_version=1 "
        "WHERE username='legacy_migration'"
    )
    blocked = postgres(*alembic, "downgrade", previous, check=False)
    assert blocked.returncode != 0 and "Resolve pending invitations" in blocked.stderr
    assert sql("SELECT version_num FROM alembic_version") == head
    assert sql("SELECT opening_status FROM users WHERE username='legacy_migration'") == "failed"

    sql("UPDATE users SET reset_notice=true WHERE username='legacy_migration'")
    blocked = postgres(*alembic, "downgrade", "e5b671c712a0", check=False)
    assert blocked.returncode != 0 and "Resolve pending reset notices" in blocked.stderr
    assert sql("SELECT version_num FROM alembic_version") == head

    # Never convert an unexpected migration state into a successful install.
    sql("UPDATE alembic_version SET version_num='unknown_revision'")
    failed = postgres(*alembic, "upgrade", "head", check=False)
    assert failed.returncode != 0 and "unknown_revision" in failed.stderr + failed.stdout
    assert sql("SELECT version_num FROM alembic_version") == "unknown_revision"
    assert sql(legacy) == "old|1|sent"
