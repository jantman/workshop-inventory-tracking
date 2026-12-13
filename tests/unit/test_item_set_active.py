"""Setting an item active or inactive through the service (feature 072, R12).

The claim under test: ``set_item_active`` acts on the canonical row, as the
status route did inline, so it never leaves a JA ID with two active rows.

Author: Jason Antman, 2026.
"""

from datetime import datetime

import pytest

from app.database import InventoryItem
from app.exceptions import ValidationError
from app.mariadb_inventory_service import InventoryService

pytestmark = pytest.mark.unit

JA_ID = 'JA000501'


@pytest.fixture
def service(test_storage, app):
    return InventoryService(test_storage)


def _row(active, added, length=24):
    return InventoryItem(
        ja_id=JA_ID, item_type='Bar', shape='Round', material='Steel',
        length=length, width=1, location='Rack', active=active, precision=False,
        date_added=added, last_modified=added,
    )


def _active_rows(service):
    return [row for row in service.get_item_history(JA_ID) if row.active]


class TestSetItemActive:
    def test_deactivate_then_activate(self, service):
        service.add_item(_row(True, datetime(2026, 1, 1)))

        item = service.set_item_active(JA_ID, False)
        assert item.active is False
        assert service.get_item(JA_ID) is None

        item = service.set_item_active(JA_ID, True)
        assert item.active is True
        assert len(_active_rows(service)) == 1

    def test_activating_with_an_active_row_keeps_one_active_row(self, service):
        with service.Session() as session:
            session.add(_row(False, datetime(2026, 1, 1), length=48))
            session.add(_row(True, datetime(2026, 2, 1), length=24))
            session.commit()

        item = service.set_item_active(JA_ID, True)

        assert item.active is True
        assert [row.length for row in _active_rows(service)] == [24]

    def test_unknown_item_is_none(self, service):
        assert service.set_item_active('JA999999', False) is None

    def test_active_must_be_a_boolean(self, service):
        service.add_item(_row(True, datetime(2026, 1, 1)))
        with pytest.raises(ValidationError) as refusal:
            service.set_item_active(JA_ID, 'no')
        assert refusal.value.field == 'active'
        assert service.get_item(JA_ID).active is True
