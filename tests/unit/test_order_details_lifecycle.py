"""Order-level data follows its order and never outlives it (feature 072, D1/D2).

The claims under test: renumbering an order carries its order-level row; the
row goes when the order's last purchase is deleted or moved away; a bundle
that lines still carry cannot be removed; and a purchase's bundle label always
names a bundle of the order it is on.

Author: Jason Antman, 2026.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from app.catalog_service import CatalogService
from app.database import OrderBundle, OrderDetails
from app.exceptions import ValidationError

pytestmark = pytest.mark.unit

VENDOR = 'Small Shop'
ORDER = 'SS-3003'


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def order(catalog):
    first = catalog.create_product(description='First')
    second = catalog.create_product(description='Second')
    return catalog.record_order(VENDOR, ORDER, lines=[
        {'product': first.id, 'quantity': 1, 'bundle_label': 'Kit'},
        {'product': second.id, 'quantity': 2},
    ], details={
        'total': '30.00', 'shipping': '4.50',
        'bundles': [{'label': 'Kit', 'price': '25.50'}],
    })


def _rows(catalog):
    with catalog.Session() as session:
        return session.query(OrderDetails).count(), session.query(OrderBundle).count()


def _ids(order):
    return [line['purchase_id'] for line in order['lines']]


class TestRenumber:
    def test_details_follow_the_order(self, catalog, order):
        assert catalog.update_order(VENDOR, ORDER, 'SS-3004') == 2

        moved = catalog.get_order(VENDOR, 'SS-3004')
        assert moved['details']['total'] == Decimal('30.00')
        assert moved['details']['bundles'] == [{'label': 'Kit', 'price': Decimal('25.50')}]
        assert moved['lines'][0]['bundle_label'] == 'Kit'
        assert _rows(catalog) == (1, 1)

    def test_a_details_only_edit_leaves_dates_and_references_alone(self, catalog):
        first = catalog.create_product(description='Dated first')
        second = catalog.create_product(description='Dated second')
        catalog.record_order(VENDOR, 'SS-5', order_date='2026-01-05T10:00:00',
                             order_reference='PO-A', lines=[
                                 {'product': first.id, 'quantity': 1},
                                 {'product': second.id, 'quantity': 1}])
        later = catalog.get_order(VENDOR, 'SS-5')['lines'][1]['purchase_id']
        catalog.update_purchase(later, order_date='2026-01-07T09:00:00', order_reference='PO-B')

        catalog.update_order(VENDOR, 'SS-5', 'SS-5', details={'total': '5'})

        lines = catalog.get_order(VENDOR, 'SS-5')['lines']
        assert [(line['order_date'], line['order_reference']) for line in lines] == [
            (datetime(2026, 1, 5, 10, 0), 'PO-A'), (datetime(2026, 1, 7, 9, 0), 'PO-B')]

    def test_none_still_clears_as_the_web_form_does(self, catalog, order):
        catalog.update_order(VENDOR, ORDER, ORDER, order_date=None, order_reference=None)

        lines = catalog.get_order(VENDOR, ORDER)['lines']
        assert all(line['order_date'] is None for line in lines)
        assert all(line['order_reference'] is None for line in lines)

    def test_a_number_another_order_uses_is_refused(self, catalog, order):
        other = catalog.create_product(description='Other')
        catalog.record_order(VENDOR, 'TAKEN', lines=[{'product': other.id, 'quantity': 1}])

        with pytest.raises(ValidationError) as refusal:
            catalog.update_order(VENDOR, ORDER, 'TAKEN')

        assert 'orders are not merged here' in refusal.value.message
        assert catalog.get_order(VENDOR, ORDER)['details']['total'] == Decimal('30.00')


class TestEditDetails:
    def test_fields_given_are_written_and_absent_ones_kept(self, catalog, order):
        catalog.update_order(VENDOR, ORDER, ORDER, details={'tax': '2.10', 'shipping': None})

        details = catalog.get_order(VENDOR, ORDER)['details']
        assert (details['total'], details['shipping'], details['tax']) == (
            Decimal('30.00'), None, Decimal('2.10')
        )

    def test_bundles_replace_the_set(self, catalog, order):
        catalog.update_order(VENDOR, ORDER, ORDER, details={'bundles': [
            {'label': 'kit', 'price': '20'}, {'label': 'Spare', 'price': None},
        ]})

        assert catalog.get_order(VENDOR, ORDER)['details']['bundles'] == [
            {'label': 'Kit', 'price': Decimal('20.00')}, {'label': 'Spare', 'price': None},
        ]

    def test_removing_a_bundle_lines_carry_is_refused(self, catalog, order):
        with pytest.raises(ValidationError) as refusal:
            catalog.update_order(VENDOR, ORDER, ORDER, details={'bundles': []})

        assert refusal.value.message == (
            f"Bundle 'Kit' still has lines on {VENDOR} order {ORDER} -- take them out of it first"
        )
        assert _rows(catalog) == (1, 1)

    def test_clearing_everything_removes_the_row(self, catalog, order):
        catalog.update_purchase(_ids(order)[0], bundle_label='')
        catalog.update_order(VENDOR, ORDER, ORDER, details={
            'total': None, 'shipping': None, 'bundles': [],
        })

        assert catalog.get_order(VENDOR, ORDER)['details'] is None
        assert _rows(catalog) == (0, 0)

    def test_details_on_an_order_that_had_none(self, catalog):
        product = catalog.create_product(description='Plain')
        catalog.record_order(VENDOR, 'PLAIN', lines=[{'product': product.id, 'quantity': 1}])

        catalog.update_order(VENDOR, 'PLAIN', 'PLAIN', details={'fees': '1.50'})

        assert catalog.get_order(VENDOR, 'PLAIN')['details']['fees'] == Decimal('1.50')


class TestLastPurchaseGoes:
    def test_deleting_one_of_two_keeps_the_row(self, catalog, order):
        catalog.delete_purchase(_ids(order)[1])
        assert _rows(catalog) == (1, 1)

    def test_deleting_the_last_removes_it(self, catalog, order):
        for purchase_id in _ids(order):
            catalog.delete_purchase(purchase_id)
        assert _rows(catalog) == (0, 0)

    def test_moving_the_last_away_removes_it(self, catalog, order):
        catalog.delete_purchase(_ids(order)[0])

        catalog.update_purchase(_ids(order)[1], supplier_order_reference='ELSEWHERE')

        assert _rows(catalog) == (0, 0)

    def test_moving_one_of_two_keeps_it(self, catalog, order):
        catalog.update_purchase(_ids(order)[1], supplier_order_reference='ELSEWHERE')
        assert _rows(catalog) == (1, 1)


class TestPurchaseBundleLabel:
    def test_set_and_clear(self, catalog, order):
        updated = catalog.update_purchase(_ids(order)[1], bundle_label='KIT')
        assert updated.bundle_label == 'Kit'

        cleared = catalog.update_purchase(_ids(order)[1], bundle_label='')
        assert cleared.bundle_label is None

    def test_unknown_bundle_is_refused(self, catalog, order):
        with pytest.raises(ValidationError) as refusal:
            catalog.update_purchase(_ids(order)[1], bundle_label='Nope')
        assert refusal.value.message == f"{VENDOR} order {ORDER} has no bundle 'Nope'"
        assert refusal.value.field == 'bundle_label'

    def test_purchase_on_no_order_cannot_join_a_bundle(self, catalog):
        product = catalog.create_product(description='Loose')
        loose = catalog.record_purchase(product.id, VENDOR, quantity=1)
        with pytest.raises(ValidationError) as refusal:
            catalog.update_purchase(loose.id, bundle_label='Kit')
        assert refusal.value.field == 'bundle_label'

    def test_moving_a_bundled_purchase_to_an_order_without_it_is_refused(self, catalog, order):
        with pytest.raises(ValidationError) as refusal:
            catalog.update_purchase(_ids(order)[0], supplier_order_reference='ELSEWHERE')
        assert refusal.value.message == f"{VENDOR} order ELSEWHERE has no bundle 'Kit'"
        assert catalog.get_purchase(_ids(order)[0]).supplier_order_reference == ORDER

    def test_moving_and_clearing_together_is_allowed(self, catalog, order):
        moved = catalog.update_purchase(
            _ids(order)[0], supplier_order_reference='ELSEWHERE', bundle_label=''
        )
        assert (moved.supplier_order_reference, moved.bundle_label) == ('ELSEWHERE', None)

    def test_to_dict_carries_bundle_and_pack(self, catalog, order):
        data = catalog.get_purchase(_ids(order)[0]).to_dict()
        assert (data['bundle_label'], data['pack_size'], data['pack_price']) == ('Kit', None, None)
