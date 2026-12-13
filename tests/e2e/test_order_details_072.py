"""E2E: order-level data on the order page, and attachment order (feature 072).

FR-065: the order page shows an order's total, shipping, tax, fees, notes and
bundles when it has any, and nothing extra when it has none. FR-008: a page
showing a product's attachments shows them in display order, so a reorder made
through the API is what the product page shows.

Orders are seeded through ``POST /api/orders``: the order-level data has no web
form, and that route is the one path that records it.
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.test_product_attachments import CARDS

VENDOR = "Acme Supply"


def record_order(page, live_server, order_number, lines, details=None):
    body = {"vendor": VENDOR, "order_number": order_number,
            "order_date": "2026-11-02", "lines": lines}
    if details is not None:
        body["details"] = details
    response = page.request.post(f"{live_server.url}/api/orders", data=body)
    assert response.status == 201, response.text()


def open_order(page, live_server, order_number):
    page.goto(f"{live_server.url}/products/orders/{VENDOR}/{order_number}")
    expect(page.locator("#order-lines tbody tr.order-line").first).to_be_visible()


@pytest.mark.e2e
def test_an_order_with_details_and_a_bundle_shows_them(page, live_server):
    screws, nuts, inserts = live_server.add_test_products([
        {"description": "M3 socket head screws"},
        {"description": "M3 hex nuts"},
        {"description": "Brass inserts"},
    ])
    record_order(
        page, live_server, "ACME-1001",
        lines=[
            {"product": screws.id, "quantity": 100, "unit_price": "0.05", "bundle_label": "M3 kit"},
            {"product": nuts.id, "quantity": 100, "unit_price": "0.02", "bundle_label": "M3 kit"},
            {"product": inserts.id, "quantity": 50, "unit_price": "0.10"},
        ],
        details={"total": "21.40", "shipping": "5.95", "tax": "1.45", "fees": "1.00",
                 "notes": "Kit priced as one", "bundles": [{"label": "M3 kit", "price": "7.00"}]},
    )

    open_order(page, live_server, "ACME-1001")

    card = page.locator("#order-details")
    expect(card).to_be_visible()
    expect(page.locator("#order-details-total")).to_have_text("21.40")
    expect(page.locator("#order-details-shipping")).to_have_text("5.95")
    expect(page.locator("#order-details-tax")).to_have_text("1.45")
    expect(page.locator("#order-details-fees")).to_have_text("1.00")
    expect(page.locator("#order-details-notes")).to_have_text("Kit priced as one")
    bundle = page.locator('#order-bundles .order-bundle[data-label="M3 kit"]')
    expect(bundle).to_contain_text("7.00")

    expect(page.locator("#order-lines thead")).to_contain_text("Bundle")
    expect(page.locator("#order-lines td.line-bundle")).to_have_text(["M3 kit", "M3 kit", ""])


@pytest.mark.e2e
def test_an_order_without_details_shows_no_details_card(page, live_server):
    ferrules = live_server.add_test_products([{"description": "Wire ferrules"}])[0]
    record_order(page, live_server, "ACME-1002",
                 lines=[{"product": ferrules.id, "quantity": 200, "unit_price": "0.01"}])

    open_order(page, live_server, "ACME-1002")

    # The lines table is established above, so these absences are real.
    expect(page.locator("#order-lines tbody tr.order-line")).to_have_count(1)
    expect(page.locator("#order-details")).to_have_count(0)
    expect(page.locator("#order-lines td.line-bundle")).to_have_count(0)
    expect(page.locator("#order-lines thead")).not_to_contain_text("Bundle")


@pytest.mark.e2e
def test_the_product_page_shows_attachments_in_their_new_order(page, live_server):
    product = live_server.add_test_products([{"description": "LM358 op-amp"}])[0]
    ids = live_server.add_product_attachments(product.id, 3)
    reordered = [ids[2], ids[0], ids[1]]

    response = page.request.put(
        f"{live_server.url}/api/products/{product.id}/attachments/order",
        data={"attachment_ids": reordered},
    )
    assert response.status == 200, response.text()

    page.goto(f"{live_server.url}/products/{product.id}")
    expect(page.locator(CARDS)).to_have_count(3)
    images = page.locator(f"{CARDS} img.card-img-top")
    for position, index in enumerate([2, 0, 1]):
        expect(images.nth(position)).to_have_attribute("alt", f"attachment-{index}.png")
