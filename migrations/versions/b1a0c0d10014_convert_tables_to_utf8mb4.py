"""convert every table to utf8mb4

Revision ID: b1a0c0d10014
Revises: b1a0c0d10013
Create Date: 2026-12-30 17:00:00.000000

Feature 076. No migration names a character set, so tables take the database's
default. Where that was ``utf8mb3``, no text column could hold a character
outside the Basic Multilingual Plane, and capturing a listing with an emoji in
its text was refused with "Incorrect string value".

The database default is changed as well as the tables, so that a table created
by a later revision is utf8mb4 too.

A table that is already utf8mb4 is left alone. That spares a correctly created
database a rebuild of ``photos``, and since MariaDB commits each ALTER as it
goes, it lets a run that stopped part-way be repeated.

``utf8mb4_unicode_ci`` treats a few more spellings as equal than
``utf8mb3_general_ci``. If two values in a unique column now match, MariaDB
refuses that table with a duplicate-key error naming them, and changes nothing
in it: rename one and run the upgrade again.

``CONVERT TO`` widens TEXT columns one step, so no value can stop fitting.

The downgrade does nothing. Every earlier revision works on utf8mb4 tables, and
converting back would refuse or destroy the text this revision allows.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b1a0c0d10014'
down_revision: Union[str, None] = 'b1a0c0d10013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHARSET = 'CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'


def upgrade() -> None:
    bind = op.get_bind()
    database = bind.execute(sa.text("SELECT DATABASE()")).scalar()
    op.execute(f"ALTER DATABASE `{database}` {CHARSET}")

    tables = bind.execute(sa.text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
        "AND table_collation NOT LIKE 'utf8mb4%' "
        "ORDER BY table_name"
    )).scalars().all()
    for table in tables:
        op.execute(f"ALTER TABLE `{table}` CONVERT TO {CHARSET}")


def downgrade() -> None:
    pass
