"""Recording, extending and reading whole orders (feature 072, issue #229).

The claims under test: an order is written whole or not at all -- inline
products included -- every refusal names the line and the field in the web
form's words, a retried create writes nothing, and the read shapes carry the
order-level data and bundles.

Author: Jason Antman, 2026.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from app.catalog_service import CatalogService
from app.database import OrderDetails, Product, Purchase
from app.exceptions import ItemNotFoundError, ValidationError

pytestmark = pytest.mark.unit

VENDOR = 'Small Shop'
ORDER = 'SS-1001'
ORDER_DATE = datetime(2026, 11, 2, 9, 15)


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def products(catalog):
    return [catalog.create_product(description=f'Part {n}') for n in range(1, 13)]


def _lines(products, **overrides):
    lines = [
        {'product': p.internal_code, 'quantity': n + 1, 'unit_price': f'{n + 1}.25'}
        for n, p in enumerate(products)
    ]
    for index, changes in overrides.items():
        lines[int(index)].update(changes)
    return lines


def _counts(catalog):
    with catalog.Session() as session:
        return (
            session.query(Product).count(),
            session.query(Purchase).count(),
            session.query(OrderDetails).count(),
        )


class TestRecordOrder:
    def test_twelve_lines_with_details_and_a_bundle(self, catalog, products):
        lines = _lines(products)
        lines[10].update(bundle_label='Kit A', unit_price='')
        lines[11].update(bundle_label='kit a', unit_price=None)

        order = catalog.record_order(
            VENDOR, ORDER, order_date=ORDER_DATE, order_reference='PO-7',
            lines=lines,
            details={
                'total': '123.45', 'shipping': '9.99', 'tax': '0', 'fees': None,
                'notes': 'Paid by card',
                'bundles': [{'label': 'Kit A', 'price': '20.00'}],
            },
        )

        assert order['line_count'] == 12
        assert order['outstanding_count'] == 12
        assert order['status'] == 'open'
        assert order['order_date'] == ORDER_DATE
        assert order['order_reference'] == 'PO-7'
        assert [line['line_number'] for line in order['lines']] == list(range(1, 13))
        assert order['lines'][0]['product']['code'] == products[0].internal_code
        assert order['lines'][0]['unit_price'] == Decimal('1.25')
        assert order['lines'][0]['received_date'] is None
        assert order['lines'][0]['attachment_count'] == 0
        # The stored label is the bundle's spelling, whatever case the line used.
        assert order['lines'][11]['bundle_label'] == 'Kit A'
        assert order['lines'][11]['unit_price'] is None
        assert order['details'] == {
            'total': Decimal('123.45'), 'shipping': Decimal('9.99'), 'tax': Decimal('0.00'),
            'fees': None, 'notes': 'Paid by card',
            'bundles': [{'label': 'Kit A', 'price': Decimal('20.00')}],
        }
        listed = catalog.list_orders()
        assert [(o['vendor'], o['order_number'], o['outstanding_count']) for o in listed] == [
            (VENDOR, ORDER, 12)
        ]

    def test_pack_line_is_worked_out_as_a_single_purchase_with_a_pack(self, catalog, products):
        order = catalog.record_order(VENDOR, ORDER, lines=[
            {'product': products[0].id, 'packs': 3, 'pack_size': 100, 'pack_price': '13.23'},
        ])
        single = catalog.record_purchase_with_pack(
            products[1].id, packs=3, pack_size=100, pack_price='13.23', vendor=VENDOR,
        )

        line = order['lines'][0]
        assert (line['quantity'], line['unit_price'], line['pack_size'], line['pack_price']) == (
            single.quantity, single.unit_price, single.pack_size, single.pack_price
        ) == (300, Decimal('0.13'), 100, Decimal('13.23'))

    def test_product_by_id_and_explicit_line_numbers(self, catalog, products):
        order = catalog.record_order(VENDOR, ORDER, lines=[
            {'product': products[0].id, 'quantity': 1, 'line_number': 5},
            {'product': products[1].internal_code.lower(), 'quantity': 1, 'line_number': '2'},
        ])
        assert [(line['line_number'], line['product']['product_id']) for line in order['lines']] == [
            (2, products[1].id), (5, products[0].id)
        ]

    def test_inline_product_is_created_with_the_order(self, catalog, products):
        order = catalog.record_order(VENDOR, ORDER, lines=[
            {'new_product': {'description': 'Brand new part', 'tags': ['kit']},
             'quantity': 4, 'unit_price': '1.00'},
        ])
        product = catalog.get_product(order['lines'][0]['product']['product_id'])
        assert product.description == 'Brand new part'
        assert product.internal_code is not None

    def test_two_lines_may_name_the_same_product(self, catalog, products):
        order = catalog.record_order(VENDOR, ORDER, lines=[
            {'product': products[0].id, 'quantity': 1},
            {'product': products[0].id, 'quantity': 2},
        ])
        assert order['line_count'] == 2

    def test_retry_is_refused_naming_the_order_and_writes_nothing(self, catalog, products):
        catalog.record_order(VENDOR, ORDER, lines=_lines(products))
        before = _counts(catalog)

        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=_lines(products))

        assert f'{VENDOR} order {ORDER} already exists' in refusal.value.message
        assert refusal.value.field == 'order_number'
        assert _counts(catalog) == before

    @pytest.mark.parametrize('change, message, field', [
        ({'unit_price': 'twelve'}, "Line 7: Not a price: 'twelve'", 'lines[6].unit_price'),
        ({'unit_price': '-1'}, 'Line 7: A price cannot be negative', 'lines[6].unit_price'),
        ({'quantity': 0}, 'Line 7: Purchase quantity must be greater than zero',
         'lines[6].quantity'),
        ({'product': 'WIT0000000000'}, 'Line 7: No product carries the code WIT0000000000',
         'lines[6].product'),
        ({'product': 999999}, 'Line 7: Product 999999 not found', 'lines[6].product'),
        ({'line_number': 1}, f'Line 7: Line 1 of {VENDOR} order {ORDER} is already another '
                             f'purchase', 'lines[6].line_number'),
        ({'line_number': 'x'}, "Line 7: The order line must be a whole number from 1: 'x'",
         'lines[6].line_number'),
        ({'bundle_label': 'Nope'}, f"Line 7: {VENDOR} order {ORDER} has no bundle 'Nope'",
         'lines[6].bundle_label'),
        ({'colour': 'red'}, 'Line 7: Unknown line field(s): colour', 'lines[6].colour'),
        ({'pack_size': '1.5'}, "Line 7: The pack size must be a whole number of items, one or "
                               "more: '1.5'", 'lines[6].pack_size'),
        ({'packs': -2, 'pack_size': 10}, 'Line 7: Purchase quantity must be greater than zero',
         'lines[6].packs'),
        ({'new_product': {'description': 'x'}},
         'Line 7: Give exactly one of product or new_product', 'lines[6].product'),
    ])
    def test_a_bad_line_seven_writes_nothing(self, catalog, products, change, message, field):
        lines = _lines(products, **{'6': change})
        # An inline product earlier in the order, which must not survive.
        lines[0] = {'new_product': {'description': 'Should not exist'}, 'quantity': 1}
        before = _counts(catalog)

        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=lines)

        assert refusal.value.message == message
        assert refusal.value.field == field
        assert _counts(catalog) == before

    def test_bad_inline_product_names_its_field(self, catalog, products):
        before = _counts(catalog)
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=[
                {'product': products[0].id, 'quantity': 1},
                {'new_product': {'description': 'Counted', 'quantity': -1}},
            ])
        assert refusal.value.message.startswith('Line 2: ')
        assert refusal.value.field == 'lines[1].new_product.quantity'
        assert _counts(catalog) == before

    def test_inline_identifier_refused_in_the_session_still_writes_nothing(self, catalog, products):
        before = _counts(catalog)
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=[
                {'new_product': {'description': 'Has a bad identifier',
                                 'identifiers': [{'id_type': 'NOT_A_TYPE', 'value': 'x'}]}},
            ])
        assert refusal.value.message.startswith('Line 1: ')
        assert refusal.value.field.startswith('lines[0].new_product.')
        assert _counts(catalog) == before

    @pytest.mark.parametrize('details, field', [
        ({'shipping': '-1'}, 'shipping'),
        ({'total': 12.5}, 'total'),
        ({'tax': 'lots'}, 'tax'),
        ({'bundles': [{'label': '', 'price': '1'}]}, 'bundles[0].label'),
        ({'bundles': [{'label': 'A'}, {'label': 'a'}]}, 'bundles[1].label'),
        ({'bundles': [{'label': 'A', 'price': '-3'}]}, 'bundles[0].price'),
        ({'discount': '1'}, 'discount'),
    ])
    def test_bad_details_are_refused_by_field(self, catalog, products, details, field):
        before = _counts(catalog)
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=_lines(products[:1]), details=details)
        assert refusal.value.field == field
        assert _counts(catalog) == before

    def test_a_bundle_no_line_names_is_refused(self, catalog, products):
        before = _counts(catalog)
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=_lines(products[:2]), details={
                'bundles': [{'label': 'Lonely', 'price': '5'}],
            })
        assert refusal.value.message == "Bundle 'Lonely' has no lines in it"
        assert _counts(catalog) == before

    @pytest.mark.parametrize('kwargs, field', [
        ({'vendor': ' ', 'order_number': ORDER}, 'vendor'),
        ({'vendor': VENDOR, 'order_number': ''}, 'order_number'),
    ])
    def test_vendor_and_number_are_required(self, catalog, products, kwargs, field):
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(lines=_lines(products[:1]), **kwargs)
        assert refusal.value.field == field

    def test_an_order_needs_lines(self, catalog):
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=[])
        assert refusal.value.field == 'lines'

    def test_no_details_means_no_row(self, catalog, products):
        order = catalog.record_order(VENDOR, ORDER, lines=_lines(products[:1]), details={
            'notes': '  ', 'total': None,
        })
        assert order['details'] is None
        assert _counts(catalog)[2] == 0


class TestAddOrderLines:
    def test_numbers_continue_after_the_highest(self, catalog, products):
        catalog.record_order(VENDOR, ORDER, order_date=ORDER_DATE, order_reference='PO-7',
                             lines=[{'product': products[0].id, 'quantity': 1, 'line_number': 4}])

        order = catalog.add_order_lines(VENDOR, ORDER, [
            {'product': products[1].id, 'quantity': 1},
            {'product': products[2].id, 'quantity': 1},
        ])

        assert [line['line_number'] for line in order['lines']] == [4, 5, 6]
        added = order['lines'][1]
        assert added['order_date'] == ORDER_DATE
        assert added['order_reference'] == 'PO-7'

    def test_a_taken_line_number_is_refused_and_nothing_written(self, catalog, products):
        catalog.record_order(VENDOR, ORDER, lines=_lines(products[:3]))
        before = _counts(catalog)

        with pytest.raises(ValidationError) as refusal:
            catalog.add_order_lines(VENDOR, ORDER, [
                {'new_product': {'description': 'Ghost'}, 'quantity': 1},
                {'product': products[3].id, 'quantity': 1, 'line_number': 2},
            ])

        assert refusal.value.message == (
            f'Line 2: Line 2 of {VENDOR} order {ORDER} is already another purchase'
        )
        assert refusal.value.field == 'lines[1].line_number'
        assert _counts(catalog) == before

    def test_adding_to_an_order_with_no_lines_is_refused(self, catalog, products):
        with pytest.raises(ItemNotFoundError):
            catalog.add_order_lines(VENDOR, 'NO-SUCH', _lines(products[:1]))

    def test_bundles_can_be_added_with_their_lines(self, catalog, products):
        catalog.record_order(VENDOR, ORDER, lines=_lines(products[:1]), details={'total': '5'})

        order = catalog.add_order_lines(
            VENDOR, ORDER,
            [{'product': products[1].id, 'bundle_label': 'Kit B'}],
            details={'bundles': [{'label': 'Kit B', 'price': '7.50'}]},
        )

        assert order['details']['total'] == Decimal('5.00')
        assert order['details']['bundles'] == [{'label': 'Kit B', 'price': Decimal('7.50')}]
        assert order['lines'][1]['bundle_label'] == 'Kit B'


class TestReadOrders:
    @pytest.fixture
    def orders(self, catalog, products):
        catalog.record_order(VENDOR, 'A-1', order_date=datetime(2026, 10, 1),
                             lines=_lines(products[:2]))
        catalog.record_order(VENDOR, 'A-2', order_date=datetime(2026, 10, 5),
                             lines=_lines(products[2:3]))
        catalog.record_order('Other Shop', 'B-1', order_date=datetime(2026, 10, 3),
                             lines=_lines(products[3:4]))
        done = catalog.get_order(VENDOR, 'A-2')['lines'][0]['purchase_id']
        catalog.receive_purchases([done])

    def test_filters_by_status_and_vendor(self, catalog, orders):
        assert [o['order_number'] for o in catalog.list_orders()] == ['A-2', 'B-1', 'A-1']
        assert [o['order_number'] for o in catalog.list_orders(status='open')] == ['B-1', 'A-1']
        assert [o['order_number'] for o in catalog.list_orders(status='complete')] == ['A-2']
        assert [o['order_number'] for o in
                catalog.list_orders(status='open', vendor='small shop')] == ['A-1']
        summary = catalog.list_orders(vendor='Other Shop')[0]
        assert summary == {
            'vendor': 'Other Shop', 'order_number': 'B-1',
            'order_date': datetime(2026, 10, 3), 'line_count': 1,
            'outstanding_count': 1, 'status': 'open',
        }

    def test_unknown_status_is_refused(self, catalog):
        with pytest.raises(ValidationError) as refusal:
            catalog.list_orders(status='closed')
        assert refusal.value.field == 'status'

    def test_get_order_without_details(self, catalog, orders):
        order = catalog.get_order(VENDOR, 'A-2')
        assert order['details'] is None
        assert order['status'] == 'complete'
        assert order['lines'][0]['received_date'] is not None

    def test_get_order_not_found(self, catalog, orders):
        with pytest.raises(ItemNotFoundError):
            catalog.get_order(VENDOR, 'NOPE')

    def test_purchase_lines_in_the_order_asked(self, catalog, orders):
        ids = [line['purchase_id'] for line in catalog.get_order(VENDOR, 'A-1')['lines']]
        lines = catalog.get_purchase_lines(list(reversed(ids)) + [999999])
        assert [line['purchase_id'] for line in lines] == list(reversed(ids))
        assert lines[0]['order_number'] == 'A-1'
