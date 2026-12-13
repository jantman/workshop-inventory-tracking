"""Receiving with a count, a location and amendments per line (feature 072, D3).

The claims under test: ``count`` sets a product's quantity absolutely and dates
it now, after every receipt in the call; without it the 008 rule holds (the
count rises and its age stays); a location moves the product as moving does;
and any refused line leaves every line, count and location as it was.

Author: Jason Antman, 2026.
"""

from datetime import datetime, timedelta

import pytest

from app.catalog_service import CatalogService
from app.exceptions import ItemNotFoundError, ValidationError
from app.utils.clock import utc_now

pytestmark = pytest.mark.unit

VENDOR = 'Small Shop'
ORDER = 'SS-2002'
ORDER_DATE = datetime(2026, 11, 2, 9, 15)


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def order(catalog):
    """Four lines: untracked, tracked at 10 (counted last month), flagged low, tracked."""
    untracked = catalog.create_product(description='Untracked')
    tracked = catalog.create_product(description='Tracked', quantity=10)
    flagged = catalog.create_product(description='Flagged')
    catalog.set_stock_status(flagged.id, 'low')
    other = catalog.create_product(description='Other', quantity=3, location='Shelf A',
                                   sub_location='Bin 1')
    _backdate_count(catalog, tracked.id, days=30)
    return catalog.record_order(VENDOR, ORDER, order_date=ORDER_DATE, lines=[
        {'product': untracked.id, 'quantity': 25},
        {'product': tracked.id, 'quantity': 5},
        {'product': flagged.id, 'quantity': 2},
        {'product': other.id, 'quantity': 4},
    ])


def _backdate_count(catalog, product_id, days):
    from app.database import Product
    with catalog._session() as session:
        product = session.query(Product).filter(Product.id == product_id).one()
        product.quantity_updated_at = utc_now() - timedelta(days=days)


def _ids(order):
    return [line['purchase_id'] for line in order['lines']]


def _products(order):
    return [line['product']['product_id'] for line in order['lines']]


def _snapshot(catalog, order):
    """Everything a refused receipt must leave alone."""
    state = []
    for line, product_id in zip(catalog.get_order(VENDOR, ORDER)['lines'], _products(order)):
        product = catalog.get_product(product_id)
        state.append((
            line['received_date'], line['quantity'], line['notes'],
            product.quantity, product.quantity_updated_at, product.location,
            product.sub_location, product.stock_status,
        ))
    return state


class TestReceiveOrder:
    def test_count_starts_tracking_and_dates_now(self, catalog, order):
        before = utc_now()
        result = catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[0], 'count': 25},
        ])

        product = catalog.get_product(_products(order)[0])
        assert product.quantity == 25
        assert product.quantity_updated_at >= before - timedelta(seconds=1)
        assert result['received'] == 1 and result['skipped'] == 0
        assert result['lines'] == [{
            'purchase_id': _ids(order)[0], 'received': True, 'count_set': 25, 'moved_to': None,
        }]
        assert [p.id for p in result['products']] == [_products(order)[0]]

    def test_no_count_keeps_increment_and_age(self, catalog, order):
        aged = catalog.get_product(_products(order)[1]).quantity_updated_at

        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[1]}])

        product = catalog.get_product(_products(order)[1])
        assert product.quantity == 15
        assert product.quantity_updated_at == aged

    def test_untracked_without_count_stays_untracked(self, catalog, order):
        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[0]}])
        assert catalog.get_product(_products(order)[0]).quantity is None

    def test_location_moves_the_product(self, catalog, order):
        result = catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[3], 'location': ' Shelf B ', 'sub_location': 'Bin 9'},
            {'purchase_id': _ids(order)[1], 'location': 'Shelf C'},
        ])

        moved = catalog.get_product(_products(order)[3])
        assert (moved.location, moved.sub_location) == ('Shelf B', 'Bin 9')
        assert result['lines'][0]['moved_to'] == {'location': 'Shelf B', 'sub_location': 'Bin 9'}
        cleared = catalog.get_product(_products(order)[1])
        assert (cleared.location, cleared.sub_location) == ('Shelf C', None)

    def test_amended_quantity_and_notes(self, catalog, order):
        catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[1], 'quantity': 3, 'notes': 'Two short'},
        ])

        line = catalog.get_order(VENDOR, ORDER)['lines'][1]
        assert (line['quantity'], line['notes']) == (3, 'Two short')
        assert catalog.get_product(_products(order)[1]).quantity == 13

    def test_flag_is_cleared(self, catalog, order):
        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[2]}])
        assert catalog.get_product(_products(order)[2]).stock_status is None

    def test_whole_order_when_no_lines_given(self, catalog, order):
        result = catalog.receive_order(VENDOR, ORDER, received_date='2026-11-20')
        assert (result['received'], result['skipped']) == (4, 0)
        assert catalog.get_order(VENDOR, ORDER)['status'] == 'complete'

    def test_whole_order_of_no_order_is_not_found(self, catalog, order):
        with pytest.raises(ItemNotFoundError):
            catalog.receive_order(VENDOR, 'NOPE')

    def test_already_received_line_is_not_counted_twice_but_count_and_move_apply(
            self, catalog, order):
        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[1]}],
                              received_date='2026-11-10')

        result = catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[1]},
        ], received_date='2026-11-12')
        assert (result['received'], result['skipped']) == (0, 1)
        assert result['lines'][0]['received'] is False
        assert catalog.get_product(_products(order)[1]).quantity == 15
        assert catalog.get_order(VENDOR, ORDER)['lines'][1]['received_date'] == datetime(2026, 11, 10)

        catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[1], 'count': 40, 'location': 'Shelf Z'},
        ])
        product = catalog.get_product(_products(order)[1])
        assert (product.quantity, product.location) == (40, 'Shelf Z')

    @pytest.mark.parametrize('field, value', [('quantity', 3), ('notes', 'late note')])
    def test_amending_an_already_received_line_is_refused(self, catalog, order, field, value):
        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[1]}],
                              received_date='2026-11-10')
        before = _snapshot(catalog, order)

        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[0]},
                {'purchase_id': _ids(order)[1], field: value},
            ])

        assert refusal.value.message.startswith('Line 2: ')
        assert 'already received' in refusal.value.message
        assert refusal.value.field == f'lines[1].{field}'
        assert _snapshot(catalog, order) == before

    def test_count_and_move_on_an_already_received_line_still_apply(self, catalog, order):
        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[1]}],
                              received_date='2026-11-10')

        catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[1], 'count': 40, 'location': 'Shelf Z'},
        ])

        product = catalog.get_product(_products(order)[1])
        assert (product.quantity, product.location) == (40, 'Shelf Z')

    def test_count_wins_over_another_line_of_the_same_product(self, catalog, order):
        product_id = _products(order)[1]
        extra = catalog.add_order_lines(VENDOR, ORDER, [{'product': product_id, 'quantity': 7}])
        extra_id = extra['lines'][-1]['purchase_id']

        catalog.receive_order(VENDOR, ORDER, [
            {'purchase_id': _ids(order)[1], 'count': 50},
            {'purchase_id': extra_id},
        ])

        assert catalog.get_product(product_id).quantity == 50

    def test_two_counts_for_one_product_are_refused(self, catalog, order):
        product_id = _products(order)[1]
        extra = catalog.add_order_lines(VENDOR, ORDER, [{'product': product_id, 'quantity': 7}])
        before = _snapshot(catalog, order)

        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[0], 'count': 1},
                {'purchase_id': _ids(order)[1], 'count': 50},
                {'purchase_id': extra['lines'][-1]['purchase_id'], 'count': 9},
            ])

        assert refusal.value.message == (
            'Line 3: Line 2 already counts this product -- a shelf has one count'
        )
        assert refusal.value.field == 'lines[2].count'
        assert _snapshot(catalog, order) == before

    @pytest.mark.parametrize('bad, message, field', [
        ({'count': -1}, 'Line 2: Quantity cannot be negative', 'lines[1].count'),
        ({'quantity': 'many'}, "Line 2: Purchase quantity must be a whole number: 'many'",
         'lines[1].quantity'),
        ({'location': ''}, None, None),
        ({'sub_location': 'Bin 2'}, 'Line 2: A location is required to move a product',
         'lines[1].location'),
        ({'location': 'x' * 101}, 'Line 2: The location is longer than 100 characters',
         'lines[1].location'),
        ({'shelf': 'A'}, 'Line 2: Unknown receipt line field(s): shelf', 'lines[1].shelf'),
        ({'purchase_id': 'abc'}, 'Line 2: Not a purchase id', 'lines[1].purchase_id'),
        ({'purchase_id': 999999}, f'Line 2: Purchase 999999 is not on {VENDOR} order {ORDER}',
         'lines[1].purchase_id'),
    ])
    def test_a_refused_line_writes_nothing(self, catalog, order, bad, message, field):
        before = _snapshot(catalog, order)
        line = {'purchase_id': _ids(order)[1], **bad}

        if message is None:
            # A blank location is no move at all, not a refusal.
            catalog.receive_order(VENDOR, ORDER, [line])
            return
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[0], 'count': 5, 'location': 'Somewhere'},
                line,
            ])

        assert refusal.value.message == message
        assert refusal.value.field == field
        assert _snapshot(catalog, order) == before

    def test_received_before_ordered_names_the_line(self, catalog, order):
        before = _snapshot(catalog, order)
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[0], 'count': 5},
                {'purchase_id': _ids(order)[1]},
            ], received_date='2026-10-01')
        assert refusal.value.message == (
            'Line 1: A purchase cannot be received before it was ordered'
        )
        assert refusal.value.field == 'lines[0].received_date'
        assert _snapshot(catalog, order) == before

    def test_a_line_of_another_order_is_refused(self, catalog, order):
        other = catalog.record_order(VENDOR, 'OTHER', lines=[
            {'product': _products(order)[0], 'quantity': 1},
        ])
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(other)[0]}])
        assert refusal.value.field == 'lines[0].purchase_id'

    def test_the_same_purchase_twice_is_refused(self, catalog, order):
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[0]}, {'purchase_id': _ids(order)[0]},
            ])
        assert refusal.value.message == f'Line 2: Purchase {_ids(order)[0]} is already line 1 of this receipt'

    def test_two_different_moves_for_one_product_are_refused(self, catalog, order):
        product_id = _products(order)[3]
        extra = catalog.add_order_lines(VENDOR, ORDER, [{'product': product_id, 'quantity': 1}])
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order(VENDOR, ORDER, [
                {'purchase_id': _ids(order)[3], 'location': 'A'},
                {'purchase_id': extra['lines'][-1]['purchase_id'], 'location': 'B'},
            ])
        assert refusal.value.field == 'lines[1].location'


class TestReceivePurchaseLines:
    def test_purchases_from_several_orders_and_none(self, catalog, order):
        loose_product = catalog.create_product(description='Loose', quantity=1)
        loose = catalog.record_purchase(loose_product.id, VENDOR, quantity=2)
        other = catalog.record_order('Other Shop', 'OS-1', lines=[
            {'product': loose_product.id, 'quantity': 3},
        ])

        result = catalog.receive_purchase_lines([
            {'purchase_id': loose.id, 'location': 'Drawer'},
            {'purchase_id': _ids(other)[0], 'count': 99},
            {'purchase_id': _ids(order)[0]},
        ], received_date='2026-11-20')

        assert (result['received'], result['skipped']) == (3, 0)
        product = catalog.get_product(loose_product.id)
        assert (product.quantity, product.location) == (99, 'Drawer')

    def test_unknown_purchase_names_the_line(self, catalog, order):
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_purchase_lines([
                {'purchase_id': _ids(order)[0]}, {'purchase_id': 999999},
            ])
        assert refusal.value.message == 'Line 2: Purchase 999999 not found'

    def test_no_lines_is_refused(self, catalog):
        with pytest.raises(ValidationError):
            catalog.receive_purchase_lines([])


class TestWebPagesUnchanged:
    def test_ticked_ids_keep_their_result_and_messages(self, catalog, order):
        assert catalog.receive_order_lines(VENDOR, ORDER, [_ids(order)[0], str(_ids(order)[0])]) \
            == (1, 0)
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_order_lines(VENDOR, ORDER, [999999])
        assert refusal.value.message == f'Some ticked lines are not on {VENDOR} order {ORDER}'
        with pytest.raises(ValidationError) as refusal:
            catalog.receive_purchases(['x'])
        assert refusal.value.message == 'Not a purchase id'


class TestReceiveIsAtomicMidWrite:
    """D3 / FR-026: a failure *during* the writes, not only in validate-first,
    leaves every line as it was. Every other refusal here fires before the
    first write, so without this a commit per line would go unnoticed."""

    def test_a_failure_on_the_second_receipt_undoes_the_first(self, catalog, order):
        from unittest.mock import patch

        before = _snapshot(catalog, order)
        real = CatalogService._apply_receipt
        calls = []

        def second_one_fails(self, purchase, product, received):
            calls.append(purchase.id)
            if len(calls) == 2:
                raise RuntimeError('disk fell off')
            return real(self, purchase, product, received)

        with patch.object(CatalogService, '_apply_receipt', second_one_fails):
            with pytest.raises(RuntimeError):
                catalog.receive_order(VENDOR, ORDER, [
                    {'purchase_id': _ids(order)[1], 'count': 99, 'location': 'Shelf Q'},
                    {'purchase_id': _ids(order)[3]},
                ])

        assert len(calls) == 2
        assert _snapshot(catalog, order) == before


class TestReceivedDateWithAnOffset:
    """Stored dates are the operator's local wall clock, naive (app/utils/clock.py)."""

    @pytest.mark.parametrize('text', ['2026-11-10T14:30:00Z', '2026-11-10T16:30:00+02:00'])
    def test_converted_to_local_naive(self, catalog, order, text):
        from datetime import timezone

        catalog.receive_order(VENDOR, ORDER, [{'purchase_id': _ids(order)[0]}],
                              received_date=text)

        stored = catalog.get_order(VENDOR, ORDER)['lines'][0]['received_date']
        expected = datetime(2026, 11, 10, 14, 30, tzinfo=timezone.utc).astimezone().replace(
            tzinfo=None)
        assert stored == expected
        assert stored.tzinfo is None
