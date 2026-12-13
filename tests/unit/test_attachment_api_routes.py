"""The JSON attachment and item photo routes, and the item status route (072).

The claims under test: an upload takes one or many multipart files, URLs or
base64 content, reports each entry's outcome, answers 201/400/200 by what was
stored, keeps the product page's ``attachment`` field for a single multipart
file, lists and reorders in display order, and answers 404 for an owner that
does not exist. ``requests.get`` is patched: the unit suite blocks the network.

Author: Jason Antman, 2026.
"""

import base64
import io
from unittest.mock import patch

import pytest
from PIL import Image

from app.catalog_service import CatalogService
from app.database import InventoryItem
from app.exceptions import StorageError
from app.mariadb_inventory_service import InventoryService

pytestmark = pytest.mark.unit

BASE = 'https://vendor.example/'


def png_bytes(colour=(10, 120, 200)) -> bytes:
    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), colour).save(buffer, format='PNG')
    return buffer.getvalue()


class FakeResponse:
    def __init__(self, content=b'', status_code=200, content_type='image/png'):
        self.content = content
        self.status_code = status_code
        self.headers = {'Content-Type': content_type}


def fake_get(responses):
    def get(url, **kwargs):
        answer = responses[url]
        if isinstance(answer, Exception):
            raise answer
        return answer
    return get


@pytest.fixture
def item_storage(test_storage):
    """Storage holding one committed active item, JA000001."""
    session = test_storage._get_session()
    try:
        session.add(InventoryItem(
            ja_id='JA000001', active=True, item_type='Bar', shape='Round',
            material='Steel', location='Bin A',
        ))
        session.commit()
    finally:
        session.close()
    return test_storage


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def product(catalog):
    return catalog.create_product(description='Spec-sheet part')


@pytest.fixture
def purchase(catalog, product):
    return catalog.record_purchase(product.id, 'Small Shop', quantity=1)


def multipart(client, url, *files):
    return client.post(
        url,
        data={'file': [(io.BytesIO(data), name) for data, name in files]},
        content_type='multipart/form-data',
    )


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class TestListAttachments:
    def test_empty_list(self, client, product, purchase):
        assert client.get(f'/api/products/{product.id}/attachments').get_json()['attachments'] == []
        assert client.get(f'/api/purchases/{purchase.id}/attachments').get_json()['attachments'] == []

    def test_unknown_owner_is_404(self, client):
        assert client.get('/api/products/999999/attachments').status_code == 404
        assert client.get('/api/purchases/999999/attachments').status_code == 404


class TestMultipartUpload:
    def test_single_file_keeps_the_old_answer(self, client, product):
        response = multipart(client, f'/api/products/{product.id}/attachments',
                             (png_bytes(), 'datasheet.png'))

        assert response.status_code == 201
        body = response.get_json()
        assert body['success'] is True
        assert body['attachment']['id'] == body['attachments'][0]['attachment_id']
        assert body['results'][0]['outcome'] == 'stored'
        assert body['results'][0]['attachment']['filename'] == 'datasheet.png'
        assert 'stored' not in body['results'][0]
        assert body['attachments'][0]['url'] == f"/api/photos/{body['attachments'][0]['photo_id']}"

    def test_several_files(self, client, product):
        response = multipart(client, f'/api/products/{product.id}/attachments',
                             (png_bytes((1, 2, 3)), 'a.png'), (png_bytes((4, 5, 6)), 'b.png'))

        assert response.status_code == 201
        body = response.get_json()
        assert 'attachment' not in body
        assert [r['outcome'] for r in body['results']] == ['stored', 'stored']
        assert [a['filename'] for a in body['attachments']] == ['a.png', 'b.png']

    def test_all_duplicates_is_200(self, client, product):
        url = f'/api/products/{product.id}/attachments'
        multipart(client, url, (png_bytes(), 'a.png'))

        response = multipart(client, url, (png_bytes(), 'again.png'))

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['results'][0]['outcome'] == 'duplicate'
        assert len(body['attachments']) == 1

    def test_nothing_stored_and_a_refusal_is_400(self, client, product):
        response = multipart(client, f'/api/products/{product.id}/attachments',
                             (b'plain text', 'notes.txt'))

        assert response.status_code == 400
        body = response.get_json()
        assert body['success'] is False
        assert body['error']
        assert body['results'][0]['outcome'] == 'refused'
        assert body['attachments'] == []

    def test_no_file_is_400(self, client, product):
        response = client.post(f'/api/products/{product.id}/attachments',
                               data={'other': 'x'}, content_type='multipart/form-data')
        assert response.status_code == 400

    def test_purchase_upload(self, client, purchase):
        response = multipart(client, f'/api/purchases/{purchase.id}/attachments',
                             (png_bytes(), 'receipt.png'))

        assert response.status_code == 201
        assert len(client.get(
            f'/api/purchases/{purchase.id}/attachments'
        ).get_json()['attachments']) == 1

    def test_unknown_owner_is_404(self, client):
        assert multipart(client, '/api/products/999999/attachments',
                         (png_bytes(), 'a.png')).status_code == 404
        assert multipart(client, '/api/purchases/999999/attachments',
                         (png_bytes(), 'a.png')).status_code == 404


class TestJsonUpload:
    def test_urls_and_files_each_get_an_outcome(self, client, product):
        responses = {
            f'{BASE}one.png': FakeResponse(png_bytes((9, 9, 9))),
            f'{BASE}missing.png': FakeResponse(b'', status_code=404),
        }
        with patch('app.services.listing_images.requests.get', side_effect=fake_get(responses)):
            response = client.post(f'/api/products/{product.id}/attachments', json={
                'urls': [f'{BASE}one.png', f'{BASE}missing.png'],
                'files': [{'filename': 'two.png', 'content_base64': b64(png_bytes((8, 8, 8)))}],
            })

        assert response.status_code == 201
        body = response.get_json()
        assert [r['outcome'] for r in body['results']] == ['stored', 'refused', 'stored']
        assert body['results'][1]['reason']
        assert 'attachment' not in body
        assert len(body['attachments']) == 2

    def test_all_refused_is_400(self, client, product):
        response = client.post(f'/api/products/{product.id}/attachments', json={
            'files': [{'filename': 'bad.png', 'content_base64': 'not base64!!'}],
        })

        assert response.status_code == 400
        assert response.get_json()['results'][0]['outcome'] == 'refused'

    def test_an_empty_body_is_refused(self, client, product):
        response = client.post(f'/api/products/{product.id}/attachments', json={})
        assert response.status_code == 400
        assert response.get_json()['details']['field'] == 'urls'

    def test_purchase_json(self, client, purchase):
        response = client.post(f'/api/purchases/{purchase.id}/attachments', json={
            'files': [{'filename': 'r.png', 'content_base64': b64(png_bytes())}],
        })
        assert response.status_code == 201


class TestReorderAndDelete:
    @pytest.fixture
    def three(self, client, product):
        body = multipart(client, f'/api/products/{product.id}/attachments',
                         (png_bytes((1, 1, 1)), 'a.png'), (png_bytes((2, 2, 2)), 'b.png'),
                         (png_bytes((3, 3, 3)), 'c.png')).get_json()
        return [a['attachment_id'] for a in body['attachments']]

    def test_reorder(self, client, product, three):
        wanted = list(reversed(three))

        response = client.put(f'/api/products/{product.id}/attachments/order',
                              json={'attachment_ids': wanted})

        assert response.status_code == 200
        assert [a['attachment_id'] for a in response.get_json()['attachments']] == wanted
        listed = client.get(f'/api/products/{product.id}/attachments').get_json()['attachments']
        assert [a['attachment_id'] for a in listed] == wanted

    def test_an_incomplete_list_is_refused(self, client, product, three):
        response = client.put(f'/api/products/{product.id}/attachments/order',
                              json={'attachment_ids': three[:2]})
        assert response.status_code == 400

    def test_unknown_owner_is_404(self, client):
        assert client.put('/api/products/999999/attachments/order',
                          json={'attachment_ids': []}).status_code == 404
        assert client.put('/api/purchases/999999/attachments/order',
                          json={'attachment_ids': []}).status_code == 404

    def test_delete(self, client, three):
        assert client.delete(f'/api/attachments/{three[0]}').status_code == 204
        assert client.delete(f'/api/attachments/{three[0]}').status_code == 404


class TestItemPhotosJson:
    JA_ID = 'JA000001'

    def test_files_and_urls(self, client, item_storage):
        responses = {f'{BASE}p.png': FakeResponse(png_bytes((7, 7, 7)))}
        with patch('app.services.listing_images.requests.get', side_effect=fake_get(responses)):
            response = client.post(f'/api/items/{self.JA_ID}/photos', json={
                'urls': [f'{BASE}p.png'],
                'files': [{'filename': 'x.png', 'content_base64': b64(png_bytes())}],
            })

        assert response.status_code == 201
        body = response.get_json()
        assert [r['outcome'] for r in body['results']] == ['stored', 'stored']
        assert len(body['photos']) == 2
        # data-model.md EntryOutcome: a stored item photo is under ``photo``.
        assert all('photo' in r and 'stored' not in r for r in body['results'])

    def test_unknown_item_is_400_with_results(self, client):
        response = client.post('/api/items/JA999999/photos', json={
            'files': [{'filename': 'x.png', 'content_base64': b64(png_bytes())}],
        })

        assert response.status_code == 400
        assert response.get_json()['results'][0]['outcome'] == 'refused'

    def test_empty_json_is_refused(self, client, item_storage):
        assert client.post(f'/api/items/{self.JA_ID}/photos', json={}).status_code == 400

    def test_multipart_is_unchanged(self, client, item_storage):
        response = client.post(
            f'/api/items/{self.JA_ID}/photos',
            data={'file': (io.BytesIO(png_bytes()), 'm.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert 'photo' in body


class TestItemStatusRoute:
    JA_ID = 'JA000001'
    URL = f'/api/inventory/{JA_ID}/status'

    def test_deactivate_and_activate(self, client, item_storage):
        response = client.patch(self.URL, json={'active': False})
        assert response.status_code == 200
        assert response.get_json() == {
            'success': True, 'message': f'Item {self.JA_ID} deactivated successfully',
            'active': False,
        }
        assert InventoryService(item_storage).get_canonical_item(self.JA_ID).active is False

        response = client.patch(self.URL, json={'active': True})
        assert response.status_code == 200
        assert InventoryService(item_storage).get_canonical_item(self.JA_ID).active is True

    def test_refusals(self, client, item_storage):
        assert client.patch(self.URL, json={}).status_code == 400
        assert client.patch(self.URL, json={'active': 'yes'}).status_code == 400
        assert client.patch('/api/inventory/JA999999/status',
                            json={'active': True}).status_code == 404

    def test_a_failed_write_is_500(self, client, item_storage):
        with patch.object(InventoryService, 'set_item_active',
                          side_effect=StorageError('boom', operation='x')):
            response = client.patch(self.URL, json={'active': False})
        assert response.status_code == 500
        assert response.get_json()['success'] is False
