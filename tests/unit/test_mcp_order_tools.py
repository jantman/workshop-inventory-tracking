"""Order, purchase and receiving tools over MCP (072).

Author: Jason Antman, 2026.
"""

import pytest

from app.catalog_service import CatalogService
from app.mcp.order_tools import money_strings
from tests.unit.mcp_helpers import fails, ok

pytestmark = pytest.mark.unit


@pytest.fixture
def service(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def widget(service):
    return service.create_product(description='Widget')


@pytest.fixture
def gadget(service):
    return service.create_product(description='Gadget', quantity=3)


def _record(client, widget, gadget, **extra):
    return ok(client, 'record_order', {
        'vendor': 'Acme', 'order_number': 'A-1', 'order_date': '2026-11-01',
        'order_reference': 'shop',
        'lines': [
            {'product': widget.internal_code, 'quantity': 2, 'unit_price': 1.25},
            {'product': gadget.id, 'quantity': 1, 'unit_price': '4.10'},
        ],
        **extra,
    })['order']


def test_money_strings_converts_numbers_under_money_keys_only():
    assert money_strings({'unit_price': 1.5, 'quantity': 2,
                          'bundles': [{'label': 'B', 'price': 3}], 'total': None}) == {
        'unit_price': '1.5', 'quantity': 2, 'bundles': [{'label': 'B', 'price': '3'}],
        'total': None}


class TestRecordOrder:
    def test_records_lines_with_number_and_string_money(self, client, widget, gadget):
        order = _record(client, widget, gadget, details={'total': 6.6, 'shipping': '0.00'})
        assert (order['vendor'], order['order_number'], order['status']) == ('Acme', 'A-1', 'open')
        assert [line['unit_price'] for line in order['lines']] == ['1.25', '4.10']
        assert order['lines'][0]['product']['code'] == widget.internal_code
        assert order['order_date'].startswith('2026-11-01')
        assert order['details']['total'] == '6.60'

    def test_new_product_line(self, client, service):
        order = ok(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-2',
            'lines': [{'new_product': {'description': 'Fresh part', 'tags': ['new'],
                                       'identifiers': [{'type': 'MPN', 'value': 'FP-1'}]},
                       'quantity': 1, 'unit_price': '2'}],
        })['order']
        product_id = order['lines'][0]['product']['product_id']
        product = service.get_product(product_id)
        assert product.description == 'Fresh part'
        assert [t.name for t in product.tags] == ['new']

    def test_line_needs_exactly_one_product(self, client, widget):
        error = fails(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-3',
            'lines': [{'quantity': 1}]})['error']
        assert 'exactly one of product or new_product' in error
        fails(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-3',
            'lines': [{'product': widget.id, 'new_product': {'description': 'x'}}]})

    def test_duplicate_order_is_refused(self, client, widget, gadget):
        _record(client, widget, gadget)
        assert 'error' in fails(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-1',
            'lines': [{'product': widget.id, 'quantity': 1}]})

    def test_unknown_line_key_is_refused_by_the_schema(self, client, widget):
        error = fails(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-4',
            'lines': [{'product': widget.id, 'colour': 'red'}]})['error']
        assert 'colour' in error

    def test_float_free_refusal_of_a_bad_price(self, client, widget):
        fails(client, 'record_order', {
            'vendor': 'Acme', 'order_number': 'A-5',
            'lines': [{'product': widget.id, 'quantity': 1, 'unit_price': 'abc'}]})


class TestReadAndEdit:
    def test_add_lines_list_and_get(self, client, widget, gadget, service):
        _record(client, widget, gadget)
        order = ok(client, 'add_order_lines', {
            'vendor': 'Acme', 'order_number': 'A-1',
            'lines': [{'product': widget.id, 'quantity': 5, 'unit_price': 1}]})['order']
        assert order['line_count'] == 3
        assert order['lines'][-1]['order_reference'] == 'shop'

        listed = ok(client, 'list_orders', {'vendor': 'acme', 'status': 'open'})
        assert [o['order_number'] for o in listed['orders']] == ['A-1']
        assert ok(client, 'list_orders', {'status': 'complete'})['orders'] == []

        got = ok(client, 'get_order', {'vendor': 'Acme', 'order_number': 'A-1'})['order']
        assert got == order

    def test_add_lines_to_a_missing_order(self, client, widget):
        fails(client, 'add_order_lines', {'vendor': 'Acme', 'order_number': 'none',
                                          'lines': [{'product': widget.id}]})

    def test_get_missing_order(self, client):
        fails(client, 'get_order', {'vendor': 'Acme', 'order_number': 'none'})

    def test_edit_keeps_omitted_date_and_reference(self, client, widget, gadget):
        _record(client, widget, gadget)
        order = ok(client, 'edit_order', {'vendor': 'Acme', 'order_number': 'A-1',
                                          'new_order_number': 'A-1B',
                                          'details': {'notes': 'boxed'}})['order']
        assert order['order_number'] == 'A-1B'
        assert order['order_date'].startswith('2026-11-01')
        assert order['order_reference'] == 'shop'
        assert order['details']['notes'] == 'boxed'

    def test_edit_null_clears(self, client, widget, gadget):
        _record(client, widget, gadget)
        order = ok(client, 'edit_order', {'vendor': 'Acme', 'order_number': 'A-1',
                                          'order_reference': None, 'order_date': None})['order']
        assert order['order_reference'] is None
        assert order['order_date'] is None

    def test_edit_missing_order(self, client):
        fails(client, 'edit_order', {'vendor': 'Acme', 'order_number': 'none'})


class TestReceive:
    def test_receive_whole_order(self, client, widget, gadget):
        _record(client, widget, gadget)
        result = ok(client, 'receive_order', {'vendor': 'Acme', 'order_number': 'A-1'})
        assert (result['received'], result['skipped']) == (2, 0)
        assert {p['product_id'] for p in result['products']} == {widget.id, gadget.id}
        order = ok(client, 'get_order', {'vendor': 'Acme', 'order_number': 'A-1'})['order']
        assert order['status'] == 'complete'
        again = ok(client, 'receive_order', {'vendor': 'Acme', 'order_number': 'A-1'})
        assert (again['received'], again['skipped']) == (0, 2)

    def test_receive_line_with_count_and_location(self, client, widget, gadget):
        order = _record(client, widget, gadget)
        line = order['lines'][1]
        result = ok(client, 'receive_order', {
            'vendor': 'Acme', 'order_number': 'A-1',
            'lines': [{'purchase_id': line['purchase_id'], 'count': 9,
                       'location': 'Shelf 2', 'sub_location': 'Bin 4'}]})
        assert result['received'] == 1
        assert result['lines'][0]['count_set'] == 9
        assert result['lines'][0]['moved_to'] == {'location': 'Shelf 2', 'sub_location': 'Bin 4'}
        product = next(p for p in result['products'] if p['product_id'] == gadget.id)
        assert (product['quantity'], product['location']) == (9, 'Shelf 2')

    def test_receive_missing_order(self, client):
        fails(client, 'receive_order', {'vendor': 'Acme', 'order_number': 'none'})

    def test_receive_purchases_across_orders(self, client, widget, gadget, service):
        _record(client, widget, gadget)
        loose = service.record_purchase(widget.id, 'Other', quantity=1)
        outstanding = ok(client, 'list_outstanding_purchases', {})
        assert outstanding['total'] == 3
        assert [p['vendor'] for p in ok(client, 'list_outstanding_purchases',
                                        {'vendor': 'OTHER'})['purchases']] == ['Other']
        result = ok(client, 'receive_purchases', {'lines': [{'purchase_id': loose.id}]})
        assert result['received'] == 1
        assert ok(client, 'list_outstanding_purchases', {})['total'] == 2

    def test_receive_purchases_refuses_unknown(self, client):
        fails(client, 'receive_purchases', {'lines': [{'purchase_id': 999999}]})


class TestPurchases:
    def test_record_list_edit_delete(self, client, widget):
        purchase = ok(client, 'record_purchase', {
            'code': widget.internal_code, 'vendor': 'Acme', 'packs': 2, 'pack_size': 10,
            'pack_price': 3, 'order_number': 'P-9', 'order_date': '2026-10-01'})['purchase']
        assert (purchase['quantity'], purchase['unit_price']) == (20, '0.30')
        assert purchase['order_number'] == 'P-9'

        history = ok(client, 'list_purchases', {'product_id': widget.id})['purchases']
        assert [p['purchase_id'] for p in history] == [purchase['purchase_id']]

        edited = ok(client, 'edit_purchase', {
            'purchase_id': purchase['purchase_id'], 'notes': 'checked',
            'line_number': 2, 'unit_price': 0.35})['purchase']
        assert (edited['notes'], edited['line_number'], edited['unit_price']) == (
            'checked', 2, '0.35')
        cleared = ok(client, 'edit_purchase', {'purchase_id': purchase['purchase_id'],
                                               'notes': None})['purchase']
        assert cleared['notes'] is None

        deleted = ok(client, 'delete_purchase', {'purchase_id': purchase['purchase_id']})
        assert deleted == {'deleted': purchase['purchase_id'], 'product_id': widget.id,
                           'attachments_deleted': 0}
        assert ok(client, 'list_purchases', {'product_id': widget.id})['purchases'] == []

    def test_record_with_a_line_number(self, client, widget, service):
        first = ok(client, 'record_purchase', {
            'product_id': widget.id, 'vendor': 'Acme', 'order_number': 'P-9',
            'line_number': 4})['purchase']
        assert first['line_number'] == 4
        error = fails(client, 'record_purchase', {
            'product_id': widget.id, 'vendor': 'Acme', 'order_number': 'P-9',
            'line_number': 4})['error']
        assert 'Line 4 of Acme order P-9 is already another purchase' in error
        assert len(service.get_purchase_history(widget.id)) == 1

    def test_record_refusals(self, client, widget):
        fails(client, 'record_purchase', {'product_id': 999999, 'vendor': 'Acme'})
        fails(client, 'record_purchase', {'product_id': widget.id, 'vendor': ''})

    def test_edit_and_delete_missing(self, client):
        assert 'not found' in fails(client, 'edit_purchase',
                                    {'purchase_id': 999999, 'notes': 'x'})['error']
        assert 'No fields' in fails(client, 'edit_purchase', {'purchase_id': 1})['error']
        assert 'not found' in fails(client, 'delete_purchase', {'purchase_id': 999999})['error']
