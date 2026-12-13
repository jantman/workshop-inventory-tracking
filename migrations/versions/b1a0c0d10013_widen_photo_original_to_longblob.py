"""widen photos.original_data to LONGBLOB

Revision ID: b1a0c0d10013
Revises: b1a0c0d10012
Create Date: 2026-12-13 18:00:00.000000

Feature 074 (issue #232). ``photos.original_data`` was a MEDIUMBLOB, which
holds at most 16,777,215 bytes, while the application accepts files up to
20 MB. A file between the two was refused by the server with "Data too long
for column" however large ``max_allowed_packet`` was set. LONGBLOB removes
that cap; the application's own limit and the server's packet size are then
the only ones.

Only the original is widened. ``medium_data`` and ``thumbnail_data`` are
derived renditions and stay as they are.

The upgrade rewrites the table once and changes no stored byte.

The reverse refuses to run while any stored original is larger than a
MEDIUMBLOB can hold. Narrowing the column under such a row would either fail
with a message about the column or, without strict mode, truncate the file;
counting first makes the refusal say what is wrong.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b1a0c0d10013'
down_revision: Union[str, None] = 'b1a0c0d10012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MEDIUMBLOB_MAX = 16777215


def upgrade() -> None:
    op.execute("ALTER TABLE photos MODIFY COLUMN original_data LONGBLOB NOT NULL")


def downgrade() -> None:
    oversize = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM photos WHERE LENGTH(original_data) > :cap"),
        {'cap': MEDIUMBLOB_MAX},
    ).scalar()
    if oversize:
        raise RuntimeError(
            f"Cannot narrow photos.original_data to MEDIUMBLOB: {oversize} stored "
            f"file(s) are larger than {MEDIUMBLOB_MAX} bytes and would be truncated. "
            f"Delete or export those files first."
        )
    op.execute("ALTER TABLE photos MODIFY COLUMN original_data MEDIUMBLOB NOT NULL")
