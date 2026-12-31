"""CSRF with protection ON: 072's JSON write routes need no token, forms still do.

The rest of the suite runs with ``WTF_CSRF_ENABLED = False``, so it cannot see
whether a route is exempt. These build the app with CSRF enabled -- the
production setting -- and send no token at all. Every JSON write route that
072 added or extended must still succeed; the HTML form routes must still
refuse with Flask-WTF's 400.

The attachment and item photo upload routes take a multipart body as well as
JSON, and need no token for either.

Author: Jason Antman, 2026.
"""

import base64
import io
import re

import pytest
from PIL import Image

from app import create_app
from app.catalog_service import CatalogService
from app.database import InventoryItem
from tests.test_config import TestConfig

pytestmark = pytest.mark.unit

VENDOR = 'A/B Supply'
ORDER = 'AB-1'


class CsrfEnabledConfig(TestConfig):
    WTF_CSRF_ENABLED = True


@pytest.fixture
def csrf_client(test_storage):
    app = create_app(CsrfEnabledConfig, storage_backend=test_storage)
    with app.app_context():
        yield app.test_client()


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def product(catalog):
    return catalog.create_product(description='Blue widget', tags=['blue'],
                                  category_path='Widgets')


@pytest.fixture
def order(csrf_client, product):
    response = csrf_client.post('/api/orders', json={
        'vendor': VENDOR, 'order_number': ORDER,
        'lines': [{'product': product.id, 'quantity': 2, 'unit_price': 1.5}],
    })
    assert response.status_code == 201
    return response.get_json()['order']


def png_bytes(colour=(0, 0, 0)) -> bytes:
    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), colour).save(buffer, format='PNG')
    return buffer.getvalue()


def upload(content: bytes, filename: str = 'a.png') -> dict:
    """A multipart body with one ``file`` part, as ``curl -F file=@...`` sends."""
    return {'file': (io.BytesIO(content), filename)}


def refused_for_csrf(response) -> bool:
    return response.status_code == 400 and b'CSRF' in response.data


@pytest.fixture
def token(csrf_client) -> str:
    """The token base.html's meta tag carries, for this client's session."""
    body = csrf_client.get('/products').data.decode()
    match = re.search(r'name="csrf-token" content="([^"]+)"', body)
    assert match
    return match.group(1)


@pytest.fixture
def item(test_storage) -> str:
    session = test_storage._get_session()
    try:
        session.add(InventoryItem(ja_id='JA000001', active=True, item_type='Bar',
                                  shape='Round', material='Steel', location='Bin A'))
        session.commit()
    finally:
        session.close()
    return 'JA000001'


class TestJsonWritesNeedNoToken:
    def test_order_routes(self, csrf_client, catalog, order, product):
        extra = catalog.create_product(description='Extra')
        base = f'/api/orders/{VENDOR}/{ORDER}'

        assert csrf_client.patch(base, json={'order_reference': 'PO-1'}).status_code == 200
        assert csrf_client.post(f'{base}/lines', json={
            'lines': [{'product': extra.id, 'quantity': 1}],
        }).status_code == 201
        assert csrf_client.post(f'{base}/receive', json={}).status_code == 200

    def test_purchase_routes(self, csrf_client, order, product):
        created = csrf_client.post(f'/api/products/{product.id}/purchases',
                                   json={'vendor': 'Store', 'quantity': 1})
        assert created.status_code == 201
        purchase_id = created.get_json()['purchase']['purchase_id']

        assert csrf_client.patch(f'/api/purchases/{purchase_id}',
                                 json={'notes': 'x'}).status_code == 200
        assert csrf_client.post('/api/purchases/receive', json={
            'lines': [{'purchase_id': purchase_id}],
        }).status_code == 200
        assert csrf_client.delete(f'/api/purchases/{purchase_id}').status_code == 200

    @pytest.mark.parametrize('owner', ['products', 'purchases'])
    def test_attachment_routes(self, csrf_client, order, product, owner):
        owner_id = product.id if owner == 'products' else order['lines'][0]['purchase_id']
        base = f'/api/{owner}/{owner_id}/attachments'

        by_multipart = csrf_client.post(base, data=upload(png_bytes()),
                                        content_type='multipart/form-data')
        assert by_multipart.status_code == 201
        stored_id = by_multipart.get_json()['attachment']['id']

        again = csrf_client.post(base, data=upload(png_bytes()),
                                 content_type='multipart/form-data')
        assert again.status_code == 200
        assert again.get_json()['results'][0]['outcome'] == 'duplicate'

        by_json = csrf_client.post(base, json={'files': [{
            'filename': 'b.png',
            'content_base64': base64.b64encode(png_bytes((9, 9, 9))).decode(),
        }]})
        assert by_json.status_code == 201

        ids = [a['attachment_id'] for a in csrf_client.get(base).get_json()['attachments']]
        assert stored_id in ids and len(ids) == 2
        assert csrf_client.put(f'{base}/order',
                               json={'attachment_ids': ids[::-1]}).status_code == 200
        assert csrf_client.delete(f'/api/attachments/{ids[0]}').status_code == 204

    def test_identifier_routes(self, csrf_client, product):
        added = csrf_client.post(f'/api/products/{product.id}/identifiers',
                                 json={'id_type': 'MPN', 'value': 'ACME-1'})
        assert added.status_code == 201
        identifier_id = added.get_json()['identifier']['id']
        assert csrf_client.delete(
            f'/api/products/{product.id}/identifiers/{identifier_id}'
        ).status_code == 204

    def test_product_delete(self, csrf_client, product):
        assert csrf_client.delete(f'/api/products/{product.id}').status_code == 200

    def test_scan(self, csrf_client, product):
        response = csrf_client.post('/api/scan', json={'scan': product.internal_code})
        assert response.status_code == 200

    def test_tag_and_category_rename(self, csrf_client, product):
        assert csrf_client.post('/api/tags/rename', json={
            'old_name': 'blue', 'new_name': 'azure',
        }).status_code == 200
        assert csrf_client.post('/api/categories/rename', json={
            'old_path': 'Widgets', 'new_path': 'Gadgets',
        }).status_code == 200

    def test_item_photos_json_and_status(self, csrf_client, item):
        photos = csrf_client.post('/api/items/JA000001/photos', json={'files': [{
            'filename': 'p.png', 'content_base64': base64.b64encode(png_bytes()).decode(),
        }]})
        assert photos.status_code == 201
        assert csrf_client.patch('/api/inventory/JA000001/status',
                                 json={'active': False}).status_code == 200


class TestFormsStillRefuseWithoutAToken:
    def test_record_a_purchase_form(self, csrf_client, product):
        response = csrf_client.post(f'/products/{product.id}/purchases/new',
                                    data={'vendor': 'Store'})
        assert refused_for_csrf(response)

    def test_product_delete_form(self, csrf_client, catalog, product):
        response = csrf_client.post(f'/products/{product.id}/delete')
        assert refused_for_csrf(response)
        assert catalog.get_product(product.id) is not None

    def test_order_edit_form(self, csrf_client, order):
        response = csrf_client.post(f'/products/orders/{VENDOR}/{ORDER}/edit',
                                    data={'order_number': 'AB-2'})
        assert refused_for_csrf(response)

    def test_order_receive_form(self, csrf_client, order):
        response = csrf_client.post(f'/products/orders/{VENDOR}/{ORDER}/receive', data={
            'purchase_id': str(order['lines'][0]['purchase_id']),
        })
        assert refused_for_csrf(response)

    def test_outstanding_receive_form(self, csrf_client, order):
        response = csrf_client.post('/products/outstanding/receive', data={
            'purchase_id': str(order['lines'][0]['purchase_id']),
        })
        assert refused_for_csrf(response)

    def test_and_the_order_is_untouched(self, csrf_client, order):
        csrf_client.post(f'/products/orders/{VENDOR}/{ORDER}/edit', data={'order_number': 'AB-2'})
        got = csrf_client.get(f'/api/orders/{VENDOR}/{ORDER}').get_json()['order']
        assert got['outstanding_count'] == 1


class TestMultipartUploadsNeedNoToken:
    """The upload routes are exempt for multipart as they are for JSON: a
    script posts a local file with no token. The pages still send theirs."""

    @pytest.mark.parametrize('owner', ['products', 'purchases'])
    def test_an_attachment_upload_may_still_carry_one(self, csrf_client, token, order,
                                                      product, owner):
        owner_id = product.id if owner == 'products' else order['lines'][0]['purchase_id']
        with_token = csrf_client.post(
            f'/api/{owner}/{owner_id}/attachments', data=upload(png_bytes()),
            content_type='multipart/form-data', headers={'X-CSRFToken': token},
        )
        assert with_token.status_code == 201

    @pytest.mark.parametrize('field', ['file', 'photo'])
    def test_item_photo_upload(self, csrf_client, item, field):
        url = f'/api/items/{item}/photos'
        without = csrf_client.post(url, data={field: (io.BytesIO(png_bytes()), 'p.png')},
                                   content_type='multipart/form-data')
        assert without.status_code == 200
        assert len(csrf_client.get(url).get_json()['photos']) == 1

    def test_an_item_photo_upload_may_still_carry_one(self, csrf_client, token, item):
        with_token = csrf_client.post(
            f'/api/items/{item}/photos',
            data={'photo': (io.BytesIO(png_bytes()), 'p.png')},
            content_type='multipart/form-data', headers={'X-CSRFToken': token},
        )
        assert with_token.status_code == 200


class TestJsonWritesRefuseOtherBodies:
    """What a cross-site page can send without a preflight -- an empty body, a
    form, text/plain -- is refused by the exempt JSON routes."""

    def test_an_empty_post_does_not_receive_the_order(self, csrf_client, order):
        response = csrf_client.post(f'/api/orders/{VENDOR}/{ORDER}/receive')
        assert response.status_code == 400
        got = csrf_client.get(f'/api/orders/{VENDOR}/{ORDER}').get_json()['order']
        assert got['outstanding_count'] == 1

    def test_a_form_post_is_refused(self, csrf_client, order):
        response = csrf_client.post(f'/api/orders/{VENDOR}/{ORDER}/receive',
                                    data={'received_date': '2026-01-01'})
        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_text_plain_json_is_refused(self, csrf_client, product):
        response = csrf_client.post(
            '/api/orders', data='{"vendor": "X", "order_number": "1", "lines": '
            f'[{{"product": {product.id}, "quantity": 1}}]}}',
            content_type='text/plain',
        )
        assert response.status_code == 400
        assert csrf_client.get('/api/orders/X/1').status_code == 404

    def test_an_empty_json_body_still_means_no_fields(self, csrf_client, order):
        response = csrf_client.post(f'/api/orders/{VENDOR}/{ORDER}/receive',
                                    data='', content_type='application/json')
        assert response.status_code == 200


def test_csrf_tokens_do_not_expire_within_the_session() -> None:
    """A long-open page (the handheld's photo page) must still be able to upload."""
    from config import Config
    assert Config.WTF_CSRF_TIME_LIMIT is None
