"""Database migrations."""

from importlib.resources import files

from alembic import command
from alembic.config import Config


def run_migrations() -> None:
    """Bring the database to the current schema using Alembic."""
    alembic_ini = files("yubal_api").joinpath("alembic.ini")
    alembic_cfg = Config(str(alembic_ini))
    command.upgrade(alembic_cfg, "head")
