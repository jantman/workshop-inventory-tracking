"""
E2E tests for the product Move page (feature 057, issue #188).

The page is the item Move page's scan machine (MoveManager) driven by
ProductMoveManager, so these tests cover what is particular to products --
the WIT code, products with no location, the JA-label refusal, the product
endpoints and the detail page's Move button -- plus the refusals of US2 on
this page. Every scan goes through waits.scan_on_move_page, which asks the
page how it classifies the value, so no scan here waits on a clock.

Products are seeded through CatalogService directly (milliseconds) rather than
through the Add Product form, which is not under test.
"""

import pytest
from playwright.sync_api import expect

from app.catalog_service import CatalogService
from tests.e2e.waits import scan_on_move_page, wait_for_move_executed

UNKNOWN_CODE = "WIT0000000000"


def _seed(live_server, **fields):
    return CatalogService(live_server.storage).create_product(**fields)


def _open(page, live_server):
    page.goto(f"{live_server.url}/products/move")
    expect(page.locator("#barcode-input")).to_be_focused()
    expect(page.locator("#scanner-status")).to_have_text("Ready")


def _row(page, code):
    return page.locator("#queue-items tr").filter(has_text=code)


def _alerts(page):
    return page.locator("#form-alerts .alert")


@pytest.mark.e2e
def test_shelve_two_products_scan_validate_execute(page, live_server):
    """US1: one product never located, one being moved; both end up shelved."""
    new = _seed(live_server, description="Blue tape")
    moving = _seed(live_server, description="M3 nuts", location="M2", sub_location="Bin 4")
    _open(page, live_server)

    scan_on_move_page(page, new.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, "Drawer 3")
    # Lower case, as a person retyping a scuffed label would.
    scan_on_move_page(page, moving.internal_code.lower())
    scan_on_move_page(page, "T-3")
    scan_on_move_page(page, ">>DONE<<")

    expect(page.locator("#queue-count")).to_have_text("2 items")

    # A product with no location reads "None", not "Unknown" (US1 scenario 1).
    new_row = _row(page, new.internal_code)
    expect(new_row).to_contain_text("Blue tape")
    expect(new_row.locator("td").nth(1)).to_have_text("None")
    expect(new_row.locator("td").nth(3)).to_have_text("M1-A")
    expect(new_row.locator("td").nth(4)).to_have_text("Drawer 3")

    # The existing sub-location is visibly about to be cleared (scenario 5).
    moving_row = _row(page, moving.internal_code)
    expect(moving_row.locator("td").nth(1)).to_have_text("M2")
    expect(moving_row.locator("td").nth(2)).to_have_text("Bin 4")
    expect(moving_row.locator("td").nth(4)).to_have_text("Cleared")

    page.locator("#validate-btn").click()
    expect(page.locator("#validation-section")).to_be_visible()
    expect(new_row.locator("td").nth(5)).to_have_text("validated")
    expect(moving_row.locator("td").nth(5)).to_have_text("validated")
    # Validation refreshes the current location rather than losing it.
    expect(moving_row.locator("td").nth(1)).to_have_text("M2")
    expect(page.locator("#execute-moves-btn")).to_be_enabled()

    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#execute-moves-btn").click()
    wait_for_move_executed(page)

    page.goto(f"{live_server.url}/products/{new.id}")
    expect(page.locator("#product-location")).to_have_text("M1-A")
    expect(page.locator("#product-sub-location")).to_have_text("Drawer 3")

    page.goto(f"{live_server.url}/products/{moving.id}")
    expect(page.locator("#product-location")).to_have_text("T-3")
    expect(page.locator("#product-sub-location")).to_contain_text("Not recorded")


@pytest.mark.e2e
def test_out_of_order_scans_are_refused(page, live_server):
    """US2 scenarios 1 and 5: nothing queued that was not intended. (Scenario
    3, two locations in a row, no longer applies to products: issue #235.)"""
    product = _seed(live_server, description="M3 nuts")
    _open(page, live_server)

    # A location where a product was expected.
    scan_on_move_page(page, "M1-A")
    expect(_alerts(page).last).to_contain_text("Expected Product Code")

    scan_on_move_page(page, product.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, ">>DONE<<")
    expect(page.locator("#queue-count")).to_have_text("1 item")

    # The same product again.
    scan_on_move_page(page, product.internal_code)
    expect(_alerts(page).last).to_contain_text("already in the move queue")
    expect(page.locator("#queue-count")).to_have_text("1 item")


@pytest.mark.e2e
def test_an_inventory_item_label_is_refused_not_taken_as_a_sub_location(page, live_server):
    """US2 / edge case: a JA label after a location would otherwise become
    the product's sub-location."""
    product = _seed(live_server, description="M3 nuts")
    _open(page, live_server)

    scan_on_move_page(page, product.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, "JA000001")
    expect(_alerts(page).last).to_contain_text("Move Items page")

    # Still waiting for this move's sub-location or the next product.
    expect(page.locator("#scanner-status")).to_have_text(
        "Waiting for Product Code or Sub-Location")
    scan_on_move_page(page, ">>DONE<<")
    row = _row(page, product.internal_code)
    expect(row.locator("td").nth(3)).to_have_text("M1-A")
    expect(row.locator("td").nth(4)).not_to_contain_text("JA000001")


@pytest.mark.e2e
def test_a_second_code_before_a_location_groups_the_two(page, live_server):
    """US2 scenario 4 (as changed by 069, #223) and scenario 6, the
    half-entered hint: product then product waits for one shared location."""
    first = _seed(live_server, description="First")
    second = _seed(live_server, description="Second")
    third = _seed(live_server, description="Third")
    _open(page, live_server)

    scan_on_move_page(page, first.internal_code)
    scan_on_move_page(page, second.internal_code)
    expect(page.locator("#scan-group-count")).to_have_text("2 products awaiting a destination")

    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, "Shelf 2")
    expect(page.locator("#queue-count")).to_have_text("2 items")
    for product in (first, second):
        row = _row(page, product.internal_code)
        expect(row.locator("td").nth(3)).to_have_text("M1-A")
        expect(row.locator("td").nth(4)).to_contain_text("Shelf 2")

    # Half-entered: Validate is unavailable and says why.
    scan_on_move_page(page, third.internal_code)
    expect(page.locator("#validate-btn")).to_be_disabled()
    expect(page.locator("#validate-hint")).to_contain_text(
        f"{third.internal_code} has no location yet")


@pytest.mark.e2e
def test_an_unknown_code_fails_validation_and_can_be_removed(page, live_server):
    """US2 scenarios 2 and 7."""
    product = _seed(live_server, description="M3 nuts")
    _open(page, live_server)

    scan_on_move_page(page, UNKNOWN_CODE)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, product.internal_code)
    scan_on_move_page(page, "M2-B")
    scan_on_move_page(page, ">>DONE<<")
    expect(page.locator("#queue-count")).to_have_text("2 items")

    page.locator("#validate-btn").click()
    expect(page.locator("#validation-section")).to_be_visible()
    unknown_row = _row(page, UNKNOWN_CODE)
    expect(unknown_row.locator("td").nth(5)).to_have_text("not_found")
    expect(_row(page, product.internal_code).locator("td").nth(5)).to_have_text("validated")
    expect(page.locator("#execute-moves-btn")).to_be_disabled()

    unknown_row.locator("button[title='Remove from queue']").click()
    expect(page.locator("#queue-count")).to_have_text("1 item")
    expect(page.locator("#execute-moves-btn")).to_be_enabled()


@pytest.mark.e2e
def test_move_from_the_product_page(page, live_server):
    """US3: the detail page's Move button opens the page with the product
    awaiting a destination."""
    # Angle brackets and an ampersand: the description is free text, and the
    # queue must show it literally rather than parse it.
    description = "Washers <spare> & nuts"
    product = _seed(live_server, description=description, location="M2")
    page.goto(f"{live_server.url}/products/{product.id}")

    page.locator("#move-product-btn").click()
    expect(page).to_have_url(f"{live_server.url}/products/move?code={product.internal_code}")

    pending = page.locator("#pending-moves tbody tr")
    expect(pending).to_have_count(1)
    expect(pending).to_contain_text(product.internal_code)
    # Its current location arrives through the lookup.
    expect(pending.locator(".pending-current-location")).to_have_text("M2")
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Destination")

    scan_on_move_page(page, "T-5")
    expect(page.locator("#queue-count")).to_have_text("1 item")
    row = _row(page, product.internal_code)
    expect(row.locator("td").nth(0)).to_contain_text(description)
    expect(row.locator("td").nth(1)).to_have_text("M2")
    expect(row.locator("td").nth(3)).to_have_text("T-5")


def _type_scan(page, value):
    """Type and terminate one scan without waiting on its outcome -- for the
    one test that has to scan while a lookup is deliberately held open."""
    barcode = page.locator("#barcode-input")
    barcode.fill("")
    barcode.type(value)
    barcode.press("Enter")


@pytest.mark.e2e
def test_a_scan_during_a_slow_lookup_is_not_lost(page, live_server):
    """Queueing a move awaits a lookup; the scanner does not. The next product
    scanned while that lookup is outstanding must start its own move, and the
    first must be queued once, with its sub-location."""
    first = _seed(live_server, description="First")
    second = _seed(live_server, description="Second")
    _open(page, live_server)

    # Hold every product lookup until the test releases it: the slow network,
    # made deterministic rather than raced.
    held = []
    page.route("**/api/products/by-code/**", lambda route: held.append(route))

    scan_on_move_page(page, first.internal_code)
    scan_on_move_page(page, "M1-A")
    with page.expect_request("**/api/products/by-code/**"):
        _type_scan(page, "Drawer 3")
    # The move is off the scanner before its lookup returns...
    expect(page.locator("#scanner-status")).to_have_text("Ready for Product Code")
    # ...so the next product starts a move of its own.
    _type_scan(page, second.internal_code)
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Location")
    expect(page.locator("#queue-count")).to_have_text("0 items")
    # A round trip flushes the route event to the handler before it is read.
    page.evaluate("1")
    assert len(held) == 1

    held[0].continue_()
    page.unroute("**/api/products/by-code/**")
    expect(page.locator("#queue-count")).to_have_text("1 item")
    # The late completion left the second product's move alone.
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Location")
    assert page.evaluate("() => window.moveManager.currentId") == second.internal_code

    scan_on_move_page(page, "M2-B")
    scan_on_move_page(page, ">>DONE<<")
    expect(page.locator("#queue-count")).to_have_text("2 items")
    first_rows = _row(page, first.internal_code)
    expect(first_rows).to_have_count(1)
    expect(first_rows.locator("td").nth(4)).to_have_text("Drawer 3")
    expect(_row(page, second.internal_code).locator("td").nth(3)).to_have_text("M2-B")


@pytest.mark.e2e
def test_a_partly_failed_execute_says_what_moved_and_what_did_not(page, live_server):
    """A sub-location too long for its column passes validation (which only
    looks the product up) and fails at execute; the other move commits."""
    good = _seed(live_server, description="Good")
    bad = _seed(live_server, description="Bad")
    too_long = "S" * 101
    _open(page, live_server)

    scan_on_move_page(page, good.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, bad.internal_code)
    scan_on_move_page(page, "M2-B")
    scan_on_move_page(page, too_long)
    expect(page.locator("#queue-count")).to_have_text("2 items")

    page.locator("#validate-btn").click()
    expect(page.locator("#execute-moves-btn")).to_be_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#execute-moves-btn").click()

    alert = _alerts(page).last
    expect(alert).to_contain_text("Moved 1 of 2 products")
    expect(alert).to_contain_text(bad.internal_code)
    expect(alert).to_contain_text("longer than 100 characters")

    # The committed move has left the queue; the failed one stays, marked.
    expect(page.locator("#queue-count")).to_have_text("1 item")
    expect(_row(page, bad.internal_code).locator("td").nth(5)).to_have_text("error")
    expect(page.locator("#execute-moves-btn")).to_be_disabled()

    page.goto(f"{live_server.url}/products/{good.id}")
    expect(page.locator("#product-location")).to_have_text("M1-A")
    page.goto(f"{live_server.url}/products/{bad.id}")
    expect(page.locator("#product-location")).to_contain_text("Not recorded")


@pytest.mark.e2e
def test_a_refused_duplicate_leaves_the_open_move_open(page, live_server):
    """B is half-entered (location scanned) when an already-queued A is
    scanned. A is refused -- and B must stay open for its sub-location, not
    be queued behind the refusal and then queued again."""
    a = _seed(live_server, description="A")
    b = _seed(live_server, description="B")
    _open(page, live_server)

    scan_on_move_page(page, a.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, "Bin 1")
    scan_on_move_page(page, b.internal_code)
    scan_on_move_page(page, "M2-B")
    scan_on_move_page(page, a.internal_code)
    expect(_alerts(page).last).to_contain_text("already in the move queue")
    expect(page.locator("#queue-count")).to_have_text("1 item")
    expect(page.locator("#scanner-status")).to_have_text(
        "Waiting for Product Code or Sub-Location")

    scan_on_move_page(page, "Bin 2")
    expect(page.locator("#queue-count")).to_have_text("2 items")
    b_rows = _row(page, b.internal_code)
    expect(b_rows).to_have_count(1)
    expect(b_rows.locator("td").nth(4)).to_have_text("Bin 2")


@pytest.mark.e2e
def test_a_move_queued_during_execute_is_kept(page, live_server):
    """Scanning stays available while Execute's request is in flight. A move
    queued in that window was never submitted, so the batch's result -- here
    a partial one -- must not take it off the queue."""
    good = _seed(live_server, description="Good")
    bad = _seed(live_server, description="Bad")
    later = _seed(live_server, description="Later")
    _open(page, live_server)

    scan_on_move_page(page, good.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, bad.internal_code)
    scan_on_move_page(page, "M2-B")
    scan_on_move_page(page, "S" * 101)
    page.locator("#validate-btn").click()
    expect(page.locator("#execute-moves-btn")).to_be_enabled()

    held = []
    page.route("**/api/products/batch-move", lambda route: held.append(route))
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request("**/api/products/batch-move"):
        page.locator("#execute-moves-btn").click()

    # While the batch is in flight, another product is queued and validated.
    scan_on_move_page(page, later.internal_code)
    scan_on_move_page(page, "T-9")
    scan_on_move_page(page, ">>DONE<<")
    expect(page.locator("#queue-count")).to_have_text("3 items")
    page.locator("#validate-btn").click()
    later_row = _row(page, later.internal_code)
    expect(later_row.locator("td").nth(5)).to_have_text("validated")

    page.evaluate("1")
    assert len(held) == 1
    held[0].continue_()
    page.unroute("**/api/products/batch-move")

    expect(_alerts(page).last).to_contain_text("Moved 1 of 2 products")
    # The committed move left; the failure and the unsubmitted move stayed.
    expect(page.locator("#queue-count")).to_have_text("2 items")
    expect(_row(page, good.internal_code)).to_have_count(0)
    expect(_row(page, bad.internal_code).locator("td").nth(5)).to_have_text("error")
    expect(later_row.locator("td").nth(5)).to_have_text("validated")
    expect(later_row.locator("td").nth(3)).to_have_text("T-9")


# Feature 059 (issue #195): a product's location is free text, not the item
# page's M*/T*/Other convention, so where the page waits for a location any
# text is one.


@pytest.mark.e2e
def test_preselected_products_take_a_free_text_location(page, live_server):
    """US1: the scan the issue reports refused, from the hand-off path."""
    one = _seed(live_server, description="Blue tape", location="Garage")
    two = _seed(live_server, description="Red tape")
    page.goto(f"{live_server.url}/products/move?code={one.internal_code},{two.internal_code}")
    expect(page.locator("#pending-moves tbody tr")).to_have_count(2)
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Destination")

    scan_on_move_page(page, "eShop Shelf3")
    expect(page.locator("#queue-count")).to_have_text("2 items")
    expect(_alerts(page)).to_have_count(0)
    # Free text straight after the group's location is its sub-location.
    scan_on_move_page(page, "Top Bin")
    scan_on_move_page(page, ">>DONE<<")
    for product in (one, two):
        row = _row(page, product.internal_code)
        expect(row.locator("td").nth(3)).to_have_text("eShop Shelf3")
        expect(row.locator("td").nth(4)).to_have_text("Top Bin")

    page.locator("#validate-btn").click()
    expect(page.locator("#execute-moves-btn")).to_be_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#execute-moves-btn").click()
    wait_for_move_executed(page)

    page.goto(f"{live_server.url}/products/{one.id}")
    expect(page.locator("#product-location")).to_have_text("eShop Shelf3")
    expect(page.locator("#product-sub-location")).to_have_text("Top Bin")


@pytest.mark.e2e
def test_hand_scanned_products_take_a_free_text_location(page, live_server):
    """US2: code, location, sub-location, by hand."""
    first = _seed(live_server, description="Blue tape")
    second = _seed(live_server, description="Red tape")
    _open(page, live_server)
    expect(page.locator("#barcode-input + .form-text")).to_contain_text("WoodshopShelf")

    scan_on_move_page(page, first.internal_code)
    # The prompt ends where the item page quotes its M*/T*/Other convention.
    expect(page.locator("#status-text")).to_have_text(
        f"Product Code {first.internal_code} scanned. Now scan or enter the location.")
    scan_on_move_page(page, "WoodshopShelf")
    scan_on_move_page(page, "Drawer 2")
    scan_on_move_page(page, second.internal_code)
    scan_on_move_page(page, "Garage Rack")
    scan_on_move_page(page, ">>DONE<<")

    expect(page.locator("#queue-count")).to_have_text("2 items")
    expect(_alerts(page).filter(has_text="Expected")).to_have_count(0)
    first_row = _row(page, first.internal_code)
    expect(first_row.locator("td").nth(3)).to_have_text("WoodshopShelf")
    expect(first_row.locator("td").nth(4)).to_have_text("Drawer 2")
    second_row = _row(page, second.internal_code)
    expect(second_row.locator("td").nth(3)).to_have_text("Garage Rack")
    expect(second_row.locator("td").nth(4)).to_have_text("None")


@pytest.mark.e2e
def test_free_text_is_still_refused_where_no_location_is_expected(page, live_server):
    """Edge cases: free text with no product to locate is refused, and no
    refusal quotes the item page's location convention."""
    waiting = _seed(live_server, description="Blue tape")
    other = _seed(live_server, description="Red tape")
    _open(page, live_server)

    scan_on_move_page(page, "WoodshopShelf")
    expect(_alerts(page).last).to_contain_text("Expected Product Code")
    expect(page.locator("#queue-count")).to_have_text("0 items")

    page.goto(f"{live_server.url}/products/move?code={waiting.internal_code}")
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Destination")
    scan_on_move_page(page, other.internal_code)
    expect(_alerts(page).last).to_contain_text(
        "1 product is waiting for a destination, and a Product Code is not one. "
        "Please scan the location they are going to.")


@pytest.mark.e2e
def test_item_shaped_text_after_a_location_is_the_sub_location(page, live_server):
    """Issue #235: metric fastener bins (M8) and anything else that looks like
    an item location are a product's sub-location when scanned straight after
    its location, not "two locations in a row"."""
    first = _seed(live_server, description="M8 hex nuts")
    second = _seed(live_server, description="Thread inserts")
    third = _seed(live_server, description="Misc hardware")
    _open(page, live_server)

    scan_on_move_page(page, first.internal_code)
    scan_on_move_page(page, "FastenerBins")
    scan_on_move_page(page, "M8")
    scan_on_move_page(page, second.internal_code)
    scan_on_move_page(page, "FastenerBins")
    scan_on_move_page(page, "T-3")
    scan_on_move_page(page, third.internal_code)
    scan_on_move_page(page, "M1-A")
    scan_on_move_page(page, "Other")
    scan_on_move_page(page, ">>DONE<<")

    expect(page.locator("#queue-count")).to_have_text("3 items")
    expect(_alerts(page)).to_have_count(0)
    for product, location, sub_location in (
            (first, "FastenerBins", "M8"),
            (second, "FastenerBins", "T-3"),
            (third, "M1-A", "Other")):
        row = _row(page, product.internal_code)
        expect(row.locator("td").nth(3)).to_have_text(location)
        expect(row.locator("td").nth(4)).to_have_text(sub_location)

    page.locator("#validate-btn").click()
    expect(page.locator("#execute-moves-btn")).to_be_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#execute-moves-btn").click()
    wait_for_move_executed(page)

    page.goto(f"{live_server.url}/products/{first.id}")
    expect(page.locator("#product-location")).to_have_text("FastenerBins")
    expect(page.locator("#product-sub-location")).to_have_text("M8")


@pytest.mark.e2e
def test_an_item_shaped_sub_location_applies_to_a_group(page, live_server):
    """Issue #235, group path: after a group's location, M8 is the
    sub-location for all of them."""
    one = _seed(live_server, description="M8 washers")
    two = _seed(live_server, description="M8 lock washers")
    page.goto(f"{live_server.url}/products/move?code={one.internal_code},{two.internal_code}")
    expect(page.locator("#pending-moves tbody tr")).to_have_count(2)
    expect(page.locator("#scanner-status")).to_have_text("Waiting for Destination")

    scan_on_move_page(page, "FastenerBins")
    expect(page.locator("#queue-count")).to_have_text("2 items")
    scan_on_move_page(page, "M8")
    scan_on_move_page(page, ">>DONE<<")

    for product in (one, two):
        row = _row(page, product.internal_code)
        expect(row.locator("td").nth(3)).to_have_text("FastenerBins")
        expect(row.locator("td").nth(4)).to_have_text("M8")
    expect(_alerts(page)).to_have_count(0)
