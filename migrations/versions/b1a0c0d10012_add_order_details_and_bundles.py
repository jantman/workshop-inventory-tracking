"""add order_details, order_bundles and purchases.bundle_label

Revision ID: b1a0c0d10012
Revises: b1a0c0d10011
Create Date: 2026-12-13 12:00:00.000000

Order-level facts and bundles for feature 072 (issue #229).

**An order stays derived.** It is still the purchases sharing ``vendor`` and
``supplier_order_reference``; ``order_details`` holds only what belongs to the
order rather than to a line -- the invoice total, shipping, tax or duty, other
fees and notes -- and is optional. An order with no row reads exactly as
before. The service renames the row with the order and deletes it with the
order's last purchase, so the unique (vendor, order_number) key never points
at an order that no longer exists.

**Bundles** are kits: lines bought together for one price. Each bundle's price
lives in ``order_bundles`` under its order's details; a line joins one through
``purchases.bundle_label``. The link is the label string rather than a foreign
key because there is no order row to point at when the order has no details;
the service checks the label on every write that sets it. The alternative --
the whole price on one line and zero on the others -- would corrupt per-unit
cost history, which is why the price is stored apart from the lines.

Money is Numeric(10, 2), matching ``purchases.unit_price``, and checked
non-negative. Nothing is backfilled: no existing order has order-level data
and none can be inferred, so the upgrade adds empty tables and a NULL column.

The reverse drops ``order_bundles`` before ``order_details`` (which it
references), then the column. That loses order-level totals and bundle
membership and nothing else: every purchase, price and receipt is untouched.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b1a0c0d10012'
down_revision: Union[str, None] = 'b1a0c0d10011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'order_details',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('vendor', sa.String(length=200), nullable=False),
        sa.Column('order_number', sa.String(length=200), nullable=False),
        sa.Column('total', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('shipping', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('tax', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('fees', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('date_added', sa.DateTime(), nullable=False),
        sa.Column('last_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint('total IS NULL OR total >= 0', name='ck_order_details_total_non_negative'),
        sa.CheckConstraint('shipping IS NULL OR shipping >= 0', name='ck_order_details_shipping_non_negative'),
        sa.CheckConstraint('tax IS NULL OR tax >= 0', name='ck_order_details_tax_non_negative'),
        sa.CheckConstraint('fees IS NULL OR fees >= 0', name='ck_order_details_fees_non_negative'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('vendor', 'order_number', name='uq_order_details_vendor_number'),
    )
    op.create_table(
        'order_bundles',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('order_details_id', sa.Integer(), nullable=False),
        sa.Column('label', sa.String(length=100), nullable=False),
        sa.Column('price', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.CheckConstraint('price IS NULL OR price >= 0', name='ck_order_bundles_price_non_negative'),
        sa.ForeignKeyConstraint(
            ['order_details_id'], ['order_details.id'],
            name='fk_order_bundles_order_details_id', ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('order_details_id', 'label', name='uq_order_bundles_label'),
    )
    op.create_index(
        op.f('ix_order_bundles_order_details_id'), 'order_bundles', ['order_details_id'], unique=False
    )
    op.add_column(
        'purchases',
        sa.Column('bundle_label', sa.String(length=100), nullable=True)
    )


def downgrade() -> None:
    # The foreign key first -- it holds its backing index open on MariaDB --
    # then order_bundles before order_details, which it references, then the
    # column.
    op.drop_constraint('fk_order_bundles_order_details_id', 'order_bundles', type_='foreignkey')
    op.drop_index(op.f('ix_order_bundles_order_details_id'), table_name='order_bundles')
    op.drop_table('order_bundles')
    op.drop_table('order_details')
    op.drop_column('purchases', 'bundle_label')
