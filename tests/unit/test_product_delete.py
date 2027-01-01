"""Deleting a product (feature 077): the service, the confirmation page and the API.

SQLite here does not enforce foreign keys, so what goes with a product goes through the
ORM's cascades; ``tests/e2e/test_product_delete.py`` covers MariaDB, where the schema's
own cascades apply too.

Author: Jason Antman, 2026.
"""

import io
import re

import pytest
from PIL import Image

from app.catalog_service import CatalogService
from app.database import (
    ItemPhotoAssociation, Photo, Product, ProductAttachment, ProductIdentifier,
    ProductSpecification, ProductTag, Purchase, Tag,
)
from app.exceptions import ValidationError
from app.photo_service import PhotoService

pytestmark = pytest.mark.unit

ASIN = {'id_type': 'VENDOR', 'value': 'B0TESTDUPE', 'vendor': 'Amazon'}


def png_bytes():
    """A real PNG: the photo service decodes what it is given."""
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), (10, 120, 200)).save(buffer, format='PNG')
    return buffer.getvalue()


@pytest.fixture
def service(test_storage):
    return CatalogService(test_storage)


@pytest.fixture
def photos(test_storage):
    photo_service = PhotoService(test_storage)
    yield photo_service
    photo_service.close()


@pytest.fixture
def product(service):
    return service.create_product(
        description='Duplicate widget', quantity=3, tags=['blue'], identifiers=[ASIN],
        notes='From the swap meet',
        specifications=[{'name': 'Color', 'value': 'Blue'}],
    )


def count(service, model, **filters):
    with service._session() as session:
        return session.query(model).filter_by(**filters).count()


def attach(photos, product_id):
    """Attach an image to a product and return its photo id."""
    return photos.upload_product_attachment(
        product_id, png_bytes(), 'a.png', 'image/png').photo_id


class TestService:
    def test_the_product_and_what_it_owns_go(self, service, photos, product):
        photo_id = attach(photos, product.id)

        deletion = service.delete_product(product.id)

        assert service.get_product(product.id) is None
        for model in (ProductIdentifier, ProductSpecification, ProductTag, ProductAttachment):
            assert count(service, model, product_id=product.id) == 0, model.__name__
        assert count(service, Photo, id=photo_id) == 0
        assert deletion.attachments_deleted == 1

    def test_it_reports_the_product_as_it_was(self, service, product):
        gone = service.delete_product(product.id).product

        assert gone['description'] == 'Duplicate widget'
        assert gone['internal_code'] == product.internal_code
        assert gone['quantity'] == 3
        assert gone['tags'] == ['blue']
        assert 'B0TESTDUPE' in [i['value'] for i in gone['identifiers']]

    def test_other_products_and_the_tag_stay(self, service, product):
        kept = service.create_product(description='Kept', tags=['blue'])

        service.delete_product(product.id)

        assert [t.name for t in service.get_product(kept.id).tags] == ['blue']
        assert count(service, Tag, name='blue') == 1

    def test_its_identifiers_can_go_to_another_product(self, service, product):
        kept = service.create_product(description='Kept')
        service.delete_product(product.id)

        service.add_identifier(kept.id, **ASIN)

        assert service.scan('B0TESTDUPE').product.id == kept.id

    def test_a_photo_another_product_uses_stays(self, service, photos, product):
        kept = service.create_product(description='Kept')
        photo_id = attach(photos, product.id)
        with service._session() as session:
            session.add(ProductAttachment(photo_id=photo_id, product_id=kept.id))

        service.delete_product(product.id)

        assert count(service, Photo, id=photo_id) == 1
        assert count(service, ProductAttachment, product_id=kept.id) == 1

    def test_a_photo_an_item_uses_stays(self, service, photos, product):
        photo_id = attach(photos, product.id)
        with service._session() as session:
            session.add(ItemPhotoAssociation(ja_id='JA000001', photo_id=photo_id))

        service.delete_product(product.id)

        assert count(service, Photo, id=photo_id) == 1

    @pytest.mark.parametrize('received', [None, '2026-01-05'])
    def test_a_purchase_refuses_it_and_nothing_changes(self, service, product, received):
        service.record_purchase(product.id, 'Store', quantity=1, received_date=received)

        with pytest.raises(ValidationError, match='has 1 purchase and cannot be deleted'):
            service.delete_product(product.id)

        assert count(service, Product, id=product.id) == 1
        assert count(service, Purchase, product_id=product.id) == 1
        assert count(service, ProductIdentifier, product_id=product.id) == 2

    def test_it_can_go_once_its_purchases_have(self, service, product):
        purchase = service.record_purchase(product.id, 'Store', quantity=1)
        service.delete_purchase(purchase.id)

        assert service.delete_product(product.id) is not None

    def test_an_unknown_product_is_none(self, service):
        assert service.delete_product(999999) is None

    def test_a_failure_rolls_everything_back(self, service, photos, product, monkeypatch):
        photo_id = attach(photos, product.id)

        def boom(*args):
            raise RuntimeError('photo cleanup failed')
        monkeypatch.setattr(CatalogService, '_delete_unused_photos', staticmethod(boom))

        with pytest.raises(RuntimeError):
            service.delete_product(product.id)

        assert count(service, Product, id=product.id) == 1
        assert count(service, ProductAttachment, photo_id=photo_id) == 1


class TestPage:
    def url(self, product):
        return f'/products/{product.id}/delete'

    def test_the_product_page_links_to_it(self, client, product):
        assert self.url(product) in client.get(f'/products/{product.id}').get_data(as_text=True)

    def test_it_lists_what_goes_and_changes_nothing(self, client, service, photos, product):
        attach(photos, product.id)
        service.set_stock_status(product.id, 'low')

        page = client.get(self.url(product)).get_data(as_text=True)

        for expected in ('Duplicate widget', product.internal_code, 'B0TESTDUPE', 'blue',
                         'From the swap meet',
                         'id="delete-attachment-count">1<',
                         'id="delete-specification-count">1<',
                         'id="delete-stock-flag">low<', 'id="confirm-delete-product"'):
            assert expected in page
        assert re.search(r'id="delete-quantity">\s*3\s*<', page)
        assert service.get_product(product.id) is not None

    def test_a_part_number_without_a_manufacturer_stands_alone(self, client, service):
        """Not "None ABC-1", which reads as a manufacturer called None."""
        created = service.create_product(
            description='Widget bracket', manufacturer_part_number='ABC-1')

        body = client.get(f'/products/{created.id}/delete').get_data(as_text=True)

        assert 'ABC-1' in body
        assert 'None ABC-1' not in body

    @pytest.mark.parametrize('sub_location,shown', [('Bin 3', 'Bin 3'), (None, 'None')])
    def test_a_product_without_a_location(self, client, service, sub_location, shown):
        """Not "None / Bin 3", which reads as a location called None."""
        created = service.create_product(description='Widget', sub_location=sub_location)

        body = client.get(f'/products/{created.id}/delete').get_data(as_text=True)

        assert re.search(rf'id="delete-location">\s*{shown}\s*<', body)

    def test_a_product_with_purchases_gets_the_reason_and_no_button(self, client, service,
                                                                    product):
        service.record_purchase(product.id, 'Store', quantity=1)

        page = client.get(self.url(product)).get_data(as_text=True)

        assert 'it cannot be deleted' in page
        assert 'id="confirm-delete-product"' not in page

    def test_confirming_deletes_and_names_what_went(self, client, service, photos, product):
        attach(photos, product.id)

        response = client.post(self.url(product), follow_redirects=True)

        assert response.request.path == '/products'
        page = response.get_data(as_text=True)
        assert f'Deleted Duplicate widget ({product.internal_code}).' in page
        assert 'Amazon VENDOR B0TESTDUPE' in page
        assert '1 attached file went with it' in page
        assert service.get_product(product.id) is None

    def test_confirming_names_a_part_number_that_is_not_an_identifier(self, client, service):
        created = service.create_product(
            description='Widget bracket', manufacturer='Acme', manufacturer_part_number='ABC-1')

        page = client.post(f'/products/{created.id}/delete',
                           follow_redirects=True).get_data(as_text=True)

        assert 'Its manufacturer part number was Acme ABC-1.' in page

    def test_confirming_does_not_repeat_a_part_number_that_is_an_identifier(
            self, client, service):
        created = service.create_product(
            description='Widget bracket', manufacturer='Acme', manufacturer_part_number='ABC-1',
            identifiers=[{'id_type': 'MPN', 'value': 'ABC-1'}])

        page = client.post(f'/products/{created.id}/delete',
                           follow_redirects=True).get_data(as_text=True)

        assert 'MPN ABC-1' in page
        assert 'Its manufacturer part number was' not in page

    def test_confirming_after_a_purchase_was_added_is_refused(self, client, service, product):
        service.record_purchase(product.id, 'Store', quantity=1)

        response = client.post(self.url(product), follow_redirects=True)

        assert response.request.path == self.url(product)
        assert 'cannot be deleted' in response.get_data(as_text=True)
        assert service.get_product(product.id) is not None

    @pytest.mark.parametrize('method', ['get', 'post'])
    def test_a_product_already_gone_is_reported(self, client, service, product, method):
        service.delete_product(product.id)

        response = getattr(client, method)(self.url(product), follow_redirects=True)

        assert f'Product {product.id} not found' in response.get_data(as_text=True)


class TestApi:
    def test_it_deletes_and_answers_with_the_product(self, client, service, product):
        response = client.delete(f'/api/products/{product.id}')

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['attachments_deleted'] == 0
        assert body['product']['id'] == product.id
        assert 'B0TESTDUPE' in [i['value'] for i in body['product']['identifiers']]
        assert service.get_product(product.id) is None

    def test_a_purchase_is_400_and_changes_nothing(self, client, service, product):
        service.record_purchase(product.id, 'Store', quantity=1)

        response = client.delete(f'/api/products/{product.id}')

        assert response.status_code == 400
        assert 'cannot be deleted' in response.get_json()['message']
        assert service.get_product(product.id) is not None

    def test_a_missing_product_is_404(self, client):
        assert client.delete('/api/products/999999').status_code == 404
