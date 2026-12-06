"""Programmatic Alembic access (migrations ship inside the package)."""

from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import assetflow.migrations as migrations_pkg


def _config(url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(migrations_pkg.__file__).parent))
    if url is not None:
        config.attributes["url"] = url
    return config


@cache
def head_revision() -> str:
    head = ScriptDirectory.from_config(_config()).get_current_head()
    if head is None:
        raise RuntimeError("no migrations found")
    return head


def upgrade(url: str, revision: str = "head") -> None:
    command.upgrade(_config(url), revision)


def downgrade(url: str, revision: str) -> None:
    command.downgrade(_config(url), revision)
