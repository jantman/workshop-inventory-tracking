"""The JSON order, purchase, tag and category routes (feature 072, issue #229).

The claims under test: every route answers the contract's shape, refusals are
400 with the service's message and 404 for what does not exist, an order is
written whole or not at all, a retried create is refused, JSON numbers for
money reach the services as exact text, and a vendor with a slash in its name
is addressed correctly.

Author: Jason Antman, 2026.
"""

from decimal import Decimal

import pytest

from app.catalog_service import CatalogService
from app.database import Purchase

pytestmark = pytest.mark.unit

VENDOR = 'Small Shop'
SLASHED = 'A/B Supply'
ORDER = 'SS-1001'


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def products(catalog):
    return [catalog.create_product(description=f'Part {n}') for n in range(1, 4)]


def _purchase_count(catalog) -> int:
    with catalog.Session() as session:
        return session.query(Purchase).count()


def _order_body(products, vendor=VENDOR, number=ORDER, **extra):
    body = {
        'vendor': vendor,
        'order_number': number,
        'order_date': '2026-11-02',
        'order_reference': 'PO-7',
        'lines': [
            {'product': p.internal_code, 'quantity': n + 1, 'unit_price': 1.25 + n}
            for n, p in enumerate(products)
        ],
    }
    body.update(extra)
    return body


def _order_url(vendor=VENDOR, number=ORDER, suffix=''):
    return f'/api/orders/{vendor}/{number}{suffix}'


@pytest.fixture
def order(client, products):
    response = client.post('/api/orders', json=_order_body(products))
    assert response.status_code == 201, response.get_json()
    return response.get_json()['order']


class TestRecordOrder:
    def test_created_whole_with_money_as_exact_text(self, client, products):
        response = client.post('/api/orders', json=_order_body(
            products, details={'total': 10.5, 'shipping': 2, 'bundles': []},
        ))

        assert response.status_code == 201
        order = response.get_json()['order']
        assert order['line_count'] == 3
        assert order['status'] == 'open'
        assert order['order_date'].startswith('2026-11-02')
        assert Decimal(order['lines'][0]['unit_price']) == Decimal('1.25')
        assert Decimal(order['details']['total']) == Decimal('10.5')
        assert order['lines'][0]['product']['code'] == products[0].internal_code

    def test_a_retried_create_is_refused_and_writes_nothing(self, client, catalog, order, products):
        before = _purchase_count(catalog)

        response = client.post('/api/orders', json=_order_body(products))

        assert response.status_code == 400
        body = response.get_json()
        assert body['details']['field'] == 'order_number'
        assert _purchase_count(catalog) == before

    def test_a_bad_line_writes_nothing(self, client, catalog, products):
        body = _order_body(products)
        body['lines'][1]['product'] = 'WIT-NO-SUCH'

        response = client.post('/api/orders', json=body)

        assert response.status_code == 400
        assert 'Line 2' in response.get_json()['message']
        assert _purchase_count(catalog) == 0
        assert client.get('/api/orders').get_json()['orders'] == []

    def test_an_inline_new_product_is_created_with_the_order(self, client, products):
        body = _order_body(products[:1])
        body['lines'].append({'new_product': {'description': 'Brand new'}, 'quantity': 1})

        response = client.post('/api/orders', json=body)

        assert response.status_code == 201
        lines = response.get_json()['order']['lines']
        assert lines[1]['product']['description'] == 'Brand new'

    def test_an_unknown_field_is_refused_by_name(self, client, products):
        response = client.post('/api/orders', json=_order_body(products, colour='red'))

        assert response.status_code == 400
        assert 'colour' in response.get_json()['message']

    def test_a_body_that_is_not_an_object_is_refused(self, client):
        response = client.post('/api/orders', json=[1, 2])
        assert response.status_code == 400


class TestReadOrders:
    def test_list_and_filter(self, client, order):
        orders = client.get('/api/orders').get_json()['orders']
        assert [(o['vendor'], o['order_number']) for o in orders] == [(VENDOR, ORDER)]

        assert client.get('/api/orders?status=complete').get_json()['orders'] == []
        assert len(client.get('/api/orders?vendor=small shop').get_json()['orders']) == 1

    def test_a_bad_status_is_refused(self, client):
        response = client.get('/api/orders?status=pending')
        assert response.status_code == 400
        assert response.get_json()['details']['field'] == 'status'

    def test_get_one(self, client, order):
        response = client.get(_order_url())
        assert response.status_code == 200
        assert response.get_json()['order']['order_reference'] == 'PO-7'

    def test_get_unknown_is_404(self, client):
        assert client.get(_order_url(number='NOPE')).status_code == 404


class TestUpdateOrder:
    def test_omitted_date_and_reference_are_kept(self, client, order):
        response = client.patch(_order_url(), json={'details': {'notes': 'Paid'}})

        assert response.status_code == 200
        updated = response.get_json()['order']
        assert updated['order_date'] == order['order_date']
        assert updated['order_reference'] == 'PO-7'
        assert updated['details']['notes'] == 'Paid'

    def test_explicit_null_clears(self, client, order):
        response = client.patch(_order_url(), json={'order_reference': None})

        assert response.status_code == 200
        updated = response.get_json()['order']
        assert updated['order_reference'] is None
        assert updated['order_date'] == order['order_date']

    def test_renumber(self, client, order):
        response = client.patch(_order_url(), json={'order_number': 'SS-2002'})

        assert response.status_code == 200
        assert response.get_json()['order']['order_number'] == 'SS-2002'
        assert client.get(_order_url(number='SS-2002')).status_code == 200
        assert client.get(_order_url()).status_code == 404

    def test_unknown_order_is_404(self, client):
        assert client.patch(_order_url(number='NOPE'), json={}).status_code == 404

    def test_a_refusal_is_400(self, client, order):
        response = client.patch(_order_url(), json={'order_date': 'not a date'})
        assert response.status_code == 400


class TestAddLines:
    def test_lines_are_added(self, client, order, catalog):
        extra = catalog.create_product(description='Part 4')

        response = client.post(_order_url(suffix='/lines'), json={
            'lines': [{'product': extra.id, 'quantity': 2, 'unit_price': 3}],
        })

        assert response.status_code == 201
        lines = response.get_json()['order']['lines']
        assert len(lines) == 4
        assert lines[-1]['line_number'] == 4
        assert Decimal(lines[-1]['unit_price']) == Decimal('3')

    def test_a_bad_line_writes_nothing(self, client, order, catalog):
        before = _purchase_count(catalog)

        response = client.post(_order_url(suffix='/lines'), json={
            'lines': [{'product': order['lines'][0]['product']['code'], 'quantity': 1},
                      {'quantity': 1}],
        })

        assert response.status_code == 400
        assert 'Line 2' in response.get_json()['message']
        assert _purchase_count(catalog) == before

    def test_unknown_order_is_404(self, client, products):
        response = client.post(_order_url(number='NOPE', suffix='/lines'), json={
            'lines': [{'product': products[0].id}],
        })
        assert response.status_code == 404


class TestReceiveOrder:
    def test_receive_everything(self, client, order):
        response = client.post(_order_url(suffix='/receive'), json={'received_date': '2026-11-05'})

        assert response.status_code == 200
        result = response.get_json()
        assert result['received'] == 3
        assert {p['id'] for p in result['products']} == {
            line['product']['product_id'] for line in order['lines']
        }
        assert client.get(_order_url()).get_json()['order']['status'] == 'complete'

    def test_receive_one_line(self, client, order):
        purchase_id = order['lines'][0]['purchase_id']

        response = client.post(_order_url(suffix='/receive'), json={
            'lines': [{'purchase_id': purchase_id, 'quantity': 1}],
        })

        assert response.status_code == 200
        assert response.get_json()['received'] == 1
        assert client.get(_order_url()).get_json()['order']['outstanding_count'] == 2

    def test_unknown_order_is_404(self, client):
        assert client.post(_order_url(number='NOPE', suffix='/receive'), json={}).status_code == 404


class TestVendorWithASlash:
    """``<path:vendor>`` must not swallow the order number or the suffix"""

    def test_every_order_route(self, client, products, catalog):
        created = client.post('/api/orders', json=_order_body(products[:1], vendor=SLASHED))
        assert created.status_code == 201

        got = client.get(_order_url(SLASHED))
        assert got.status_code == 200
        assert got.get_json()['order']['vendor'] == SLASHED

        patched = client.patch(_order_url(SLASHED), json={'order_reference': 'PO-9'})
        assert patched.status_code == 200
        assert patched.get_json()['order']['order_reference'] == 'PO-9'

        added = client.post(_order_url(SLASHED, suffix='/lines'), json={
            'lines': [{'product': products[1].id, 'quantity': 1}],
        })
        assert added.status_code == 201
        assert added.get_json()['order']['line_count'] == 2

        received = client.post(_order_url(SLASHED, suffix='/receive'), json={})
        assert received.status_code == 200
        assert received.get_json()['received'] == 2


class TestPurchases:
    def test_list_a_products_purchases(self, client, order, products):
        response = client.get(f'/api/products/{products[0].id}/purchases')

        assert response.status_code == 200
        purchases = response.get_json()['purchases']
        assert [p['order_number'] for p in purchases] == [ORDER]

    def test_list_for_an_unknown_product_is_404(self, client):
        assert client.get('/api/products/999999/purchases').status_code == 404

    def test_record_a_purchase(self, client, products):
        response = client.post(f'/api/products/{products[0].id}/purchases', json={
            'vendor': 'Hardware Store', 'quantity': 4, 'unit_price': 0.5,
            'order_date': '2026-10-01', 'notes': 'Walk-in',
        })

        assert response.status_code == 201
        purchase = response.get_json()['purchase']
        assert purchase['vendor'] == 'Hardware Store'
        assert purchase['quantity'] == 4
        assert Decimal(purchase['unit_price']) == Decimal('0.5')

    def test_record_with_packs(self, client, products):
        response = client.post(f'/api/products/{products[0].id}/purchases', json={
            'vendor': 'Hardware Store', 'packs': 2, 'pack_size': 10, 'pack_price': 5,
        })

        assert response.status_code == 201
        purchase = response.get_json()['purchase']
        assert purchase['quantity'] == 20
        assert purchase['pack_size'] == 10

    def test_record_with_an_order_line_number(self, client, products):
        response = client.post(f'/api/products/{products[0].id}/purchases', json={
            'vendor': 'Hardware Store', 'supplier_order_reference': 'HS-1',
            'order_line_number': 3,
        })

        assert response.status_code == 201
        assert response.get_json()['purchase']['line_number'] == 3

    def test_a_clashing_line_number_writes_nothing(self, client, catalog, order, products):
        before = _purchase_count(catalog)

        response = client.post(f'/api/products/{products[0].id}/purchases', json={
            'vendor': VENDOR, 'supplier_order_reference': ORDER, 'order_line_number': 1,
        })

        assert response.status_code == 400
        assert response.get_json()['details']['field'] == 'order_line_number'
        assert _purchase_count(catalog) == before

    def test_a_missing_vendor_is_refused(self, client, catalog, products):
        response = client.post(f'/api/products/{products[0].id}/purchases', json={'quantity': 1})

        assert response.status_code == 400
        assert _purchase_count(catalog) == 0

    def test_record_for_an_unknown_product_is_404(self, client):
        response = client.post('/api/products/999999/purchases', json={'vendor': 'X'})
        assert response.status_code == 404

    def test_get_one(self, client, order):
        purchase_id = order['lines'][1]['purchase_id']

        response = client.get(f'/api/purchases/{purchase_id}')

        assert response.status_code == 200
        assert response.get_json()['purchase']['purchase_id'] == purchase_id

    def test_get_unknown_is_404(self, client):
        assert client.get('/api/purchases/999999').status_code == 404

    def test_patch(self, client, order):
        purchase_id = order['lines'][0]['purchase_id']

        response = client.patch(f'/api/purchases/{purchase_id}', json={
            'unit_price': 2.5, 'notes': 'Corrected',
        })

        assert response.status_code == 200
        purchase = response.get_json()['purchase']
        assert Decimal(purchase['unit_price']) == Decimal('2.5')
        assert purchase['notes'] == 'Corrected'
        assert purchase['quantity'] == 1

    def test_patch_null_clears_and_absent_leaves(self, client, order):
        purchase_id = order['lines'][0]['purchase_id']
        client.patch(f'/api/purchases/{purchase_id}', json={'notes': 'Keep me?'})

        response = client.patch(f'/api/purchases/{purchase_id}', json={'notes': None})

        assert response.status_code == 200
        purchase = response.get_json()['purchase']
        assert purchase['notes'] is None
        assert purchase['quantity'] == 1

    def test_record_with_a_listing_url(self, client, products):
        response = client.post(f'/api/products/{products[0].id}/purchases', json={
            'vendor': 'Hardware Store', 'listing_url': 'https://example.com/item/1',
        })

        assert response.status_code == 201
        assert response.get_json()['purchase']['listing_url'] == 'https://example.com/item/1'

    def test_patch_refusal_and_unknown(self, client, order):
        purchase_id = order['lines'][0]['purchase_id']
        assert client.patch(
            f'/api/purchases/{purchase_id}', json={'quantity': -3}
        ).status_code == 400
        assert client.patch(f'/api/purchases/{purchase_id}', json={'bogus': 1}).status_code == 400
        assert client.patch('/api/purchases/999999', json={'notes': 'x'}).status_code == 404

    def test_delete(self, client, catalog, order, products):
        purchase_id = order['lines'][0]['purchase_id']

        response = client.delete(f'/api/purchases/{purchase_id}')

        assert response.status_code == 200
        body = response.get_json()
        assert body == {'success': True, 'attachments_deleted': 0, 'product_id': products[0].id}
        assert client.get(f'/api/purchases/{purchase_id}').status_code == 404

    def test_delete_unknown_is_404(self, client):
        assert client.delete('/api/purchases/999999').status_code == 404

    def test_outstanding(self, client, order):
        response = client.get('/api/purchases/outstanding')

        assert response.status_code == 200
        ids = {p['purchase_id'] for p in response.get_json()['purchases']}
        assert ids == {line['purchase_id'] for line in order['lines']}

    def test_receive_by_id_across_orders(self, client, order):
        ids = [line['purchase_id'] for line in order['lines'][:2]]

        response = client.post('/api/purchases/receive', json={
            'received_date': '2026-11-05',
            'lines': [{'purchase_id': pid} for pid in ids],
        })

        assert response.status_code == 200
        assert response.get_json()['received'] == 2
        outstanding = client.get('/api/purchases/outstanding').get_json()['purchases']
        assert [p['purchase_id'] for p in outstanding] == [order['lines'][2]['purchase_id']]

    def test_receive_refusal_writes_nothing(self, client, order):
        response = client.post('/api/purchases/receive', json={
            'lines': [{'purchase_id': order['lines'][0]['purchase_id']},
                      {'purchase_id': 999999}],
        })

        assert response.status_code in (400, 404)
        assert len(client.get('/api/purchases/outstanding').get_json()['purchases']) == 3


class TestTagsAndCategories:
    @pytest.fixture
    def tagged(self, catalog):
        catalog.create_product(description='A', tags=['metric'], category_path='Fasteners/Screws')
        catalog.create_product(description='B', tags=['metric', 'brass'])

    def test_tag_counts(self, client, tagged):
        response = client.get('/api/tags/counts')

        assert response.status_code == 200
        assert response.get_json()['tags'] == [
            {'name': 'brass', 'count': 1}, {'name': 'metric', 'count': 2},
        ]

    def test_rename_tag(self, client, tagged):
        response = client.post('/api/tags/rename', json={'old_name': 'metric', 'new_name': 'si'})

        assert response.status_code == 200
        body = response.get_json()
        assert body['to'] == 'si'
        assert body['products'] == 2
        assert body['merged'] is False

    def test_rename_unknown_tag_is_refused(self, client, tagged):
        response = client.post('/api/tags/rename', json={'old_name': 'nope', 'new_name': 'x'})
        assert response.status_code == 400

    def test_rename_category(self, client, tagged):
        response = client.post('/api/categories/rename', json={
            'old_path': 'Fasteners', 'new_path': 'Hardware',
        })

        assert response.status_code == 200
        body = response.get_json()
        assert body['to'] == 'hardware'
        assert body['products'] == 1

    def test_rename_unknown_category_is_refused(self, client, tagged):
        response = client.post('/api/categories/rename', json={
            'old_path': 'Nope', 'new_path': 'Hardware',
        })
        assert response.status_code == 400
