"""convert every table to utf8mb4

Revision ID: b1a0c0d10014
Revises: b1a0c0d10013
Create Date: 2026-12-30 17:00:00.000000

Feature 076. No migration names a character set, so tables take the database's
default. Where that was ``utf8mb3``, no text column could hold a character
outside the Basic Multilingual Plane, and capturing a listing with an emoji in
its text was refused with "Incorrect string value".

Everything ends on ``utf8mb4_uca1400_ai_ci``: the database default, so that a
table created by a later revision matches, and every table, because MariaDB
refuses to compare text across two collations. It is MariaDB's own utf8mb4
default. ``utf8mb4_unicode_ci`` would store emoji too, but treats any two of
them as equal, so a tag renamed to one emoji could be merged into another.

A table already on that collation is left alone. That spares it a rebuild, and
since MariaDB commits each ALTER as it goes, it lets a run that stopped
part-way be repeated.

The collation treats some spellings as equal that ``utf8mb3_general_ci`` does
not ("strasse" and "straße"). Where two rows of a unique key now match, MariaDB
refuses the table without saying which they are, so they are looked for first
and named, before any table is converted.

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

COLLATION = 'utf8mb4_uca1400_ai_ci'
CHARSET = f'CHARACTER SET utf8mb4 COLLATE {COLLATION}'

# Every unique key with free text in it, as (table, other columns, text columns).
UNIQUE_TEXT = (
    ('material_taxonomy', (), ('name',)),
    ('order_bundles', ('order_details_id',), ('label',)),
    ('order_details', (), ('vendor', 'order_number')),
    ('product_identifiers', (), ('id_type', 'value', 'vendor')),
    ('tags', (), ('name',)),
)


def _colliding_rows(bind: sa.engine.Connection, tables: Sequence[str]) -> list[str]:
    """Rows of a unique key that differ now and would not after the conversion."""
    found = []
    for table, others, texts in UNIQUE_TEXT:
        if table not in tables:
            continue
        keys = list(others) + [
            f"CONVERT({name} USING utf8mb4) COLLATE {COLLATION}" for name in texts
        ]
        shown = ", ', ', ".join(texts)
        found += [
            f"{table}: {rows}" for rows in bind.execute(sa.text(
                f"SELECT GROUP_CONCAT('id ', id, ' (', {shown}, ')' SEPARATOR ' and ') "
                f"FROM {table} GROUP BY {', '.join(keys)} HAVING COUNT(*) > 1"
            )).scalars()
        ]
    return found


def upgrade() -> None:
    bind = op.get_bind()
    tables = bind.execute(sa.text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
        "AND table_collation <> :collation ORDER BY table_name"
    ), {'collation': COLLATION}).scalars().all()

    collisions = _colliding_rows(bind, tables)
    if collisions:
        raise RuntimeError(
            f"Cannot convert to {COLLATION}, which treats these values as the "
            "same: " + "; ".join(collisions) + ". No table was converted. Rename "
            "or merge one of each, then run the upgrade again."
        )

    database = bind.execute(sa.text("SELECT DATABASE()")).scalar()
    op.execute(f"ALTER DATABASE `{database}` {CHARSET}")

    for table in tables:
        op.execute(f"ALTER TABLE `{table}` CONVERT TO {CHARSET}")


def downgrade() -> None:
    pass
