"""SC-001: an assistant records, documents and receives an order over MCP alone (072).

Every step is an MCP tool call through ``POST /mcp``. ``requests.get`` is
patched for the one attachment added by URL: the unit suite blocks the network.

Author: Jason Antman, 2026.
"""

import base64
import io
from unittest.mock import patch

import pytest
from PIL import Image

from tests.unit.mcp_helpers import ok

pytestmark = pytest.mark.unit

IMAGE_URL = 'https://files.example.com/widget.png'


def png_bytes():
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 40, 40)).save(buffer, format='PNG')
    return buffer.getvalue()


def pdf_b64(text):
    import fitz
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    data = document.tobytes()
    document.close()
    return base64.b64encode(data).decode()


class FakeResponse:
    status_code = 200
    headers = {'Content-Type': 'image/png'}

    def __init__(self, content):
        self.content = content


def test_record_document_and_receive_an_order(client):
    # 1. Products: ten untracked, one tracked and flagged low, one tracked.
    untracked = [ok(client, 'add_product', {'description': f'Part {n}'})['product']
                 for n in range(10)]
    low = ok(client, 'add_product', {'description': 'Flux', 'quantity': 1})['product']
    low = ok(client, 'set_product_stock_flag', {'code': low['code'], 'flag': 'low'})['product']
    assert low['stock_status'] == 'low'
    tracked = ok(client, 'add_product', {'description': 'Solder', 'quantity': 5})['product']

    # 2. A 12-line order with a total, shipping, and a bundle of two unpriced lines.
    lines = [{'product': p['code'], 'quantity': 2, 'unit_price': '1.50'} for p in untracked[:8]]
    lines += [{'product': p['code'], 'quantity': 1, 'bundle_label': 'kit'}
              for p in untracked[8:]]
    lines += [{'product': low['product_id'], 'quantity': 3, 'unit_price': 4},
              {'product': tracked['code'], 'quantity': 10, 'unit_price': 0.25}]
    order = ok(client, 'record_order', {
        'vendor': 'Acme Supply', 'order_number': 'SO-1001', 'order_date': '2026-12-01',
        'details': {'total': '64.50', 'shipping': 5, 'bundles': [{'label': 'kit',
                                                                  'price': '9.00'}]},
        'lines': lines,
    })['order']
    assert order['line_count'] == 12
    assert order['details']['total'] == '64.50'
    assert order['details']['shipping'] == '5.00'
    assert order['details']['bundles'] == [{'label': 'kit', 'price': '9.00'}]
    bundled = [line for line in order['lines'] if line['bundle_label'] == 'kit']
    assert len(bundled) == 2 and all(line['unit_price'] is None for line in bundled)
    by_product = {line['product']['product_id']: line for line in order['lines']}

    # 3. Attachments: an image by URL and a PDF inline to a product, a receipt to a line.
    first = untracked[0]
    with patch('app.services.listing_images.requests.get',
               return_value=FakeResponse(png_bytes())):
        added = ok(client, 'add_attachments', {
            'code': first['code'], 'urls': [IMAGE_URL],
            'files': [{'filename': 'datasheet.pdf', 'content_base64': pdf_b64('specs')}]})
    assert [r['outcome'] for r in added['results']] == ['stored', 'stored']
    image, datasheet = added['attachments']
    receipt_line = by_product[first['product_id']]['purchase_id']
    receipt = ok(client, 'add_attachments', {
        'purchase_id': receipt_line,
        'files': [{'filename': 'receipt.pdf', 'content_base64': pdf_b64('receipt')}]})
    assert receipt['results'][0]['outcome'] == 'stored'

    # 4. The datasheet becomes the primary attachment.
    reordered = ok(client, 'reorder_attachments', {
        'product_id': first['product_id'],
        'attachment_ids': [datasheet['attachment_id'], image['attachment_id']]})
    assert reordered['attachments'][0]['content_type'] == 'application/pdf'

    # 5. The order is listed open and reads back whole.
    listed = ok(client, 'list_orders', {'status': 'open'})['orders']
    assert [(o['order_number'], o['outstanding_count']) for o in listed] == [('SO-1001', 12)]
    got = ok(client, 'get_order', {'vendor': 'Acme Supply', 'order_number': 'SO-1001'})['order']
    assert got['status'] == 'open'
    assert by_product[first['product_id']]['purchase_id'] in [
        line['purchase_id'] for line in got['lines']]
    assert next(line for line in got['lines']
                if line['purchase_id'] == receipt_line)['attachment_count'] == 1

    # 6. Part of the box: counts and locations on three lines.
    counted_untracked = untracked[1]
    first_receipt = ok(client, 'receive_order', {
        'vendor': 'Acme Supply', 'order_number': 'SO-1001',
        'lines': [
            {'purchase_id': by_product[low['product_id']]['purchase_id'], 'count': 4,
             'location': 'Bench', 'sub_location': 'Drawer 1'},
            {'purchase_id': by_product[counted_untracked['product_id']]['purchase_id'],
             'count': 2, 'location': 'Cabinet B'},
            {'purchase_id': by_product[first['product_id']]['purchase_id'],
             'location': 'Cabinet A'},
        ]})
    assert (first_receipt['received'], first_receipt['skipped']) == (3, 0)

    # 7. The rest, as ordered and without counts.
    rest = ok(client, 'receive_order', {'vendor': 'Acme Supply', 'order_number': 'SO-1001'})
    assert (rest['received'], rest['skipped']) == (9, 3)

    # 8. Complete, counted, dated, moved and no longer flagged low.
    done = ok(client, 'get_order', {'vendor': 'Acme Supply', 'order_number': 'SO-1001'})['order']
    assert (done['status'], done['outstanding_count']) == ('complete', 0)
    assert all(line['received_date'] for line in done['lines'])
    assert ok(client, 'list_orders', {'status': 'open'})['orders'] == []

    def product(entry):
        return ok(client, 'get_product', {'product_id': entry['product_id']})['product']

    low_now = product(low)
    assert low_now['quantity'] == 4
    assert low_now['quantity_counted_at'] > low['quantity_counted_at']
    assert (low_now['location'], low_now['sub_location']) == ('Bench', 'Drawer 1')
    assert low_now['stock_status'] is None

    counted_now = product(counted_untracked)
    assert (counted_now['quantity'], counted_now['quantity_tracked']) == (2, True)
    assert counted_now['quantity_counted_at'] is not None
    assert counted_now['location'] == 'Cabinet B'

    tracked_now = product(tracked)
    assert tracked_now['quantity'] == 15
    assert tracked_now['quantity_counted_at'] == tracked['quantity_counted_at']

    first_now = product(first)
    assert (first_now['location'], first_now['quantity_tracked']) == ('Cabinet A', False)
    assert product(untracked[5])['quantity_tracked'] is False
