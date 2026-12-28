import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
from app.core.database import Base
from app.models.agent_forum import *
from app.models.audit_log import *
from app.models.digest import *
from app.models.discovery_edition import *
from app.models.etf import *
from app.models.etf_scan_log import *
from app.models.etl import *
from app.models.favorite import *
from app.models.listing import *
from app.models.news_source_meta import *
from app.models.notification import *
from app.models.pool import *
from app.models.research import *
from app.models.research_report import *
from app.models.scoring import *
from app.models.user_article_state import *

# Agent-B 的 master news 模型（news_article / news_article_symbol /
# reddit_comment_cache）定义在 ``app/models/news.py``，与 ``app/models/news/``
# 包同名冲突，普通 import 解析不到。必须经 _model_loader 显式加载，
# 否则这些表脱离 alembic autogenerate 的 target_metadata，模型列变更
# （如 2026-08 的 news_article.duplicate_of）永远不会生成迁移，
# 生产查询直接 UndefinedColumn 500（2026-08-08 审计发现）。
from app.services.news._model_loader import load_news_models

load_news_models()

target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def get_database_url() -> str:
    """优先使用环境变量 DATABASE_URL，否则回退到 alembic.ini 配置。"""
    return os.environ.get("DATABASE_URL", config.get_main_option("sqlalchemy.url"))


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
