"""Fixes from the adversarial review of feature 072 (PR #230), and the
requirements that review found without a test (FR-008, FR-010, FR-013,
FR-020, FR-063; FR-026 is in test_order_receive_options.py).

Author: Jason Antman, 2026.
"""

import base64
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, List
from unittest.mock import patch

import pytest
from PIL import Image

from app.catalog_service import CatalogService
from app.database import OrderDetails, Product, Purchase
from app.exceptions import ValidationError
from app.services.listing_images import FetchRefused, _entry_file
from app.utils.clock import local_now
from app.utils.numbers import whole_number

pytestmark = pytest.mark.unit

VENDOR = 'Small Shop'
ORDER = 'SS-3003'


@pytest.fixture
def catalog(test_storage) -> CatalogService:
    return CatalogService(test_storage)


@pytest.fixture
def product(catalog: CatalogService) -> Product:
    return catalog.create_product(description='Widget', quantity=10)


def _counts(catalog: CatalogService) -> tuple:
    with catalog.Session() as session:
        return (
            session.query(Product).count(),
            session.query(Purchase).count(),
            session.query(OrderDetails).count(),
        )


def png_b64(colour: tuple = (0, 0, 0)) -> str:
    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), colour).save(buffer, format='PNG')
    return base64.b64encode(buffer.getvalue()).decode()


class TestInternalIdentifierCannotBeRemoved:
    """Review item 4: nothing can add the label code back."""

    def test_service_refuses(self, catalog: CatalogService, product: Product) -> None:
        internal = next(i for i in catalog.get_product(product.id).identifiers
                        if i.id_type == 'INTERNAL')

        with pytest.raises(ValidationError) as refusal:
            catalog.remove_identifier(product.id, internal.id)

        assert refusal.value.field == 'identifier_id'
        assert internal.id in [i.id for i in catalog.get_product(product.id).identifiers]

    def test_rest_answers_400(self, client: Any, catalog: CatalogService,
                              product: Product) -> None:
        internal = next(i for i in catalog.get_product(product.id).identifiers
                        if i.id_type == 'INTERNAL')
        response = client.delete(f'/api/products/{product.id}/identifiers/{internal.id}')
        assert response.status_code == 400
        assert catalog.find_product_by_identifier(product.internal_code) is not None

    def test_other_identifiers_still_go(self, catalog: CatalogService,
                                        product: Product) -> None:
        added = catalog.add_identifier(product.id, id_type='MPN', value='ACME-9')
        assert catalog.remove_identifier(product.id, added.id) is True


class TestPackFieldsNeedAPackSize:
    """Review item 6: packs and a pack price without a pack size used to
    record no quantity and no price, with no refusal."""

    @pytest.mark.parametrize('line, field', [
        ({'packs': 3, 'pack_price': '2.00'}, 'lines[0].packs'),
        ({'packs': 3, 'pack_size': 1}, 'lines[0].packs'),
        ({'pack_price': '2.00', 'quantity': 3}, 'lines[0].pack_price'),
    ])
    def test_order_line_refused(self, catalog: CatalogService, product: Product,
                                line: dict, field: str) -> None:
        before = _counts(catalog)
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=[{'product': product.id, **line}])
        assert refusal.value.field == field
        assert 'pack size of 2 or more' in refusal.value.message
        assert _counts(catalog) == before

    def test_record_purchase_refused(self, catalog: CatalogService, product: Product) -> None:
        with pytest.raises(ValidationError) as refusal:
            catalog.record_purchase_with_pack(product.id, packs='3', pack_price='2.00',
                                              vendor='Store')
        assert refusal.value.field == 'packs'

    def test_the_forms_defaults_still_record(self, catalog: CatalogService,
                                             product: Product) -> None:
        """Record a Purchase renders packs=1 and pack_size=1 with no pack price."""
        purchase = catalog.record_purchase_with_pack(
            product.id, packs='1', pack_size='1', pack_price='', vendor='Store',
            quantity='4', unit_price='1.00',
        )
        assert (purchase.quantity, purchase.unit_price) == (4, Decimal('1.00'))

    def test_packs_beside_a_typed_quantity_is_ignored(self, catalog: CatalogService,
                                                      product: Product) -> None:
        """With no pack size, packs changes nothing when quantity is typed."""
        purchase = catalog.record_purchase_with_pack(
            product.id, packs='0', pack_size='', vendor='Store', quantity='5',
        )
        assert purchase.quantity == 5

    def test_bad_packs_without_quantity_names_packs(self, catalog: CatalogService,
                                                    product: Product) -> None:
        with pytest.raises(ValidationError) as refusal:
            catalog.record_purchase_with_pack(product.id, packs='0', vendor='Store')
        assert refusal.value.field == 'packs'

    def test_a_real_pack_still_works(self, catalog: CatalogService, product: Product) -> None:
        order = catalog.record_order(VENDOR, ORDER, lines=[
            {'product': product.id, 'packs': 3, 'pack_size': 10, 'pack_price': '2.00'},
        ])
        line = order['lines'][0]
        assert (line['quantity'], line['unit_price']) == (30, Decimal('0.20'))


class TestDateTimeWithAnOffset:
    """Review item 5: an aware value is the operator's local wall clock, naive."""

    @pytest.mark.parametrize('text', ['2026-11-10T14:30:00Z', '2026-11-10T16:30:00+02:00'])
    def test_record_order(self, catalog: CatalogService, product: Product, text: str) -> None:
        order = catalog.record_order(VENDOR, ORDER, order_date=text,
                                     lines=[{'product': product.id, 'quantity': 1}])
        expected = datetime(2026, 11, 10, 14, 30, tzinfo=timezone.utc).astimezone().replace(
            tzinfo=None)
        assert order['order_date'] == expected

    def test_rest_receive_with_z_is_not_a_500(self, client: Any, catalog: CatalogService,
                                              product: Product) -> None:
        catalog.record_order(VENDOR, ORDER, order_date='2026-11-01',
                             lines=[{'product': product.id, 'quantity': 1}])
        response = client.post(f'/api/orders/{VENDOR}/{ORDER}/receive',
                               json={'received_date': '2026-11-10T14:30:00Z'})
        assert response.status_code == 200
        assert response.get_json()['received'] == 1


class TestOrphanedOrderDetails:
    """Review item 8: a details row with no lines is not inherited."""

    def test_record_order_ignores_a_stale_row(self, catalog: CatalogService,
                                              product: Product) -> None:
        with catalog._session() as session:
            session.add(OrderDetails(vendor=VENDOR, order_number=ORDER,
                                     total=Decimal('99.00'), notes='stale'))

        order = catalog.record_order(VENDOR, ORDER,
                                     lines=[{'product': product.id, 'quantity': 1}])

        assert order['details'] is None
        assert catalog.get_order_details(VENDOR, ORDER) is None

    def test_record_order_with_details_replaces_a_stale_row(
            self, catalog: CatalogService, product: Product) -> None:
        with catalog._session() as session:
            session.add(OrderDetails(vendor=VENDOR, order_number=ORDER,
                                     total=Decimal('99.00'), notes='stale'))

        order = catalog.record_order(VENDOR, ORDER, details={'shipping': '5.00'},
                                     lines=[{'product': product.id, 'quantity': 1}])

        assert order['details']['shipping'] == Decimal('5.00')
        assert order['details']['total'] is None
        assert order['details']['notes'] is None


class TestOrderNumberWithASlash:
    """Review item 11: ``%2F`` is decoded before routing, so such an order
    could never be addressed again."""

    def test_record_order(self, catalog: CatalogService, product: Product) -> None:
        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, 'A/1', lines=[{'product': product.id, 'quantity': 1}])
        assert refusal.value.field == 'order_number'

    def test_update_order(self, catalog: CatalogService, product: Product) -> None:
        catalog.record_order(VENDOR, ORDER, lines=[{'product': product.id, 'quantity': 1}])
        with pytest.raises(ValidationError) as refusal:
            catalog.update_order(VENDOR, ORDER, 'SS/3003')
        assert refusal.value.field == 'order_number'
        assert catalog.get_order(VENDOR, ORDER)['line_count'] == 1

    def test_record_and_update_purchase(self, catalog: CatalogService,
                                        product: Product) -> None:
        with pytest.raises(ValidationError):
            catalog.record_purchase(product.id, 'Store', quantity=1,
                                    supplier_order_reference='X/2')
        purchase = catalog.record_purchase(product.id, 'Store', quantity=1,
                                           supplier_order_reference='X-2')
        with pytest.raises(ValidationError) as refusal:
            catalog.update_purchase(purchase.id, supplier_order_reference='X/2')
        assert refusal.value.field == 'supplier_order_reference'

    def test_a_vendor_may_still_contain_one(self, catalog: CatalogService,
                                            product: Product) -> None:
        order = catalog.record_order('A/B Supply', ORDER,
                                     lines=[{'product': product.id, 'quantity': 1}])
        assert order['vendor'] == 'A/B Supply'


class TestWholeNumbers:
    """Review item 12: no silent coercion of JSON booleans and fractions."""

    @pytest.mark.parametrize('value, expected', [(3, 3), ('3', 3), (2.0, 2),
                                                 (Decimal('4'), 4)])
    def test_accepts(self, value: Any, expected: int) -> None:
        assert whole_number(value) == expected

    @pytest.mark.parametrize('value', [True, False, 2.5, Decimal('2.5'), '2.5', None,
                                       float('inf'), float('nan')])
    def test_refuses(self, value: Any) -> None:
        with pytest.raises((TypeError, ValueError)):
            whole_number(value)

    @pytest.mark.parametrize('count', [False, 2.5])
    def test_product_count_over_rest(self, client: Any, catalog: CatalogService,
                                     product: Product, count: Any) -> None:
        response = client.patch(f'/api/products/{product.id}/quantity',
                                json={'quantity': count})
        assert response.status_code == 400
        assert catalog.get_product(product.id).quantity == 10

    @pytest.mark.parametrize('line', [
        {'quantity': 2.5}, {'quantity': True}, {'count': False}, {'purchase_id': True},
    ])
    def test_receive_line_over_rest(self, client: Any, catalog: CatalogService,
                                    product: Product, line: dict) -> None:
        order = catalog.record_order(VENDOR, ORDER,
                                     lines=[{'product': product.id, 'quantity': 3}])
        line = {'purchase_id': order['lines'][0]['purchase_id'], **line}
        response = client.post(f'/api/orders/{VENDOR}/{ORDER}/receive', json={'lines': [line]})
        assert response.status_code == 400
        assert catalog.get_order(VENDOR, ORDER)['outstanding_count'] == 1
        assert catalog.get_product(product.id).quantity == 10

    def test_order_line_quantity_over_rest(self, client: Any, catalog: CatalogService,
                                           product: Product) -> None:
        response = client.post('/api/orders', json={
            'vendor': VENDOR, 'order_number': ORDER,
            'lines': [{'product': product.id, 'quantity': 2.5}],
        })
        assert response.status_code == 400
        assert client.get(f'/api/orders/{VENDOR}/{ORDER}').status_code == 404

    def test_reorder_ids_over_rest(self, client: Any, product: Product) -> None:
        added = client.post(f'/api/products/{product.id}/attachments',
                            json={'files': [{'filename': 'a.png', 'content_base64': png_b64()}]})
        attachment_id = added.get_json()['attachments'][0]['attachment_id']
        response = client.put(f'/api/products/{product.id}/attachments/order',
                              json={'attachment_ids': [attachment_id + 0.5]})
        assert response.status_code == 400


class TestEntryContentType:
    """Review item 7: a non-text content_type is a refused entry, not a 500."""

    @pytest.mark.parametrize('content_type', [['image/png'], {'a': 1}, 5])
    def test_refused(self, content_type: Any) -> None:
        entry = {'filename': 'a.png', 'content_base64': png_b64(), 'content_type': content_type}
        with pytest.raises(FetchRefused):
            _entry_file(entry, 0, 1.0)

    def test_later_entries_still_stored_and_reported(self, client: Any,
                                                     product: Product) -> None:
        response = client.post(f'/api/products/{product.id}/attachments', json={'files': [
            {'filename': 'a.png', 'content_base64': png_b64((1, 1, 1)),
             'content_type': ['image/png']},
            {'filename': 'b.png', 'content_base64': png_b64((2, 2, 2))},
        ]})
        assert response.status_code == 201
        results = response.get_json()['results']
        assert [r['outcome'] for r in results] == ['refused', 'stored']
        assert results[1]['attachment']['filename'] == 'b.png'


class TestFr008NewAttachmentGoesLast:
    def test_after_deletions_leave_gaps(self, client: Any, product: Product) -> None:
        base = f'/api/products/{product.id}/attachments'
        files = [{'filename': f'{n}.png', 'content_base64': png_b64((n, n, n))}
                 for n in (1, 2, 3)]
        ids = [a['attachment_id'] for a in
               client.post(base, json={'files': files}).get_json()['attachments']]
        # Display order 0, 1, 2; take away the first two, leaving one at 2.
        for attachment_id in ids[:2]:
            assert client.delete(f'/api/attachments/{attachment_id}').status_code == 204

        client.post(base, json={'files': [{'filename': '4.png',
                                           'content_base64': png_b64((4, 4, 4))}]})

        listed = client.get(base).get_json()['attachments']
        assert [a['filename'] for a in listed] == ['3.png', '4.png']
        assert listed[1]['display_order'] > listed[0]['display_order']


class TestFr010AndFr013RecordOrderIsOneTransaction:
    def test_a_failure_after_every_line_is_written_writes_nothing(
            self, catalog: CatalogService, product: Product) -> None:
        """FR-010: the last step failing undoes the lines, details and inline product."""
        before = _counts(catalog)

        with patch.object(CatalogService, '_check_bundles_used',
                          side_effect=RuntimeError('late failure')):
            with pytest.raises(RuntimeError):
                catalog.record_order(VENDOR, ORDER, details={'total': '3.00'}, lines=[
                    {'new_product': {'description': 'Should not exist'}, 'quantity': 1},
                    {'product': product.id, 'quantity': 2},
                ])

        assert _counts(catalog) == before

    def test_line_two_refused_in_the_session_after_line_one_inserted_its_product(
            self, catalog: CatalogService) -> None:
        """FR-013: the inline product line 1 inserted does not survive line 2's refusal."""
        before = _counts(catalog)

        with pytest.raises(ValidationError) as refusal:
            catalog.record_order(VENDOR, ORDER, lines=[
                {'new_product': {'description': 'Should not exist'}, 'quantity': 1},
                {'new_product': {'description': 'Bad identifier',
                                 'identifiers': [{'id_type': 'NOT_A_TYPE', 'value': 'x'}]},
                 'quantity': 1},
            ])

        assert refusal.value.message.startswith('Line 2: ')
        assert refusal.value.field.startswith('lines[1].new_product.')
        assert _counts(catalog) == before
        assert not [p for p in catalog.list_products() if p.description == 'Should not exist']

    def test_line_two_refused_by_a_patched_write_step(self, catalog: CatalogService,
                                                      product: Product) -> None:
        """The same, forced: the second inline insert raises inside the session."""
        before = _counts(catalog)
        real = CatalogService._insert_product
        inserted: List[str] = []

        def second_insert_fails(self: CatalogService, session: Any, fields: dict) -> Product:
            inserted.append(fields.get('description'))
            if len(inserted) == 2:
                raise ValidationError('refused in the session', field='description')
            return real(self, session, fields)

        with patch.object(CatalogService, '_insert_product', second_insert_fails):
            with pytest.raises(ValidationError):
                catalog.record_order(VENDOR, ORDER, lines=[
                    {'new_product': {'description': 'Should not exist'}, 'quantity': 1},
                    {'new_product': {'description': 'Second'}, 'quantity': 1},
                ])

        assert len(inserted) == 2
        assert _counts(catalog) == before


class TestFr020ReceiveWholeOrder:
    def test_no_lines_receives_every_outstanding_line_dated_now(
            self, catalog: CatalogService, product: Product) -> None:
        other = catalog.create_product(description='Other')
        catalog.record_order(VENDOR, ORDER, order_date='2026-01-01', lines=[
            {'product': product.id, 'quantity': 2},
            {'product': other.id, 'quantity': 1},
        ])
        before = local_now()

        result = catalog.receive_order(VENDOR, ORDER)

        assert (result['received'], result['skipped']) == (2, 0)
        order = catalog.get_order(VENDOR, ORDER)
        assert order['outstanding_count'] == 0
        for line in order['lines']:
            assert line['received_date'] >= before - timedelta(seconds=1)
        assert catalog.get_product(product.id).quantity == 12


class TestFr063MoneyIsExactOverRest:
    def test_numbers_in_decimal_strings_out_decimals_stored(
            self, client: Any, catalog: CatalogService, product: Product) -> None:
        response = client.post('/api/orders', json={
            'vendor': VENDOR, 'order_number': ORDER,
            'details': {'total': 0.3, 'shipping': '0.10'},
            'lines': [{'product': product.id, 'quantity': 3, 'unit_price': 0.1}],
        })

        assert response.status_code == 201
        order = response.get_json()['order']
        assert order['lines'][0]['unit_price'] == '0.10'
        assert (order['details']['total'], order['details']['shipping']) == ('0.30', '0.10')
        stored = catalog.get_purchase(order['lines'][0]['purchase_id']).unit_price
        assert isinstance(stored, Decimal) and stored == Decimal('0.10')


class TestMcpSchemas:
    """Review items 13 and 14."""

    def test_zero_quantities_are_refused_by_the_schema(self) -> None:
        from app.mcp.tools import get_tool

        for name, path in (('record_order', ('lines', 'items', 'properties', 'quantity')),
                           ('receive_order', ('lines', 'items', 'properties', 'quantity')),
                           ('record_purchase', ('quantity',))):
            prop = get_tool(name).input_schema['properties']
            for key in path:
                prop = prop[key]
            assert prop['minimum'] == 1, name

    def test_edit_purchase_warns_about_receiving_twice(self) -> None:
        from app.mcp.tools import get_tool

        entry = get_tool('edit_purchase')
        assert 'second time' in entry.description
        received = entry.input_schema['properties']['received_date']['description']
        assert 'still outstanding' not in received
        assert 'leaves it as it is' in received

    def test_mcp_remove_internal_identifier_is_a_tool_error(
            self, client: Any, catalog: CatalogService, product: Product) -> None:
        from tests.unit.mcp_helpers import fails

        internal = next(i for i in catalog.get_product(product.id).identifiers
                        if i.id_type == 'INTERNAL')
        error = fails(client, 'remove_product_identifier',
                      {'product_id': product.id, 'identifier_id': internal.id})['error']
        assert 'internal code cannot be removed' in error
