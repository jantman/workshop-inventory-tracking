"""The upgrade that lets every text column hold emoji (feature 076).

The suite's own database is created utf8mb4, so an emoji test against it passes
whatever the migrations do. This builds a database the way a server with utf8mb3
defaults does, and migrates that.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Iterator

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DataError

from app.catalog_service import CatalogService
from config import TestConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
DATABASE = 'utf8mb3_migration_test'
BEFORE = 'b1a0c0d10013'
EMOJI = '🎯 STOP RUNS BEFORE THEY RUIN THE REPAIR'
ACCENTED = 'Würth Zyklop ½″ – naïve'


class _Storage:
    """The one attribute CatalogService reads from a storage backend."""

    def __init__(self, engine: sa.Engine) -> None:
        self.engine = engine


def _alembic(url: URL, revision: str) -> subprocess.CompletedProcess:
    """Run Alembic in its own process: env.py reconfigures logging globally."""
    return subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', revision],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            'SQLALCHEMY_DATABASE_URI': url.render_as_string(hide_password=False),
        },
        capture_output=True,
        text=True,
    )


def _migrate(url: URL, revision: str) -> None:
    result = _alembic(url, revision)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def utf8mb3_url(mariadb_testcontainer: object) -> Iterator[URL]:
    """An empty database with utf8mb3 defaults, dropped afterwards."""
    root = make_url(
        os.environ.get('SQLALCHEMY_DATABASE_URI') or TestConfig.SQLALCHEMY_DATABASE_URI
    ).set(username='root', password='test_root_password')
    admin = sa.create_engine(root, isolation_level='AUTOCOMMIT')
    try:
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE IF EXISTS {DATABASE}'))
            conn.execute(sa.text(
                f'CREATE DATABASE {DATABASE} '
                'CHARACTER SET utf8mb3 COLLATE utf8mb3_general_ci'
            ))
        yield root.set(database=DATABASE)
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE IF EXISTS {DATABASE}'))
    finally:
        admin.dispose()


@pytest.mark.e2e
def test_the_upgrade_lets_a_utf8mb3_database_store_emoji(utf8mb3_url: URL) -> None:
    _migrate(utf8mb3_url, BEFORE)
    engine = sa.create_engine(utf8mb3_url)
    try:
        service = CatalogService(_Storage(engine))
        kept = service.create_product(
            description=ACCENTED,
            specifications=[{'name': 'About this item', 'value': ACCENTED}],
        )
        rows = [{'name': 'About this item', 'value': EMOJI}]
        with pytest.raises(DataError, match='Incorrect string value'):
            service.create_product(description='Glue', specifications=rows)

        _migrate(utf8mb3_url, 'head')

        glue = service.create_product(description='Glue 🧰', specifications=rows)
        with engine.connect() as conn:
            stored = dict(conn.execute(sa.text(
                'SELECT product_id, value FROM product_specifications'
            )).tuples().all())
            descriptions = dict(conn.execute(sa.text(
                'SELECT id, description FROM products'
            )).tuples().all())
            left_behind = conn.execute(sa.text(
                'SELECT table_name, column_name FROM information_schema.columns '
                "WHERE table_schema = :db AND character_set_name <> 'utf8mb4'"
            ), {'db': DATABASE}).all()
            default = conn.execute(sa.text(
                'SELECT default_collation_name FROM information_schema.schemata '
                'WHERE schema_name = :db'
            ), {'db': DATABASE}).scalar()

        assert stored == {kept.id: ACCENTED, glue.id: EMOJI}
        assert descriptions == {kept.id: ACCENTED, glue.id: 'Glue 🧰'}
        assert left_behind == []
        assert default == 'utf8mb4_unicode_ci'
    finally:
        engine.dispose()


@pytest.mark.e2e
def test_the_upgrade_names_values_that_would_become_duplicates(utf8mb3_url: URL) -> None:
    _migrate(utf8mb3_url, BEFORE)
    engine = sa.create_engine(utf8mb3_url)
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("INSERT INTO tags (name) VALUES ('strasse'), ('straße')"))

        refused = _alembic(utf8mb3_url, 'head')

        assert refused.returncode != 0
        assert 'tags: id 1 (strasse) and id 2 (straße)' in refused.stderr
        with engine.begin() as conn:
            converted = conn.execute(sa.text(
                'SELECT COUNT(*) FROM information_schema.tables '
                "WHERE table_schema = :db AND table_collation LIKE 'utf8mb4%'"
            ), {'db': DATABASE}).scalar()
            assert converted == 0
            conn.execute(sa.text("DELETE FROM tags WHERE name = 'straße'"))

        _migrate(utf8mb3_url, 'head')
    finally:
        engine.dispose()
