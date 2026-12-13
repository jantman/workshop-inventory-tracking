"""Attachment and item photo tools over MCP (072).

``requests.get`` is patched: the unit suite blocks the network.

Author: Jason Antman, 2026.
"""

import base64
import io
from unittest.mock import patch

import pytest
from PIL import Image

from app.catalog_service import CatalogService
from tests.unit.mcp_helpers import fails, ok, seed_item

pytestmark = pytest.mark.unit

URL = 'https://files.example.com/photo.png'


def png_bytes(colour=(10, 120, 200)):
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), colour).save(buffer, format='PNG')
    return buffer.getvalue()


def pdf_bytes(text='A datasheet'):
    import fitz
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    data = document.tobytes()
    document.close()
    return data


def b64(data):
    return base64.b64encode(data).decode()


class FakeResponse:
    def __init__(self, content=b'', status_code=200, content_type='image/png'):
        self.content = content
        self.status_code = status_code
        self.headers = {'Content-Type': content_type}


def fetching(content):
    return patch('app.services.listing_images.requests.get',
                 return_value=FakeResponse(content))


@pytest.fixture
def service(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def product(service):
    return service.create_product(description='Spec-sheet part')


@pytest.fixture
def purchase(service, product):
    return service.record_purchase(product.id, 'Small Shop', quantity=1)


class TestAttachments:
    def test_add_by_url_and_base64_then_list_reorder_delete(self, client, product):
        with fetching(png_bytes()):
            added = ok(client, 'add_attachments', {
                'code': product.internal_code, 'urls': [URL],
                'files': [{'filename': 'sheet.pdf', 'content_base64': b64(pdf_bytes())}]})
        assert [r['outcome'] for r in added['results']] == ['stored', 'stored']
        image, sheet = added['attachments']
        assert added['results'][1]['attachment']['attachment_id'] == sheet['attachment_id']
        assert sheet['content_type'] == 'application/pdf'
        assert sheet['url'] == f"/api/photos/{sheet['photo_id']}"

        listed = ok(client, 'list_attachments', {'product_id': product.id})['attachments']
        assert listed == added['attachments']

        reordered = ok(client, 'reorder_attachments', {
            'product_id': product.id,
            'attachment_ids': [sheet['attachment_id'], image['attachment_id']]})['attachments']
        assert [a['attachment_id'] for a in reordered] == [sheet['attachment_id'],
                                                            image['attachment_id']]

        assert ok(client, 'delete_attachment', {'attachment_id': image['attachment_id']}) == {
            'deleted': image['attachment_id']}
        assert [a['attachment_id'] for a in ok(client, 'list_attachments', {
            'product_id': product.id})['attachments']] == [sheet['attachment_id']]

    def test_duplicate_is_reported_not_refused(self, client, product):
        entry = {'filename': 'sheet.pdf', 'content_base64': b64(pdf_bytes())}
        ok(client, 'add_attachments', {'product_id': product.id, 'files': [entry]})
        again = ok(client, 'add_attachments', {'product_id': product.id, 'files': [entry]})
        assert [r['outcome'] for r in again['results']] == ['duplicate']
        assert len(again['attachments']) == 1

    def test_partial_failure_is_not_refused(self, client, product):
        added = ok(client, 'add_attachments', {'product_id': product.id, 'files': [
            {'filename': 'sheet.pdf', 'content_base64': b64(pdf_bytes())},
            {'filename': 'junk.txt', 'content_base64': b64(b'not a file we take')}]})
        assert [r['outcome'] for r in added['results']] == ['stored', 'refused']
        assert added['results'][1]['reason']

    def test_total_failure_is_refused_with_results(self, client, product):
        failure = fails(client, 'add_attachments', {'product_id': product.id, 'files': [
            {'filename': 'junk.txt', 'content_base64': b64(b'not a file we take')}]})
        assert failure['error'] == 'No files were stored'
        assert failure['details']['results'][0]['outcome'] == 'refused'

    def test_purchase_owner(self, client, purchase):
        added = ok(client, 'add_attachments', {'purchase_id': purchase.id, 'files': [
            {'filename': 'receipt.pdf', 'content_base64': b64(pdf_bytes('receipt'))}]})
        assert len(added['attachments']) == 1
        assert ok(client, 'list_attachments', {'purchase_id': purchase.id})['attachments'] == \
            added['attachments']

    def test_owner_refusals(self, client, product, purchase):
        assert 'not both' in fails(client, 'list_attachments', {})['error']
        assert 'not both' in fails(client, 'list_attachments', {
            'product_id': product.id, 'purchase_id': purchase.id})['error']
        assert 'not found' in fails(client, 'list_attachments', {'purchase_id': 999999})['error']
        fails(client, 'list_attachments', {'product_id': 999999})
        assert 'at least one' in fails(client, 'add_attachments',
                                       {'product_id': product.id})['error']

    def test_reorder_and_delete_refusals(self, client, product):
        fails(client, 'reorder_attachments', {'product_id': product.id,
                                              'attachment_ids': [999999]})
        assert 'not found' in fails(client, 'delete_attachment',
                                    {'attachment_id': 999999})['error']


class TestItemPhotos:
    def test_add_list_copy_delete(self, client, test_storage):
        seed_item(test_storage, 'JA000101')
        seed_item(test_storage, 'JA000102')
        with fetching(png_bytes()):
            added = ok(client, 'add_item_photos', {'ja_id': 'ja000101', 'urls': [URL]})
        assert [r['outcome'] for r in added['results']] == ['stored']
        photo = added['photos'][0]
        assert added['results'][0]['photo'] == photo
        assert photo['url'] == f"/api/photos/{photo['photo_id']}"

        assert ok(client, 'list_item_photos', {'ja_id': 'JA000101'})['photos'] == [photo]

        report = ok(client, 'copy_item_photos', {'source_ja_id': 'JA000101',
                                                 'target_ja_ids': ['JA000102', 'JA999999']})
        assert (report['photos_copied'], report['items_updated']) == (1, 1)
        assert report['details'][1]['success'] is False
        copied = ok(client, 'list_item_photos', {'ja_id': 'JA000102'})['photos']
        assert [p['photo_id'] for p in copied] == [photo['photo_id']]

        assert ok(client, 'delete_item_photo', {'item_photo_id': photo['item_photo_id']}) == {
            'deleted': photo['item_photo_id']}
        assert ok(client, 'list_item_photos', {'ja_id': 'JA000101'})['photos'] == []
        assert len(ok(client, 'list_item_photos', {'ja_id': 'JA000102'})['photos']) == 1

    def test_refusals(self, client, test_storage):
        seed_item(test_storage, 'JA000103')
        assert 'not found' in fails(client, 'list_item_photos', {'ja_id': 'JA999999'})['error']
        assert 'not found' in fails(client, 'add_item_photos', {
            'ja_id': 'JA999999', 'files': [{'filename': 'a.png',
                                            'content_base64': b64(png_bytes())}]})['error']
        failure = fails(client, 'add_item_photos', {'ja_id': 'JA000103', 'files': [
            {'filename': 'junk.txt', 'content_base64': b64(b'nope')}]})
        assert failure['details']['results'][0]['outcome'] == 'refused'
        assert 'no photos' in fails(client, 'copy_item_photos', {
            'source_ja_id': 'JA000103', 'target_ja_ids': ['JA000101']})['error']
        assert 'not found' in fails(client, 'delete_item_photo',
                                    {'item_photo_id': 999999})['error']
