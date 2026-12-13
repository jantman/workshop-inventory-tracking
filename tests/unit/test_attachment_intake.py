"""Attachment intake, dedupe and display order (feature 072, R7/R8).

The claims under test: every entry -- URL, base64 or multipart -- gets its own
outcome and one failure never stops the others; product and purchase
attachments are deduped by content; the cap refuses the rest of a call; a
reorder must name exactly the owner's attachments; and a new attachment goes
after the existing ones even when a deletion left a gap.

``requests.get`` is patched: the unit suite blocks the network.

Author: Jason Antman, 2026.
"""

import base64
import io
from functools import partial
from unittest.mock import patch

import pytest
from PIL import Image

from app.catalog_service import CatalogService
from app.exceptions import ItemNotFoundError, ValidationError
from app.photo_service import PhotoService
from app.services.listing_images import add_files

pytestmark = pytest.mark.unit

BASE = 'https://files.example.com/'


def jpeg_bytes(colour=(10, 120, 200)):
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), colour).save(buffer, format='JPEG')
    return buffer.getvalue()


def pdf_bytes(text='A datasheet'):
    import fitz
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    data = document.tobytes()
    document.close()
    return data


class FakeResponse:
    def __init__(self, content=b'', status_code=200, content_type='image/jpeg'):
        self.content = content
        self.status_code = status_code
        self.headers = {'Content-Type': content_type}


@pytest.fixture
def catalog(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def photos(test_storage):
    photo_service = PhotoService(test_storage)
    yield photo_service
    photo_service.close()


@pytest.fixture
def product(catalog):
    return catalog.create_product(description='Spec-sheet part')


@pytest.fixture
def purchase(catalog, product):
    return catalog.record_purchase(product.id, 'Small Shop', quantity=1)


def run(entries, store, responses=None):
    def fake_get(url, **kwargs):
        answer = (responses or {})[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch('app.services.listing_images.requests.get', side_effect=fake_get):
        return add_files(entries, store)


class TestAddFiles:
    def test_each_entry_has_its_own_outcome(self, photos, product):
        image = jpeg_bytes()
        datasheet = pdf_bytes()
        entries = [
            {'url': f'{BASE}photo.jpg'},
            {'url': f'{BASE}missing.png'},
            {'url': f'{BASE}page.html'},
            {'filename': 'datasheet.pdf', 'content_base64': base64.b64encode(datasheet).decode()},
            {'filename': 'broken.pdf', 'content_base64': 'not base64!!'},
            {'filename': 'again.jpg', 'data': image, 'content_type': 'image/jpeg'},
            {'filename': 'mystery', 'content_base64': base64.b64encode(b'x').decode()},
            {'nothing': 'useful'},
        ]
        outcomes = run(entries, partial(photos.upload_product_attachment_if_new, product.id), {
            f'{BASE}photo.jpg': FakeResponse(image),
            f'{BASE}missing.png': FakeResponse(status_code=404),
            f'{BASE}page.html': FakeResponse(b'<html>', content_type='text/html'),
        })

        assert [(o['index'], o['source'], o['outcome']) for o in outcomes] == [
            (0, f'{BASE}photo.jpg', 'stored'),
            (1, f'{BASE}missing.png', 'refused'),
            (2, f'{BASE}page.html', 'refused'),
            (3, 'datasheet.pdf', 'stored'),
            (4, 'broken.pdf', 'refused'),
            (5, 'again.jpg', 'duplicate'),
            (6, 'mystery', 'refused'),
            (7, None, 'refused'),
        ]
        assert 'HTTP 404' in outcomes[1]['reason']
        assert 'Unsupported content type: text/html' in outcomes[2]['reason']
        assert 'base64' in outcomes[4]['reason']
        assert 'content_type' in outcomes[6]['reason']
        assert outcomes[0]['stored'].photo.filename == 'photo.jpg'
        assert outcomes[3]['stored'].photo.content_type == 'application/pdf'
        assert len(photos.get_product_attachments(product.id)) == 2

    def test_unreachable_url_is_refused_and_the_next_proceeds(self, photos, product):
        import requests
        outcomes = run(
            [{'url': f'{BASE}slow.jpg'}, {'url': f'{BASE}ok'}],
            partial(photos.upload_product_attachment_if_new, product.id),
            {f'{BASE}slow.jpg': requests.Timeout('took too long'),
             f'{BASE}ok': FakeResponse(jpeg_bytes(), content_type='image/jpeg; q=1')},
        )
        assert [o['outcome'] for o in outcomes] == ['refused', 'stored']
        assert outcomes[1]['stored'].photo.filename == 'attachment-01.jpg'
        assert 'took too long' in outcomes[0]['reason']

    def test_a_url_without_a_usable_name_is_named_for_its_position(self, photos, product):
        outcomes = run(
            [{'url': f'{BASE}a.jpg'}, {'url': f'{BASE}download?id=7'}],
            partial(photos.upload_product_attachment_if_new, product.id),
            {f'{BASE}a.jpg': FakeResponse(jpeg_bytes((1, 1, 1))),
             f'{BASE}download?id=7': FakeResponse(pdf_bytes(), content_type='application/pdf')},
        )
        assert outcomes[1]['stored'].photo.filename == 'attachment-01.pdf'

    def test_over_the_size_limit_is_refused(self, photos, product):
        with patch.object(PhotoService, 'MAX_FILE_SIZE', 10):
            outcomes = run(
                [{'filename': 'big.jpg', 'data': jpeg_bytes(), 'content_type': 'image/jpeg'}],
                partial(photos.upload_product_attachment_if_new, product.id),
            )
        assert outcomes[0]['outcome'] == 'refused'
        assert 'the largest file allowed is' in outcomes[0]['reason']

    def test_the_cap_refuses_the_rest(self, photos, product):
        entries = [
            {'filename': f'{n}.jpg', 'data': jpeg_bytes((n, n, n)), 'content_type': 'image/jpeg'}
            for n in range(4)
        ]
        with patch.object(PhotoService, 'MAX_ATTACHMENTS_PER_PRODUCT', 2):
            outcomes = run(entries, partial(photos.upload_product_attachment_if_new, product.id))

        assert [o['outcome'] for o in outcomes] == ['stored', 'stored', 'refused', 'refused']
        assert outcomes[3]['reason'] == 'Maximum 2 attachments allowed'

    def test_purchase_attachments_are_deduped(self, photos, purchase):
        image = jpeg_bytes()
        store = partial(photos.upload_purchase_attachment_if_new, purchase.id)
        entries = [{'filename': 'receipt.jpg', 'data': image, 'content_type': 'image/jpeg'}]

        assert run(entries, store)[0]['outcome'] == 'stored'
        assert run(entries, store)[0]['outcome'] == 'duplicate'
        assert len(photos.get_purchase_attachments(purchase.id)) == 1

    def test_the_same_bytes_on_a_product_and_its_purchase_are_both_kept(
            self, photos, product, purchase):
        entry = [{'filename': 'x.jpg', 'data': jpeg_bytes(), 'content_type': 'image/jpeg'}]
        assert run(entry, partial(photos.upload_product_attachment_if_new, product.id))[0][
            'outcome'] == 'stored'
        assert run(entry, partial(photos.upload_purchase_attachment_if_new, purchase.id))[0][
            'outcome'] == 'stored'


def _attach(photos, product_id, count):
    return [
        photos.upload_product_attachment(
            product_id, jpeg_bytes((n * 20, 0, 0)), f'{n}.jpg', 'image/jpeg'
        ).id
        for n in range(count)
    ]


class TestDisplayOrder:
    def test_a_new_attachment_goes_last_after_a_gap(self, photos, product):
        first, second, third = _attach(photos, product.id, 3)
        photos.delete_attachment(first)

        added = photos.upload_product_attachment(
            product.id, jpeg_bytes((9, 9, 9)), 'new.jpg', 'image/jpeg'
        )

        listed = photos.get_product_attachments(product.id)
        assert [a.id for a in listed] == [second, third, added.id]
        assert len({a.display_order for a in listed}) == 3

    def test_reorder_sets_the_full_order(self, photos, product):
        first, second, third = _attach(photos, product.id, 3)

        result = photos.reorder_attachments('product', product.id, [third, first, second])

        assert [a.id for a in result] == [third, first, second]
        assert [a.id for a in photos.get_product_attachments(product.id)] == [third, first, second]
        assert [a.display_order for a in photos.get_product_attachments(product.id)] == [0, 1, 2]

    def test_reorder_purchase_attachments_and_relationship_order(self, catalog, photos, purchase):
        ids = [
            photos.upload_purchase_attachment(
                purchase.id, jpeg_bytes((n, 50, 50)), f'{n}.jpg', 'image/jpeg'
            ).id
            for n in range(2)
        ]
        photos.reorder_attachments('purchase', purchase.id, list(reversed(ids)))
        assert [a.id for a in photos.get_purchase_attachments(purchase.id)] == list(reversed(ids))

    @pytest.mark.parametrize('pick', [
        lambda ids, other: ids[:2],
        lambda ids, other: ids + [other],
        lambda ids, other: [ids[0], ids[0], ids[1], ids[2]],
        lambda ids, other: ids[:2] + ['x'],
    ])
    def test_a_list_that_is_not_exactly_the_owners_is_refused(
            self, catalog, photos, product, pick):
        ids = _attach(photos, product.id, 3)
        other_product = catalog.create_product(description='Other')
        other = _attach(photos, other_product.id, 1)[0]
        before = [(a.id, a.display_order) for a in photos.get_product_attachments(product.id)]

        with pytest.raises(ValidationError):
            photos.reorder_attachments('product', product.id, pick(list(reversed(ids)), other))

        assert [(a.id, a.display_order)
                for a in photos.get_product_attachments(product.id)] == before

    def test_unknown_owner(self, photos):
        with pytest.raises(ItemNotFoundError):
            photos.reorder_attachments('product', 999999, [])
        with pytest.raises(ValidationError):
            photos.reorder_attachments('item', 1, [])
