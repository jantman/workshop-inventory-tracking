"""E2E: deleting a product (feature 077).

No ``fetch`` and no dialog on the delete path: the control is a link and the deletion is a
form POST that redirects, so every wait is an ``expect()`` on the page arrived at.

Author: Jason Antman, 2026.
"""

import pytest
from playwright.sync_api import expect

from app.catalog_service import CatalogService
from app.database import Photo, ProductAttachment, ProductIdentifier

pytestmark = pytest.mark.e2e

ASIN = {'id_type': 'VENDOR', 'value': 'B0TESTDUPE', 'vendor': 'Amazon'}


def open_delete_page(page, live_server, product):
    page.goto(f"{live_server.url}/products/{product.id}")
    page.click("#delete-product-btn")
    expect(page.locator("#cancel-delete-product")).to_be_visible()


def scan(page, text):
    """Type into the global scan box and terminate it the way a wedge does"""
    page.click("#global-scan-input")
    page.keyboard.type(text)
    page.keyboard.press("Enter")


def test_delete_a_duplicate_then_scan_its_label(page, live_server):
    duplicate, kept = live_server.add_test_products([
        {'description': 'Duplicate widget', 'tags': ['blue'], 'identifiers': [ASIN],
         'specifications': [{'name': 'Color', 'value': 'Blue'}]},
        {'description': 'Kept widget', 'tags': ['blue']},
    ])
    live_server.add_product_attachments(duplicate.id, 2)

    open_delete_page(page, live_server, duplicate)
    expect(page.locator("#delete-description")).to_have_text("Duplicate widget")
    expect(page.locator("#delete-identifiers")).to_contain_text("B0TESTDUPE")
    expect(page.locator("#delete-attachment-count")).to_have_text("2")
    page.click("#confirm-delete-product")

    # .alert-info, because main.js closes a success alert after 5 seconds.
    expect(page.locator(".alert-info.alert-dismissible")).to_contain_text("Amazon VENDOR B0TESTDUPE")
    expect(page.get_by_role("link", name="Kept widget")).to_be_visible()
    expect(page.get_by_role("link", name="Duplicate widget")).to_have_count(0)

    service = CatalogService(live_server.storage)
    assert service.get_product(duplicate.id) is None
    assert [t.name for t in service.get_product(kept.id).tags] == ['blue']
    with service._session() as session:
        assert session.query(ProductIdentifier).filter_by(product_id=duplicate.id).count() == 0
        assert session.query(ProductAttachment).filter_by(product_id=duplicate.id).count() == 0
        assert session.query(Photo).count() == 0

    scan(page, duplicate.internal_code)
    expect(page.locator("#unknown-product-code")).to_contain_text(
        f"No product carries the code {duplicate.internal_code}")


def test_cancel_changes_nothing(page, live_server):
    product, = live_server.add_test_products([{'description': 'Kept widget'}])

    open_delete_page(page, live_server, product)
    page.click("#cancel-delete-product")

    expect(page.locator("#internal-code")).to_have_text(product.internal_code)


def test_a_product_with_a_purchase_offers_no_delete(page, live_server):
    product, = live_server.add_test_products([{'description': 'Bought widget'}])
    CatalogService(live_server.storage).record_purchase(product.id, 'Store', quantity=1)

    open_delete_page(page, live_server, product)

    expect(page.locator("#delete-product-refused")).to_contain_text("1 purchase")
    expect(page.locator("#confirm-delete-product")).to_have_count(0)
