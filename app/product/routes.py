"""
Product catalog routes.

Thin by design (Constitution II): no ORM queries and no raw SQL live here.
Everything delegates to CatalogService. Server-rendered pages return HTML,
``/api/*`` returns JSON, and errors go through the project's existing exceptions
rather than any new error machinery.
"""

import dataclasses
import json
import logging
import re
from decimal import Decimal
from functools import partial
from typing import Any, List, Optional
from urllib.parse import unquote, urlparse

from flask import current_app, flash, jsonify, redirect, render_template, request, url_for

from app import csrf
from app.catalog_service import (
    AMAZON_ORDER_VENDOR,
    AMAZON_VENDOR,
    DETAIL_FIELD_MAX_LENGTHS,
    DIGIKEY_ORDER_VENDOR,
    DIGIKEY_VENDOR,
    KEEP,
    MCMASTER_ORDER_VENDOR,
    MCMASTER_VENDOR,
    VENDOR_SCOPED_TYPES,
    CatalogService,
    vendor_page_links,
)
from app.database import Product
from app.services import order_vendors
from app.exceptions import (
    AuthenticationError, CaptureDecisionRequired, ConfigurationError,
    DuplicateItemError, ItemNotFoundError, RateLimitError, TemporaryError,
    ValidationError, WorkshopInventoryError,
)
from app.models import (
    AmazonOrder,
    CapturedBarcode,
    IdentifierType,
    ImageCaptureResult,
    LISTING_DETAIL_FIELDS,
    ListingCapture,
    McMasterOrder,
    OPERATOR_IDENTIFIER_TYPES,
    ProductDeletion,
)
from app.photo_service import PhotoService
from app.product import bp
from app.services.listing_images import add_files, store_listing_images
from app.utils import internal_id
from app.utils.batch_move import batch_result, parse_moves
from app.utils.clock import local_date
from app.utils.file_intake import entries_from_json, first_refusal, intake_status, outcome_json
from app.utils.handoff import resolve_product_handoff
from app.utils.json_ready import attachment_json, json_ready


logger = logging.getLogger(__name__)


def _get_storage_backend():
    """Get the storage backend for the current app context"""
    if 'STORAGE_BACKEND' in current_app.config:
        return current_app.config['STORAGE_BACKEND']

    from app.mariadb_storage import MariaDBStorage
    return MariaDBStorage()


def _get_catalog_service() -> CatalogService:
    """Get the catalog service bound to this app's storage backend"""
    return CatalogService(_get_storage_backend())


def _get_digikey_client():
    """This app's DigiKey client, or None when it is not configured.

    None is an ordinary state and every DigiKey route handles it by saying so
    (024 FR-036). A test injects a fake by setting ``app.config['DIGIKEY_CLIENT']``.
    """
    return current_app.config.get('DIGIKEY_CLIENT')


def _product_or_404(service: CatalogService, product_id: int):
    """Load a product or raise the project's not-found exception"""
    product = service.get_product(product_id)
    if product is None:
        raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))
    return product


def _form_specifications(form) -> list:
    """Pair the repeating specification inputs into entries, in DOM order.

    Every row posts under the same two names, so position is the only thing
    linking a name to its value -- and ``zip`` rather than an index walk because
    a walk would raise if the two lists ever came back different lengths.
    Nothing is validated here; the service is what decides what a valid entry is.
    """
    return [
        {'name': name, 'value': value}
        for name, value in zip(form.getlist('spec_name'), form.getlist('spec_value'))
    ]


def _form_product_fields(form) -> dict:
    """Pull the product fields out of a submitted form"""
    return {
        'description': form.get('description', ''),
        'manufacturer': form.get('manufacturer'),
        'manufacturer_part_number': form.get('manufacturer_part_number'),
        'specifications': _form_specifications(form),
        'category_path': form.get('category_path'),
        'location': form.get('location'),
        'sub_location': form.get('sub_location'),
        'notes': form.get('notes'),
        'reorder_threshold': form.get('reorder_threshold'),
    }


def _redisplay_values(form) -> dict:
    """What the operator typed, shaped for the form partial after a refusal.

    ``form.to_dict()`` keeps only the last value of a repeated field, which would
    silently drop every specification row but one. The rows are therefore paired
    back explicitly -- re-rendering the stored product instead would discard the
    edit the operator is being asked to correct.
    """
    values = form.to_dict()
    values['specifications'] = _form_specifications(form)
    return values


# The distributor-label fields the create form offers for editing. The values
# come off the scanned label uncoerced (FR-017) and the operator may amend any of
# them before saving.
ECIA_PREFILL_FIELDS = (
    ('distributor_part_number', 'Distributor part number'),
    ('quantity', 'Quantity'),
    ('order_reference', 'Order reference'),
    ('supplier_order_reference', 'Supplier order reference'),
    ('date_code', 'Date code'),
)


def _ecia_note(form) -> str:
    """Render the submitted distributor-label fields as a note block.

    These have no column of their own: quantity and order references describe a
    *purchase*, and a scanned label does not tell us which vendor to file one
    against. Rather than offer them for editing and then drop them -- which is
    what used to happen -- they are kept verbatim on the product, so the operator
    can raise the purchase from them later.

    Args:
        form: The submitted form.

    Returns:
        A note block, or an empty string when the label carried none of them.
    """
    lines = [
        f"{label}: {form.get('ecia_' + key).strip()}"
        for key, label in ECIA_PREFILL_FIELDS
        if (form.get('ecia_' + key) or '').strip()
    ]
    if not lines:
        return ''
    return "From the distributor label:\n" + "\n".join(lines)


def _split_tags(raw) -> list:
    """Split a comma-separated tag field into names"""
    if not raw:
        return []
    return [part.strip() for part in raw.split(',') if part.strip()]


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@bp.route('/products')
def product_search():
    """The catalog list, with text search and category/tag/stock/missing filters."""
    service = _get_catalog_service()
    filters = {
        'q': request.args.get('q', ''),
        'category': request.args.get('category', ''),
        'tag': request.args.get('tag', ''),
        'stock': request.args.get('stock', ''),
        'spec_name': request.args.get('spec_name', ''),
        'spec_value': request.args.get('spec_value', ''),
        'missing': request.args.get('missing', ''),
    }

    try:
        products = service.search_products(
            query=filters['q'],
            category=filters['category'],
            tag=filters['tag'],
            stock=filters['stock'],
            spec_name=filters['spec_name'],
            spec_value=filters['spec_value'],
            missing=filters['missing'],
        )
    except ValidationError as e:
        flash(e.message, 'error')
        products = []

    # Where a scan of a deleted product's label lands (077 FR-007). Looked up
    # rather than read off an empty list: a filter can empty the list for a live
    # code, and another product's notes can mention a dead one.
    unknown_code = None
    code = filters['q'].strip().upper()
    if internal_id.is_internal_id(code):
        if service.find_product_by_identifier(
                code, id_type=IdentifierType.INTERNAL.value) is None:
            unknown_code = code

    return render_template(
        'product/search.html',
        title='Products',
        products=products,
        filters=filters,
        unknown_code=unknown_code,
    )


@bp.route('/products/new', methods=['GET', 'POST'])
def product_new():
    """Create a product.

    Accepts ``?identifier=`` and ``?id_type=`` so an unrecognized scan can land
    here with the scanned code already attached rather than dead-ending (FR-018).
    """
    service = _get_catalog_service()

    if request.method == 'POST':
        fields = _form_product_fields(request.form)
        identifiers = []
        identifier_value = request.form.get('identifier_value', '').strip()
        if identifier_value:
            identifiers.append({
                'id_type': request.form.get('identifier_type', 'MPN'),
                'value': identifier_value,
                'vendor': request.form.get('identifier_vendor'),
                'override': request.form.get('identifier_override') == 'on',
            })

        # A DigiKey part capture posts its DigiKey part number alongside the
        # manufacturer's, so the product scans back from either (024 FR-028).
        digikey_part_number = (request.form.get('digikey_part_number') or '').strip()
        if digikey_part_number:
            identifiers.append({
                'id_type': IdentifierType.DISTRIBUTOR.value,
                'value': digikey_part_number,
                'vendor': DIGIKEY_VENDOR,
            })

        label_note = _ecia_note(request.form)
        if label_note:
            fields['notes'] = '\n\n'.join(
                part for part in (fields.get('notes'), label_note) if part
            )

        try:
            product = service.create_product(
                identifiers=identifiers,
                tags=_split_tags(request.form.get('tags')),
                **fields
            )
        except ValidationError as e:
            flash(str(e.message), 'error')
            return render_template(
                'product/add.html',
                title='Add Product',
                form_data=_redisplay_values(request.form),
                prefill={},
                identifier_types=OPERATOR_IDENTIFIER_TYPES,
            )

        # The slow, partially-failing half, after the transaction has already
        # committed (024 FR-041). A datasheet DigiKey cannot serve must cost the
        # datasheet and never the product -- the same split store_listing_images
        # was written for.
        documents = [
            url for url in (
                request.form.get('digikey_photo_url'),
                request.form.get('digikey_datasheet_url'),
            )
            if (url or '').startswith(('http://', 'https://'))
        ]
        if documents:
            outcome = store_listing_images(
                product.id, documents, _get_storage_backend()
            )
            if getattr(outcome, 'stored', 0):
                flash(f'Attached {outcome.stored} file(s) from DigiKey.', 'info')

        flash(f'Created "{product.description}".', 'success')
        return redirect(url_for('product.product_detail', product_id=product.id))

    # Everything a scan yielded arrives as query parameters so the create form
    # opens already carrying it -- an unknown scan offers creation, never an
    # error (FR-018), and every extracted value stays editable (FR-017).
    ecia_fields = {
        key: request.args[key]
        for key, _label in ECIA_PREFILL_FIELDS
        if request.args.get(key)
    }

    prefill = {
        'identifier_value': request.args.get('identifier', ''),
        'identifier_type': request.args.get('id_type', 'MPN'),
        'description': request.args.get('description', ''),
        'raw_scan': request.args.get('raw_scan', ''),
        'ecia_fields': ecia_fields,
    }

    # 024 FR-033: a scanned bag whose part this catalog does not hold, from an
    # order it did not capture, used to arrive as the four or five values the
    # label itself carries. If DigiKey is configured, fill in what they know
    # about the part as well.
    #
    # Silent when it fails, deliberately: the operator is looking at a draft, not
    # at a DigiKey screen, and the pre-024 draft is still a perfectly good one.
    distributor_part_number = ecia_fields.get('distributor_part_number')
    client = _get_digikey_client()
    if client is not None and distributor_part_number and not prefill['description']:
        try:
            part = client.get_part(distributor_part_number)
        except WorkshopInventoryError:
            part = None
        if part is not None:
            prefill.update({
                'description': part.description,
                'manufacturer': part.manufacturer,
                'manufacturer_part_number': part.manufacturer_part_number,
                # DigiKey's category is deliberately absent (040 FR-010). It
                # landed in the visible Category box, which is better than the
                # hidden field the part-capture page used to post but still the
                # vendor's vocabulary one accepted default away from being a
                # branch of the shop's category tree -- which is built from the
                # values products carry (issue #138). Everything else here is a
                # fact about the part; the category is a statement about this
                # workshop, and only the operator can make it.
                'digikey_part_number': part.digikey_part_number or distributor_part_number,
                'digikey_datasheet_url': part.datasheet_url,
                'digikey_photo_url': part.photo_url,
                'specifications': [
                    {'name': name, 'value': value} for name, value in part.parameters
                ],
            })
    return render_template(
        'product/add.html',
        title='Add Product',
        form_data={},
        prefill=prefill,
        identifier_types=OPERATOR_IDENTIFIER_TYPES,
    )


@bp.route('/products/move')
def product_move():
    """The scan-driven batch move page for products (057).

    The same page as Move Items, worded for products and driven by
    ``ProductMoveManager``. ``?code=`` hands it products to move -- the detail
    page's Move button sends one -- using the item page's hand-off convention.

    A static rule, so Werkzeug ranks it above ``/products/<product_code>``
    exactly as it does ``/products/new``.
    """
    handoff = resolve_product_handoff(request.args.get('code'), _get_catalog_service())
    return render_template(
        'product/move.html',
        title='Move Products',
        preselected_items=handoff.preselected_items,
        rejected_items=handoff.rejected_items,
    )


def _received_total(purchases: list) -> int:
    """Everything received into a product to date, for the Stock card (039 FR-012).

    Receiving only moves a count that already exists -- `receive_purchase`
    guards on `product.quantity is not None` -- so everything received into an
    untracked product left the count at zero. "Receive a hundred, then start
    counting" is the likeliest way to meet issue #139, and this is what the
    operator would otherwise reconstruct from the order history by hand.

    Arithmetic over purchases the caller already fetched, not a second query.
    A purchase with no recorded quantity contributes nothing (FR-014). Shared by
    the desktop product page and the handheld product screen (068 D8).
    """
    return sum(p.quantity for p in purchases if not p.is_outstanding and p.quantity)


@bp.route('/products/<int:product_id>')
def product_detail(product_id):
    """Show everything known about one product."""
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)

    from app.photo_service import PhotoService

    purchases = service.get_purchase_history(product_id)

    with PhotoService(_get_storage_backend()) as photos:
        attachments = [a.to_dict() for a in photos.get_product_attachments(product_id)]
        purchase_attachments = {
            purchase.id: [a.to_dict() for a in photos.get_purchase_attachments(purchase.id)]
            for purchase in purchases
        }

    return render_template(
        'product/detail.html',
        title=product.description,
        product=product,
        purchases=purchases,
        latest_price=service.get_latest_price(product_id),
        from_scan=bool(request.args.get('from_scan')),
        outstanding=[p for p in purchases if p.is_outstanding],
        received_total=_received_total(purchases),
        attachments=attachments,
        purchase_attachments=purchase_attachments,
        identifier_types=OPERATOR_IDENTIFIER_TYPES,
        listing_link=_missing_details_link(product),
        vendor_links=vendor_page_links(product.identifiers),
    )


def _missing_details_link(product):
    """Where to fill this product in, when it has no details and we know (044 FR-018).

    "Missing details" is the derived rule -- no specification rows -- and the
    link is only offered for a product carrying an Amazon ASIN. A McMaster
    listing address can be built too (the order page's checklist does), but this
    page has not been extended to it. A product with nothing to link to gets no
    nagging.
    """
    if product.specifications:
        return None
    for identifier in product.identifiers:
        if (identifier.id_type == IdentifierType.VENDOR.value
                and identifier.vendor == AMAZON_VENDOR):
            return AMAZON_ORDER_VENDOR.listing_url(identifier.value)
    return None


@bp.route('/products/<product_code>')
def product_by_code(product_code):
    """Reach a product by the permanent code printed on its label (009 FR-015).

    **Redirects rather than rendering.** 009 FR-015 asks for the same content
    and the same actions as the canonical page; a redirect makes that identical
    by construction instead of a claim to test, and keeps product_detail's
    assembly of purchases, photos and prices in one place. The record number
    stays canonical (009 FR-017), and the address bar is where that is said.

    **The code is upper-cased here, not in internal_id.** Crockford base32 omits
    I, L, O and U precisely so a person can retype a scuffed label, and someone
    typing a code into an address bar is that person. Its alphabet is
    uppercase-only, so folding is injective and cannot reach a different product
    (009 FR-018). Loosening ``internal_id.is_internal_id`` instead would make
    ``witabc...`` an internal code to the *scanner*, changing a classification
    that resolves today (009 FR-008) for a convenience owed to one route.

    Werkzeug ranks argument-free rules above parameterized ones and the integer
    converter above the string one, so ``/products/new`` and ``/products/42``
    keep their own handlers. That is defined behaviour, and
    ``tests/unit/test_product_routes.py`` pins it because it would otherwise
    fail silently and far from its cause.
    """
    code = product_code.upper()
    if not internal_id.is_internal_id(code):
        raise ItemNotFoundError(f"No product carries the code {product_code}")

    service = _get_catalog_service()
    product = service.find_product_by_identifier(
        code, id_type=IdentifierType.INTERNAL.value
    )
    if product is None:
        raise ItemNotFoundError(f"No product carries the code {code}")

    return redirect(url_for('product.product_detail', product_id=product.id))


@bp.route('/products/<int:product_id>/edit', methods=['GET', 'POST'])
def product_edit(product_id):
    """Edit a product's own fields."""
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)

    if request.method == 'POST':
        try:
            product = service.update_product(product_id, **_form_product_fields(request.form))
            product = service.set_tags(product_id, _split_tags(request.form.get('tags')))
        except ValidationError as e:
            flash(str(e.message), 'error')
            # form_data, not just the product: re-rendering the unchanged DB row
            # would silently discard everything the operator had typed.
            return render_template(
                'product/edit.html',
                title='Edit Product',
                product=product,
                form_data=_redisplay_values(request.form),
            )

        flash('Saved.', 'success')
        return redirect(url_for('product.product_detail', product_id=product_id))

    return render_template('product/edit.html', title='Edit Product', product=product)


@bp.route('/products/<int:product_id>/delete', methods=['GET', 'POST'])
def product_delete(product_id: int):
    """Remove a product recorded in error (077).

    GET confirms and POST deletes, as ``purchase_delete`` does. A product with
    purchases gets the same page saying why it cannot be deleted.
    """
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)

    if request.method == 'POST':
        try:
            deletion = service.delete_product(product_id)
        except ValidationError as e:
            # A purchase was added since the page was opened, which will now
            # say so.
            flash(e.message, 'error')
            return redirect(url_for('product.product_delete', product_id=product_id))
        if deletion is None:
            raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))

        # Not 'success': main.js closes those after 5 seconds, and this may be
        # the only list of identifiers to add to the product that was kept.
        flash(_product_deleted_sentence(deletion), 'info')
        return redirect(url_for('product.product_search'))

    with PhotoService(_get_storage_backend()) as photos:
        attachment_count = len(photos.get_product_attachments(product_id))

    return render_template(
        'product/product_delete.html',
        title='Delete a Product',
        product=product,
        attachment_count=attachment_count,
    )


def _product_deleted_sentence(deletion: ProductDeletion) -> str:
    """What was removed. Names the identifiers, in case one belongs elsewhere."""
    product = deletion.product
    sentence = f"Deleted {product['description']} ({product['internal_code']})."
    identifiers = [
        ' '.join(part for part in (i['vendor'], i['id_type'], i['value']) if part)
        for i in product['identifiers'] if i['id_type'] != IdentifierType.INTERNAL.value
    ]
    if identifiers:
        sentence += f" Its identifiers went with it: {', '.join(identifiers)}."
    # Kept on the product itself, so usually not among the identifiers.
    part_number = product['manufacturer_part_number']
    if part_number and part_number not in [i['value'] for i in product['identifiers']]:
        maker = f"{product['manufacturer']} " if product['manufacturer'] else ''
        sentence += f" Its manufacturer part number was {maker}{part_number}."
    if deletion.attachments_deleted:
        noun = 'file' if deletion.attachments_deleted == 1 else 'files'
        sentence += f" {deletion.attachments_deleted} attached {noun} went with it."
    return sentence


@bp.route('/products/<int:product_id>/purchases/new', methods=['GET', 'POST'])
def purchase_new(product_id):
    """Record a purchase against an existing product (FR-004, FR-019)."""
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)

    if request.method == 'POST':
        try:
            service.record_purchase_with_pack(
                product_id,
                # 058: the capture page's pack fields. Blank on a POST from a
                # form that predates them, which records exactly as before.
                packs=request.form.get('packs'),
                pack_size=request.form.get('pack_size'),
                pack_price=request.form.get('pack_price'),
                vendor=request.form.get('vendor', ''),
                vendor_item_id=request.form.get('vendor_item_id'),
                listing_title=request.form.get('listing_title'),
                order_date=request.form.get('order_date'),
                received_date=request.form.get('received_date'),
                quantity=request.form.get('quantity'),
                unit_price=request.form.get('unit_price'),
                order_reference=request.form.get('order_reference'),
                supplier_order_reference=request.form.get('supplier_order_reference'),
                notes=request.form.get('notes'),
            )
        except ValidationError as e:
            flash(e.message, 'error')
            return render_template(
                'product/purchase_add.html',
                title='Record a Purchase',
                product=product,
                form_data=request.form,
            )

        flash('Purchase recorded.', 'success')
        return redirect(url_for('product.product_detail', product_id=product_id))

    return render_template(
        'product/purchase_add.html',
        title='Record a Purchase',
        product=product,
        form_data={},
    )


@bp.route('/products/capture', methods=['GET', 'POST'])
def product_capture():
    """Paste-a-URL capture -- the path that cannot break when a vendor changes.

    The browser extension is the fast path, but it has to be installed and
    pointed at this application. This form depends on nothing but the operator's
    clipboard.

    This is also where the write happens for both paths: the extension lands on
    this form pre-filled and the operator submits it from here. The route detects
    nothing of its own -- it forwards the form and renders whatever the service
    hands back, including the questions it declines to answer.

    It is also where the extracted listing stops being a string. ``listing`` is
    parsed here rather than at ``/api/capture`` because this is the first point
    at which anything is written, and a payload it cannot read is not an error:
    ``from_json`` returns None and every line below behaves exactly as it did
    before this feature existed (FR-007).
    """
    service = _get_catalog_service()

    if request.method == 'POST':
        url = request.form.get('url', '').strip()
        vendor = request.form.get('vendor', '') or _vendor_from_url(url)
        vendor_item_id = (
            request.form.get('vendor_item_id', '')
            or _asin_from_url(url)
            or _mcmaster_part_from_url(url)
        )
        listing = ListingCapture.from_json(request.form.get('listing'))

        # The listing fills the blanks and never overwrites: the operator was
        # looking at the thing, and a value they typed wins over one a selector
        # found (US1 scenario 3).
        #
        # **Absent, not merely empty.** The confirmation form always submits all
        # three of these -- pre-filled from the same payload -- so a field that
        # arrives empty is one the operator *cleared*, and clearing is a change
        # like any other. Falling back on empty would quietly put the extracted
        # value back and there would be no way to say "the listing is wrong about
        # this". Falling back on absent still covers a POST that carries the
        # payload and nothing else.
        #
        # The part number joined the pair in 019: unlike the brand and the price,
        # which the agent puts on the payload, it is derived here from the
        # listing's own product-information rows. Same rule either way.
        manufacturer = request.form.get('manufacturer')
        unit_price = request.form.get('unit_price')
        manufacturer_part_number = request.form.get('manufacturer_part_number')
        if listing is not None:
            if manufacturer is None:
                manufacturer = listing.brand
            if unit_price is None:
                unit_price = listing.price
            if manufacturer_part_number is None:
                manufacturer_part_number = listing.manufacturer_part_number()

        if request.form.get('intent') == 'details':
            # 044: the listing's details onto the product its item number
            # names, and no purchase. Nothing below applies -- no question is
            # asked and nothing is recorded -- so it is its own function. An
            # absent `intent` is today's request exactly (FR-008).
            return _capture_details_only(
                service, listing, vendor, vendor_item_id,
                manufacturer, manufacturer_part_number,
            )

        try:
            purchase = service.capture_order(
                vendor=vendor,
                vendor_item_id=vendor_item_id,
                listing_title=request.form.get('listing_title'),
                url=url,
                unit_price=unit_price,
                quantity=request.form.get('quantity'),
                order_date=request.form.get('order_date'),
                description=request.form.get('description'),
                manufacturer=manufacturer,
                manufacturer_part_number=manufacturer_part_number,
                acknowledged_duplicate_of=request.form.get('acknowledged_duplicate_of'),
                attach_to=request.form.get('attach_to'),
                listing=listing,
                # Straight from the form and from nowhere else. Unlike the two
                # fields above, these three have no listing fallback and must
                # not grow one (018 FR-013): no selector can read where a thing
                # goes in this shop, so a value that looked extracted would be a
                # guess wearing the clothes of a statement.
                category_path=request.form.get('category_path'),
                location=request.form.get('location'),
                sub_location=request.form.get('sub_location'),
                # 046. The pack the operator confirmed, which the form has
                # carried since feature 017 and this route dropped on the
                # floor until now. Straight from the form and never from the
                # listing: the confirmation page pre-fills them from it and
                # always submits all three, so a value that arrives empty is
                # one the operator cleared.
                packs=request.form.get('packs'),
                pack_size=request.form.get('pack_size'),
                pack_price=request.form.get('pack_price'),
            )
        except CaptureDecisionRequired as e:
            # Not an error page: a step in the flow. Nothing was written, and the
            # form comes back with the question attached.
            return _capture_page(request.form, listing, assessment=e.assessment)
        except ValidationError as e:
            flash(e.message, 'error')
            return _capture_page(request.form, listing)

        flash('Captured. Confirm the details when it arrives.', 'success')

        # Above the image tally, because what the product is called by matters
        # more than how many pictures of it landed. Read-only and derived from
        # the catalog's final state -- the write happened inside capture_order.
        if listing is not None:
            barcodes = service.describe_captured_barcodes(purchase.product_id, listing)
            if barcodes:
                flash(
                    _barcode_tally(barcodes),
                    'success' if all(n.outcome == 'recorded' for n in barcodes)
                    else 'warning',
                )

        # After capture_order returns, and before the redirect. The ordering is
        # the contract: the operator lands on a finished capture rather than on
        # one still filling in behind them. It is also what makes this POST take
        # eight to fifteen seconds for a full gallery, which is expected rather
        # than a defect -- see research.md, "Why image retrieval is synchronous".
        if listing is not None and listing.images:
            images = store_listing_images(
                purchase.product_id,
                listing.images,
                _get_storage_backend(),
                vendor_item_id=vendor_item_id,
            )
            flash(_image_tally(images), 'success' if images.stored else 'warning')

        return redirect(url_for('product.purchase_receive', purchase_id=purchase.id))

    return _capture_page(
        request.args, ListingCapture.from_json(request.args.get('listing'))
    )


def _capture_page(form_data, listing, **extra):
    """Render the confirmation form, knowing what the listing's item number names.

    Every render of ``capture.html`` goes through here -- the extension's
    landing, the paste form, and each re-render after a question or a refused
    value -- so the "what should this capture do?" choice (044 FR-001) is on
    every one of them or on none. ``find_listing_match`` writes nothing, and it
    is asked with the form's own date so it reaches the same answer about an
    order purchase that ``capture_order`` would.
    """
    url = (form_data.get('url') or '').strip()
    vendor = form_data.get('vendor') or _vendor_from_url(url)
    item_id = (
        form_data.get('vendor_item_id')
        or _asin_from_url(url)
        or _mcmaster_part_from_url(url)
    )
    match = _get_catalog_service().find_listing_match(
        vendor, item_id, url, form_data.get('order_date')
    )
    return render_template(
        'product/capture.html',
        title='Capture an Order',
        form_data=form_data,
        listing=listing,
        match=match,
        detail_fields=LISTING_DETAIL_FIELDS,
        **extra,
    )


def _capture_details_only(service, listing, vendor, vendor_item_id,
                          manufacturer, manufacturer_part_number):
    """Write the listing onto an existing product and record no purchase (044 US1).

    The form names the product (``details_product_id``, put there by the page
    from ``find_listing_match``), the values to propose -- the same fields the
    purchase path reads, with the same listing fallbacks -- and which held
    values the operator ticked to replace. ``apply_listing_details`` does the
    rest and refuses before writing anything if a value is refused.

    Pictures and barcodes are reported exactly as a purchase capture reports
    them, and the operator goes back to the order the page named if it named one
    (FR-020) -- which is where the order's checklist is -- or to the product.
    """
    try:
        product_id = int(request.form.get('details_product_id') or '')
    except ValueError:
        product_id = None

    try:
        if product_id is None:
            raise ValidationError(
                'Choose which product to update.', field='details_product_id'
            )
        result = service.apply_listing_details(
            product_id,
            listing,
            proposed={
                'description': request.form.get('description'),
                'manufacturer': manufacturer,
                'manufacturer_part_number': manufacturer_part_number,
                'category_path': request.form.get('category_path'),
                'location': request.form.get('location'),
                'sub_location': request.form.get('sub_location'),
            },
            replace=request.form.getlist('replace'),
        )
    except (ValidationError, ItemNotFoundError) as e:
        flash(e.message, 'error')
        return _capture_page(request.form, listing)

    flash(_details_summary(result), 'success' if result.changed_anything else 'info')

    if listing is not None:
        barcodes = service.describe_captured_barcodes(product_id, listing)
        if barcodes:
            flash(
                _barcode_tally(barcodes),
                'success' if all(n.outcome == 'recorded' for n in barcodes)
                else 'warning',
            )
        if listing.images:
            images = store_listing_images(
                product_id,
                listing.images,
                _get_storage_backend(),
                vendor_item_id=vendor_item_id,
            )
            flash(_image_tally(images), 'success' if images.stored else 'warning')

    return_order = (request.form.get('return_order') or '').strip()
    if return_order:
        return redirect(_order_url(vendor, return_order, highlight=vendor_item_id or ''))
    return redirect(url_for('product.product_detail', product_id=product_id))


def _details_summary(result) -> str:
    """What a details-only capture changed, in one sentence. No purchase, said so."""
    labels = dict(LISTING_DETAIL_FIELDS)
    parts = []
    if result.fields_filled:
        parts.append('filled in ' + ', '.join(labels[f] for f in result.fields_filled))
    if result.fields_replaced:
        parts.append('replaced ' + ', '.join(labels[f] for f in result.fields_replaced))
    if result.specifications_added:
        parts.append(f"{result.specifications_added} specification row(s) added")
    if result.specifications_replaced:
        parts.append(f"{result.specifications_replaced} replaced")
    if not parts:
        return ("Nothing new to add to this product: it already held everything "
                "the listing gave. No purchase was recorded.")
    return "Details updated: " + '; '.join(parts) + ". No purchase was recorded."


def _barcode_tally(barcodes: List[CapturedBarcode]) -> str:
    """Say what the listing's barcode rows came to (016 FR-009).

    Follows ``_image_tally``'s rule: everything that did not land is named, and
    named with the reason. A barcode that quietly failed its check digit is the
    failure the operator cannot see -- they find out months later when the box
    will not scan, by which time the listing is gone.

    The "kept as a specification" reassurance is conditional, because it is not
    always true: a row the merge dropped took its value with it. Telling the
    operator a value is on the product when it is not would be worse than saying
    nothing, which is the whole reason this tally exists.
    """
    sentences = []
    for note in barcodes:
        kept = " It is kept as a specification." if note.kept_as_specification else ""

        if note.outcome == 'recorded':
            sentences.append(f"Barcode {note.value} is recorded on this product.")
        elif note.outcome == 'unusable':
            sentences.append(
                f"The listing's {note.row_name} value \"{note.value}\" was not "
                f"recorded: it is not a valid barcode.{kept}"
            )
        elif note.outcome == 'taken':
            sentences.append(
                f"Barcode {note.value} was not recorded: product {note.holder_id} "
                f"({note.holder_description}) already holds it.{kept}"
            )
        elif note.outcome == 'not_examined':
            sentences.append(
                f"The listing's {note.row_name} row was not examined, because this "
                f"product already lists a {note.row_name} row."
            )
    return ' '.join(sentences)


def _image_tally(images) -> str:
    """Say what landed and what did not (FR-020, FR-021, FR-022).

    Everything that did not land is named. A capture that quietly stored nine of
    fourteen images is the failure the operator cannot see and cannot reproduce
    later, because by then the listing is gone.
    """
    pictures = images.stored - images.pdfs
    stored = f"Stored {pictures} image{'' if pictures == 1 else 's'}"
    if images.pdfs:
        # 051 FR-007. Said apart from the pictures, because a drawing or a manual
        # is the thing the operator will look for, and "Stored 5 images" does
        # not say whether it came.
        stored += f" and {images.pdfs} PDF{'' if images.pdfs == 1 else 's'}"
    parts = [stored]
    if images.failed:
        parts.append(f"{images.failed} could not be retrieved")
    if images.skipped:
        parts.append(f"{images.skipped} skipped as an unsupported type or too large")
    if images.duplicates:
        # "already stored" rather than "already on this product": a duplicate is
        # equally a second copy of something an earlier capture stored and a
        # second copy of something stored a moment ago in this one, and the
        # operator's next action is the same either way.
        parts.append(f"{images.duplicates} skipped as already stored")
    if images.cap_reached:
        parts.append(
            f"stopped at the limit of {PhotoService.MAX_ATTACHMENTS_PER_PRODUCT} "
            f"attachments"
        )
    return '; '.join(parts) + '.'


@bp.route('/api/capture', methods=['POST'])
@csrf.exempt
def api_capture():
    """Land a capture from a vendor's listing (FR-007, FR-008, FR-009).

    Two representations, and they no longer do the same thing.

    **A form body -- the browser extension -- writes nothing.** It renders the
    capture form, pre-filled with what the URL and the page title yielded, and
    the operator confirms it from this application's own origin. That is what
    makes the description authorable while the listing is still on screen, and
    it is why an abandoned capture leaves no trace: there was never a record to
    clean up, only a page that got closed.

    **A JSON body still writes**, honouring the same decision parameters
    ``product_capture`` forwards, and answering 409 with the assessment when the
    capture would otherwise have guessed.

    **CSRF-exempt.** It was the catalog's first exemption; since feature 072
    every JSON write route here is exempt too, so a script or an agent on the
    LAN can call the API without first scraping a token from a page. The HTML
    form routes keep CSRF protection.

    The extension composes its submission outside this application, so a CSRF
    token cannot travel with it. The exemption is proportionate under the
    constitution's stated threat model: the app is LAN-only, has one trusted
    user, and treats hostile input as out of scope -- and it is narrower than it
    reads, because the representation that arrives from a browser does not write
    at all. It is narrower still since feature 048: the submitting document is
    the extension's own page rather than a vendor's.

    Accepts a form POST as well as JSON, because the extension submits a form
    rather than issuing a fetch. A fetch would need CORS configuration this
    application does not have; a form submission is a navigation, and the page
    it lands on is the confirmation form the operator was going to need anyway.

    **This application must still be served over TLS for capture to work.** The
    mechanism that forced that -- a vendor sending
    ``Content-Security-Policy: upgrade-insecure-requests``, which rewrote the
    bookmarklet's insecure POST into a TLS handshake against a plain-HTTP port --
    no longer applies, because the vendor's document no longer initiates the
    submission. But an extension page is itself a secure context, so a
    submission from it to a plain-``http`` address is a downgrade the browser may
    refuse anyway. The requirement is retained rather than dropped on a theory,
    and the extension's options screen is where the operator is told
    (048 research.md §4). The paste-a-URL page works either way and is the one
    covered by tests.
    """
    service = _get_catalog_service()
    data = request.get_json(silent=True) or request.form or {}

    url = (data.get('url') or '').strip()
    vendor = data.get('vendor') or _vendor_from_url(url)
    vendor_item_id = (
        data.get('vendor_item_id')
        or _asin_from_url(url)
        or _mcmaster_part_from_url(url)
    )

    # An order read off a page rides the same endpoint as one extra form field,
    # rather than getting an endpoint of its own (028 FR-034, research.md §2).
    # **This still writes nothing** -- it is a read of
    # the payload plus a read of the catalog, and the operator can close the tab
    # with no trace left (FR-005).
    #
    # A request carrying no `order` field takes a path identical to today's,
    # which is what the existing capture tests assert and what makes SC-010
    # checkable by running them unchanged.
    if not request.is_json and data.get('order'):
        return _page_order_review(service, data.get('order'))

    if not request.is_json:
        # The extension's new tab lands here. Show the operator what the URL
        # yielded and let them finish it; the write happens when they submit to
        # product_capture, which is on this app's origin and carries a token.
        #
        # _capture_page also asks what the item number names, so a listing whose
        # product is already in the catalog is offered "details only" here,
        # before anything is submitted (044 FR-001).
        return _capture_page(
            {
                'url': url,
                'vendor': vendor,
                'vendor_item_id': vendor_item_id,
                'listing_title': data.get('listing_title') or '',
                # Forwarded verbatim, deliberately not parsed *into form_data*.
                # Nothing is written by this representation, so there is nothing
                # yet to validate; the string that goes back out on the hidden
                # field has to be byte-identical to the one that arrived.
                'listing': data.get('listing') or '',
            },
            # Parsed separately, and only for rendering: the form fields fall
            # back to it (US1 scenarios 1 and 2) and the "what will be written"
            # panel is built from it (FR-017). Reading it is not writing it.
            ListingCapture.from_json(data.get('listing')),
            from_extension=True,
        )

    try:
        purchase = service.capture_order(
            vendor=vendor,
            vendor_item_id=vendor_item_id,
            listing_title=data.get('listing_title'),
            url=url,
            unit_price=data.get('price') or data.get('unit_price'),
            quantity=data.get('quantity'),
            order_date=data.get('order_date'),
            description=data.get('description'),
            manufacturer=data.get('manufacturer'),
            manufacturer_part_number=data.get('manufacturer_part_number'),
            acknowledged_duplicate_of=data.get('acknowledged_duplicate_of'),
            attach_to=data.get('attach_to'),
        )
    except CaptureDecisionRequired as e:
        return jsonify({
            'success': False,
            'error': e.message,
            'assessment': e.assessment.to_dict() if e.assessment else None,
        }), 409
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400

    return jsonify({
        'success': True,
        'purchase': purchase.to_dict(),
        'url': url_for('product.purchase_receive', purchase_id=purchase.id),
    }), 201


def _vendor_from_url(url: str) -> str:
    """Derive a vendor name from a listing URL's host.

    The host is a far more stable thing to read than any page element.
    """
    if not url:
        return ''

    host = urlparse(url).hostname or ''
    host = host.lower().removeprefix('www.').removeprefix('smile.')
    if not host:
        return ''

    known = {
        'amazon.com': 'Amazon',
        'digikey.com': 'DigiKey',
        'mouser.com': 'Mouser',
        'ebay.com': 'eBay',
        'mcmaster.com': 'McMaster-Carr',
        'aliexpress.com': 'AliExpress',
    }
    for domain, name in known.items():
        if host == domain or host.endswith('.' + domain):
            return name

    return host


def _asin_from_url(url: str) -> str:
    """Pull an Amazon ASIN out of a URL path.

    Reads the URL, never DOM selectors: Amazon's markup is not a contract but
    ``/dp/<ASIN>/`` has been one for a very long time. Anything it cannot find is
    left blank for the operator to fill in.
    """
    if not url:
        return ''

    match = re.search(r'/(?:dp|gp/product|product)/([A-Z0-9]{10})(?:[/?]|$)', url)
    return match.group(1) if match else ''


def _mcmaster_part_from_url(url: str) -> str:
    """Pull a McMaster part number out of a URL path.

    The same shape ``capture-agent.js`` dispatches on, and **deliberately
    duplicated** rather than shared: the two live on opposite sides of a machine
    boundary, the agent's copy decides which reader runs, and this one is what
    the paste-a-URL form uses with no agent involved at all (FR-025). The Amazon
    pair carries the same note.

    ``/91290A115/`` -- digits, an upper-case letter, then alphanumerics.
    Anything it cannot find is blank for the operator to fill in, never an
    error.

    ``/3408A521-3408A523/`` is where McMaster moves once a variant is chosen on
    the page (issue #184). The first number is returned: it is the one the page
    displayed on the one live page observed, and with no page to read here there
    is nothing better to go on. The agent's copy prefers the page's own number.

    **Matched on the path, never the host**, exactly as ``_asin_from_url`` is
    and for the same two reasons: a path is a contract in a way a host lookup
    table is not, and the e2e harness serves vendor fixtures from this
    application's own origin, so a host gate would leave this with no end-to-end
    coverage at all (research.md §3). The cost is the one the Amazon reader
    already accepts -- some other vendor's ``/12345A1/`` would prefill a part
    number -- and it is a prefill on a form whose whole purpose is to be checked
    before it is submitted.

    Two other shapes reach a McMaster part and neither is a product page:
    ``/catalog/<part>`` redirects to ``/products/<part-lowercased>/``, which is
    a filterable family *table* naming many part numbers. Neither yields a part
    here, because neither names one thing (research.md §5).
    """
    if not url:
        return ''

    path = urlparse(url).path if '//' in url else url
    match = re.match(
        r'^/(\d{1,5}[A-Z][0-9A-Z]{0,6})(?:-\d{1,5}[A-Z][0-9A-Z]{0,6})?/?$', path
    )
    return match.group(1) if match else ''


@bp.route('/purchases/<int:purchase_id>/receive', methods=['GET', 'POST'])
def purchase_receive(purchase_id):
    """Confirm or amend a purchase on arrival (FR-005, FR-029).

    The captured details are already here; what arrived is allowed to differ from
    what was ordered, so quantity, price and the product's own description stay
    editable. The description is the reason this screen exists in the shape it
    does: correcting it against the thing in hand should not mean leaving here,
    opening the product, saving, and coming back.
    """
    service = _get_catalog_service()
    purchase = service.get_purchase(purchase_id)
    if purchase is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))

    product = _product_or_404(service, purchase.product_id)

    if request.method == 'POST':
        try:
            _receive_purchase_from_form(service, purchase_id, request.form)
        except ValidationError as e:
            flash(e.message, 'error')
            return render_template(
                'product/receive.html',
                title='Receive a Purchase',
                purchase=purchase,
                product=product,
                # What they submitted, not what is stored -- a refused
                # description they spent time on should still be on the page.
                # The quantity goes the same way: a scanned bag's count, or a
                # hand-typed correction, must survive a refusal about some other
                # field.
                scanned_quantity=request.form.get('quantity', ''),
                form_data=request.form,
            )

        flash('Received.', 'success')
        return redirect(url_for('product.product_detail', product_id=product.id))

    return render_template(
        'product/receive.html',
        # FR-020: a scanned bag's label says what is in *this* bag, which is not
        # always what was ordered. Editable, and absent it behaves as it always
        # has.
        scanned_quantity=request.args.get('quantity', ''),
        title='Receive a Purchase',
        purchase=purchase,
        product=product,
        form_data=None,
    )


def _receive_purchase_from_form(service: CatalogService, purchase_id: int, form) -> None:
    """Receive a purchase from a posted receipt form (068 D7).

    The field mapping both receive screens share: the desktop receipt page and
    the handheld receive screen post the same fields, so the service sees the
    same call from either. Raises the service's ``ValidationError`` unchanged.
    """
    service.receive_purchase(
        purchase_id,
        received_date=form.get('received_date'),
        quantity=form.get('quantity'),
        unit_price=form.get('unit_price'),
        notes=form.get('notes'),
        description=form.get('description'),
        # The operator saying they looked in the drawer, which is the
        # one thing that lets a receipt move the count's age (041
        # FR-003). Unchecked posts nothing, so absence is the default.
        counted=form.get('counted') == 'on',
    )


@bp.route('/purchases/<int:purchase_id>/delete', methods=['GET', 'POST'])
def purchase_delete(purchase_id):
    """Remove a purchase recorded in error (032 FR-001, issue #130).

    A duplicate, a mis-captured line, an order captured twice by different
    paths. GET confirms, POST deletes -- the same shape ``purchase_receive``
    has, and for the same reason: the details the operator needs to tell the
    right row from the wrong one are on the server, not in the row they clicked.

    **The attachment count is why this is a page rather than a dialog.** The
    order screen does not load attachments, so a confirmation built from the
    listing's own markup would need both listings to grow a count query. Here it
    is read once, for both entry points.
    """
    service = _get_catalog_service()
    purchase = service.get_purchase(purchase_id)
    if purchase is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))

    product = _product_or_404(service, purchase.product_id)
    return_to = _purchase_delete_return_to(request.values.get('return_to'))

    if request.method == 'POST':
        deletion = service.delete_purchase(purchase_id)
        if deletion is None:
            # Deleted between the load above and here -- the same product open
            # in two tabs. Report it rather than reporting a success that did
            # nothing (FR-011).
            raise ItemNotFoundError(
                f"Purchase {purchase_id} not found", item_id=str(purchase_id)
            )

        flash(_purchase_deleted_sentence(deletion), 'success')
        return redirect(_purchase_delete_destination(deletion, return_to))

    from app.photo_service import PhotoService

    with PhotoService(_get_storage_backend()) as photos:
        attachment_count = len(photos.get_purchase_attachments(purchase_id))

    return render_template(
        'product/purchase_delete.html',
        title='Delete a Purchase',
        purchase=purchase,
        product=product,
        attachment_count=attachment_count,
        return_to=return_to,
        cancel_url=_purchase_delete_cancel_url(purchase, return_to),
    )


def _purchase_delete_return_to(value) -> str:
    """Where to go afterwards, as a flag rather than as a URL.

    Two accepted values and nothing else. The order address is built from the
    purchase's own vendor and order number, so no caller-supplied address is
    ever followed and there is no open-redirect question to answer.
    """
    return 'order' if value == 'order' else 'product'


def _purchase_delete_destination(deletion, return_to: str) -> str:
    """Where a completed deletion lands.

    ``return_to='order'`` on a purchase carrying no supplier order reference
    falls back to the product: a hand-recorded or listing-captured purchase has
    no order to return to, which is a fallback rather than an error.
    """
    if return_to == 'order' and deletion.supplier_order_reference:
        return url_for(
            'product.order_detail',
            vendor=deletion.vendor,
            order_number=deletion.supplier_order_reference,
        )
    return url_for('product.product_detail', product_id=deletion.product_id)


def _purchase_delete_cancel_url(purchase, return_to: str) -> str:
    """Where Cancel goes -- back where they came from, changing nothing."""
    if return_to == 'order' and purchase.supplier_order_reference:
        return url_for(
            'product.order_detail',
            vendor=purchase.vendor,
            order_number=purchase.supplier_order_reference,
        )
    return url_for('product.product_detail', product_id=purchase.product_id)


def _purchase_deleted_sentence(deletion) -> str:
    """What was removed (FR-008).

    Names the purchase the same way the confirmation did, so the flash reads as
    a confirmation of the thing just seen rather than as a fresh claim.
    """
    parts = [f"Deleted the {deletion.vendor} purchase"]
    if deletion.order_date:
        parts.append(f"ordered {deletion.order_date.strftime('%Y-%m-%d')}")
    if deletion.quantity is not None:
        parts.append(f"of {deletion.quantity}")

    sentence = ' '.join(parts) + '.'
    if deletion.attachments_deleted:
        noun = 'file' if deletion.attachments_deleted == 1 else 'files'
        sentence += f" {deletion.attachments_deleted} attached {noun} went with it."
    return sentence


# The fields the purchase edit form posts, each straight through to
# CatalogService.update_purchase under the same name.
_PURCHASE_EDIT_FIELDS = (
    'vendor', 'vendor_item_id', 'listing_title', 'listing_url',
    'order_date', 'received_date', 'quantity', 'unit_price',
    'pack_size', 'pack_price', 'order_reference', 'supplier_order_reference',
    'order_line_number', 'notes',
)


@bp.route('/purchases/<int:purchase_id>/edit', methods=['GET', 'POST'])
def purchase_edit(purchase_id):
    """Correct a purchase in place (061, issue #192).

    The same shape as ``purchase_delete`` and the same ``return_to`` flag, from
    the same two places. Where a save lands is worked out from the purchase *as
    saved*: an edit that moved it onto another order lands on that order.
    """
    service = _get_catalog_service()
    purchase = service.get_purchase(purchase_id)
    if purchase is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))

    product = _product_or_404(service, purchase.product_id)
    return_to = _purchase_delete_return_to(request.values.get('return_to'))
    cancel_url = _purchase_delete_cancel_url(purchase, return_to)

    if request.method == 'POST':
        # request.form.get, so a field the form did not send -- the received
        # date of an outstanding purchase -- arrives as None and is left alone.
        fields = {name: request.form.get(name) for name in _PURCHASE_EDIT_FIELDS}
        try:
            updated = service.update_purchase(purchase_id, **fields)
        except ValidationError as e:
            flash(e.message, 'error')
            return render_template(
                'product/purchase_edit.html',
                title='Edit a Purchase',
                purchase=purchase,
                product=product,
                form_data=request.form,
                return_to=return_to,
                cancel_url=cancel_url,
            )
        if updated is None:
            # Deleted in another tab since the load above.
            raise ItemNotFoundError(
                f"Purchase {purchase_id} not found", item_id=str(purchase_id)
            )

        flash('Purchase updated.', 'success')
        # The cancel address of the purchase as it now is: its own order, or
        # its product.
        return redirect(_purchase_delete_cancel_url(updated, return_to))

    return render_template(
        'product/purchase_edit.html',
        title='Edit a Purchase',
        purchase=purchase,
        product=product,
        form_data=_purchase_form_values(purchase),
        return_to=return_to,
        cancel_url=cancel_url,
    )


def _purchase_form_values(purchase) -> dict:
    """The stored purchase as the edit form's fields, as strings."""
    def day(value):
        return value.strftime('%Y-%m-%d') if value else ''

    def text(value):
        return '' if value is None else str(value)

    return {
        'vendor': text(purchase.vendor),
        'vendor_item_id': text(purchase.vendor_item_id),
        'listing_title': text(purchase.listing_title),
        'listing_url': text(purchase.listing_url),
        'order_date': day(purchase.order_date),
        'received_date': day(purchase.received_date),
        'quantity': text(purchase.quantity),
        'unit_price': text(purchase.unit_price),
        'pack_size': text(purchase.pack_size),
        'pack_price': text(purchase.pack_price),
        'order_reference': text(purchase.order_reference),
        'supplier_order_reference': text(purchase.supplier_order_reference),
        'order_line_number': text(purchase.order_line_number),
        'notes': text(purchase.notes),
    }


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

@bp.app_template_filter('relative_age')
def relative_age(age, unknown: str = 'never counted') -> str:
    """Render a timedelta the way a person would say it (FR-024).

    "counted 8 months ago" is a judgement the operator can make. A bare number
    presents a count as currently authoritative when it may be a year stale, and
    a staleness *flag* would need a policy -- how old is stale? -- that nobody has
    measured and the spec does not state.

    A count's age and a manual flag's age are both rendered here, which is 008
    FR-012 satisfied by construction: two pieces of evidence on one screen
    cannot drift into different vocabularies if one function renders both. Only
    the no-date wording differs, hence ``unknown`` -- "never counted" is right
    for a count and wrong for a flag, which was certainly set; its date simply
    was not recorded. The flag templates pass 'at an unknown time'.

    Args:
        age: The timedelta to render, or None.
        unknown: What to say when there is no age to render.
    """
    if age is None:
        return unknown

    days = age.days
    if days < 0:
        return 'just now'
    if days == 0:
        hours = age.seconds // 3600
        if hours < 1:
            return 'just now'
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    if days == 1:
        return 'yesterday'
    if days < 31:
        return f"{days} days ago"
    if days < 365:
        months = days // 30
        return f"{months} month{'s' if months != 1 else ''} ago"

    years = days // 365
    return f"{years} year{'s' if years != 1 else ''} ago"


# ---------------------------------------------------------------------------
# DigiKey orders (feature 024)
#
# Every one of these renders a message on a working page rather than an error
# page when DigiKey cannot be reached: the operator's next action is to retype
# or retry, and an error page is a dead end (FR-036, FR-038).
# ---------------------------------------------------------------------------

# What each exception the DigiKey client raises means to the operator. The four
# states FR-038 requires be distinguishable, plus throttling. No new exception
# class was needed; every one of these already existed.
_DIGIKEY_MESSAGES = (
    (ConfigurationError, 'not_configured'),
    (AuthenticationError, 'unauthorized'),
    (ItemNotFoundError, 'not_found'),
    (RateLimitError, 'throttled'),
    (TemporaryError, 'unavailable'),
)


def _digikey_problem(error) -> str:
    """Which of the five failure states this is, for the template to render."""
    for exception_type, state in _DIGIKEY_MESSAGES:
        if isinstance(error, exception_type):
            return state
    return 'unavailable'


def _digikey_part_from_url(value: str) -> str:
    """Pull a part number out of a DigiKey product address, or return it as given.

    A DigiKey product page is
    ``digikey.com/en/products/detail/<manufacturer-slug>/<mpn-slug>/<product-id>``.
    **The trailing segment is DigiKey's internal product id, not a part number**
    -- which is why ``_asin_from_url`` correctly yields nothing for a DigiKey
    address, and why deriving a part number from it would be wrong. The
    second-to-last segment is the manufacturer part number, and ProductDetails
    resolves one of those as happily as a DigiKey part number.

    Anything that is not a DigiKey product address is returned untouched, so a
    typed part number passes straight through.
    """
    text = (value or '').strip()
    if 'digikey.' not in text.lower() or '/products/detail/' not in text.lower():
        return text

    path = urlparse(text).path.rstrip('/')
    segments = [segment for segment in path.split('/') if segment]
    try:
        marker = segments.index('detail')
    except ValueError:
        return text

    # detail / manufacturer / mpn / product-id
    if len(segments) < marker + 4:
        return text
    return unquote(segments[marker + 2])


def _digikey_entry(problem=None, message=None, sales_order_number='', status=200,
                   recent=None, listing_error=None):
    """The sales order number form, optionally carrying a problem to explain.

    ``recent`` is the account's own order listing (031 FR-018), shown above the
    form so a backfill does not mean copying sales order numbers off DigiKey's
    website. It is absent whenever it could not be read, and the form below it
    works either way -- **a failure to enumerate must never remove the ability
    to capture by number** (FR-022).
    """
    return render_template(
        'product/digikey_order_entry.html',
        title='Capture a DigiKey Order',
        sales_order_number=sales_order_number,
        problem=problem,
        message=message,
        configured=_get_digikey_client() is not None,
        recent=recent,
        listing_error=listing_error,
    ), status


def _review_context(vendor, order, review, form_data, payload=None,
                    start_over_url=None):
    """The context the one order-review template needs, for any vendor.

    ``item_id`` is handed over as a callable rather than pre-computed per line
    because the template needs it inside its loop, and which attribute holds it
    is exactly the sort of thing that should stay on the OrderVendor rather than
    become a chain of ``{% if %}`` in a template (029 FR-036).
    """
    return {
        'vendor': vendor,
        'review': review,
        'order': order,
        'payload': payload,
        'form_data': form_data or {},
        'item_id': vendor.item_id_of,
        'order_number': (
            vendor.order_fields(order)['supplier_order_reference']
            if order is not None else ''
        ),
        'start_over_url': start_over_url or url_for('product.product_search'),
    }


@bp.route('/products/digikey/orders', methods=['GET', 'POST'])
def digikey_order_capture():
    """Enter a sales order number; get a review of what capturing it would do.

    **Writes nothing** (FR-004). The review is a read of DigiKey plus a read of
    the catalog, and the operator can close the tab with no trace left.
    """
    client = _get_digikey_client()

    if request.method == 'GET':
        # FR-036: say it before they type an order number, not after.
        if client is None:
            return _digikey_entry(problem='not_configured')[0]

        # 031 FR-018. One call, and its failure is a message rather than an
        # error page: the operator's next action either way is to use the form
        # underneath it.
        recent, listing_error = None, None
        try:
            recent = client.list_orders()
        except WorkshopInventoryError as e:
            listing_error = e.message

        return _digikey_entry(recent=recent, listing_error=listing_error)[0]

    sales_order_number = (request.form.get('sales_order_number') or '').strip()
    if not sales_order_number:
        return _digikey_entry(
            problem='blank',
            message='Enter the sales order number from your DigiKey order '
                    'confirmation, or scan a bag label.',
        )[0]

    if client is None:
        return _digikey_entry(
            problem='not_configured', sales_order_number=sales_order_number
        )[0]

    try:
        order = client.get_order(sales_order_number)
    except WorkshopInventoryError as e:
        return _digikey_entry(
            problem=_digikey_problem(e),
            message=e.message,
            sales_order_number=sales_order_number,
        )[0]

    service = _get_catalog_service()
    review = service.review_digikey_order(order, client)

    return render_template(
        'product/order_review.html',
        title=f'DigiKey Order {order.sales_order_number}',
        **_review_context(
            DIGIKEY_ORDER_VENDOR, order, review, {},
            start_over_url=url_for('product.digikey_order_capture'),
        ),
    )


@bp.route('/products/digikey/orders/capture', methods=['POST'])
def digikey_order_confirm():
    """Confirm a reviewed order and write it.

    The order is **re-read from DigiKey** rather than rebuilt from the form: the
    fetched order is the authority on what was bought, and a form is a thing the
    operator was looking at some seconds ago.
    """
    client = _get_digikey_client()
    sales_order_number = (request.form.get('sales_order_number') or '').strip()

    if client is None:
        return _digikey_entry(
            problem='not_configured', sales_order_number=sales_order_number
        )[0]

    try:
        order = client.get_order(sales_order_number)
    except WorkshopInventoryError as e:
        return _digikey_entry(
            problem=_digikey_problem(e),
            message=e.message,
            sales_order_number=sales_order_number,
        )[0]

    decisions = _order_decisions(request.form, order)
    service = _get_catalog_service()

    try:
        result = service.capture_digikey_order(
            order, decisions, client,
            arrived_date=request.form.get('arrived_date'),
        )
    except ValidationError as e:
        # Re-render the review carrying what was submitted, so a description the
        # operator spent time on is not lost. The same thing purchase_receive
        # already does for a refused description.
        review = service.review_digikey_order(order, client)
        flash(e.message, 'error')
        return render_template(
            'product/order_review.html',
            title=f'DigiKey Order {order.sales_order_number}',
            **_review_context(
                DIGIKEY_ORDER_VENDOR, order, review, request.form,
                start_over_url=url_for('product.digikey_order_capture'),
            ),
        )

    flash(_digikey_capture_summary(result), 'success')
    return redirect(url_for(
        'product.digikey_order_detail',
        sales_order_number=order.sales_order_number,
    ))


def _order_decisions(form, order):
    """The per-line decisions the form carries, keyed by ``line.form_key``.

    Built by walking the **order**, not the form: a decision submitted for a
    line the order does not carry is ignored rather than acted on.

    ``form_key``, not the item id: an order can carry the same item on two
    lines, and keying by item id gave them one shared set of fields so neither
    could be steered on its own. PR #116 review.

    ``quantity`` and ``unit_price`` are read for every vendor, and ignored by the
    ones that do not offer the edit -- their ``line_fields`` never looks at the
    decision, so an absent field costs nothing and there is no branch here.

    One implementation since feature 029.
    """
    decisions = {}
    for line in order.lines:
        key = line.form_key
        decisions[key] = {
            'include': form.get(f'include[{key}]') is not None,
            'description': form.get(f'description[{key}]') or '',
            'quantity': form.get(f'quantity[{key}]') or '',
            'unit_price': form.get(f'unit_price[{key}]') or '',
            # How many items came in one of what the vendor sold (046). Read
            # for every vendor and ignored by the ones that do not offer it,
            # exactly as the two fields above are -- Amazon is the only vendor
            # whose page cannot state a pack.
            'pack_size': form.get(f'pack_size[{key}]') or '',
            'resolution': form.get(f'resolution[{key}]') or '',
            # Whether a purchase already recorded for this item is this line's
            # (033 FR-008). Its own field rather than sharing ``resolution``,
            # which answers the *contradicted item id* question with the same
            # word 'separate' -- a line can carry both questions, and one input
            # answering two of them applies the wrong answer to one.
            'same_purchase': form.get(f'same_purchase[{key}]') or '',
            'apply_change': form.get(f'apply_change[{key}]') is not None,
            # Per line rather than per order, so that an order which arrived
            # except for one back-ordered item can still say so (031 FR-029).
            # The order-level checkbox on the review is a convenience that ticks
            # these; it is never itself submitted, so what the operator can see
            # ticked is exactly what gets recorded.
            'arrived': form.get(f'arrived[{key}]') is not None,
        }
    return decisions


def _order_capture_summary(result, thin_sentence=None,
                           thin_products=False, still_missing=None,
                           images_note=None) -> str:
    """What just happened, in one sentence the operator can act on.

    **Every outcome that changed the database has to appear here.** A capture
    that only applies a quantity change writes no purchase, so leading on the
    purchase count alone would report "Nothing new to capture" over the top of
    an update that genuinely landed -- the same silent-write problem the
    apply_change fix exists to close, moved from the service to the flash.
    PR #116 review.

    **Every such outcome therefore goes in the block below, above the
    fallback.** Appending one after it produced exactly the contradiction the
    rule exists to prevent: a rename-only re-capture led with "Nothing new to
    capture" and then said it had refiled the order (PR #123 review). Keeping
    them together makes the fallback mean "none of the above happened" by
    construction rather than by a condition that has to be remembered.
    ``OrderCaptureResult.wrote_anything`` answers the same question, and
    ``test_the_fallback_agrees_with_wrote_anything`` holds the two in step.

    ``thin_sentence`` is the one part that is genuinely per-vendor: what "this
    line came back thin" *means* differs, so how it is worded does too. It is
    passed in by the route rather than carried on the OrderVendor, because it is
    presentation and the vendor is not the place for that.

    ``thin_products`` says the products this capture created carry only what an
    order page stated (029 FR-026). Said here as well as on the review because
    this is the message the operator leaves the page with, and a title-only
    product they do not know is title-only is one they will not think to fill in.

    ``still_missing`` replaces that sentence for Amazon since 044: the number of
    this order's products still without details, which the order page then lists
    with a link to each listing. ``images_note`` is the image tally from applying
    the lines' listings, in ``_image_tally``'s words.
    """
    parts = []
    if result.purchase_ids:
        parts.append(f"Captured {len(result.purchase_ids)} line(s)")
    if result.purchases_adopted:
        # A write, and in the block above the fallback because of it: a capture
        # whose every line was adopted creates no purchase, and leading with
        # "Nothing new to capture" over the top of rows that just joined this
        # order is the contradiction this block exists to prevent (033 FR-011).
        parts.append(
            f"{len(result.purchases_adopted)} purchase(s) you had already "
            f"recorded added to this order rather than duplicated"
        )
    if result.lines_updated:
        parts.append(f"{result.lines_updated} line(s) updated")
    if result.renamed_from:
        # A write, and one the operator did not ask for line by line -- so it is
        # named rather than left silent.
        parts.append(
            f"Refiled from {result.renamed_from!r}, which this order was "
            f"renamed from on McMaster"
        )
    if result.products_detailed:
        # A write, and above the fallback because of it: re-capturing an order
        # whose lines are all captured writes no purchase, and leading with
        # "Nothing new to capture" over products that just gained their details
        # is the contradiction this block exists to prevent (044 FR-030).
        parts.append(f"Details added to {result.products_detailed} product(s)")
    if not parts:
        # Nothing was written at all. Say so plainly rather than "Captured 0".
        parts.append("Nothing new to capture")

    if result.lines_arrived:
        # A write the operator did not make line by line: they ticked one box
        # and every line took a delivery date from it. Named for the same reason
        # the refile is (031 FR-024).
        parts.append(
            f"{result.lines_arrived} recorded as already arrived, so nothing "
            f"here is reported as on its way"
        )
    if result.products_created:
        parts.append(f"{result.products_created} new product(s)")
    if result.products_attached:
        parts.append(
            f"{result.products_attached} attached to products you already had"
        )
    if result.lines_already_captured:
        parts.append(f"{result.lines_already_captured} already captured")
    if result.lines_excluded:
        parts.append(f"{result.lines_excluded} skipped")
    if result.orphaned:
        # Reported, never deleted.
        parts.append(
            f"{len(result.orphaned)} recorded purchase(s) this order no longer "
            f"lists, left alone"
        )
    if result.lines_incomplete and thin_sentence is not None:
        parts.append(thin_sentence(result.lines_incomplete))
    if thin_products and result.products_created:
        parts.append(
            f"The {result.products_created} new product(s) carry only what the "
            f"order page stated — capture a listing page to fill one in"
        )
    if images_note:
        parts.append(images_note.rstrip('.'))
    if still_missing:
        parts.append(
            f"{still_missing} product(s) on this order still need details — the "
            f"list below links to each listing"
        )
    return ". ".join(parts) + "."


def _digikey_thin_sentence(labels) -> str:
    """Named rather than counted, and all of them: a handful is the usual case."""
    return "DigiKey had no detail for " + ", ".join(labels)


def _page_thin_sentence(labels) -> str:
    """Named, but not all of them.

    DigiKey names every unenriched part because a handful is the usual case.
    Where the lines were read off a page, a selector that stops matching costs
    the same field on *every* line, and listing fifteen descriptions produces a
    flash nobody reads -- which loses the warning as surely as not showing it.
    The first few plus a count says the same thing and stays legible.
    """
    named = list(labels[:3])
    rest = len(labels) - len(named)
    thin = ", ".join(named)
    if rest:
        thin += f" and {rest} more"
    return "The page did not give up every field for " + thin


def _digikey_capture_summary(result) -> str:
    """See :func:`_order_capture_summary`. Kept by name: the tests import it."""
    return _order_capture_summary(result, _digikey_thin_sentence)


def _mcmaster_capture_summary(result) -> str:
    """See :func:`_order_capture_summary`. Kept by name: the tests import it."""
    return _order_capture_summary(result, _page_thin_sentence)


@bp.route('/products/orders')
def orders_list():
    """Every captured order, across every vendor (029 FR-033, FR-034).

    The catalog had no answer to "what is still on its way?" before this: an
    order was reachable only by typing its number or by being redirected onto it
    by a scan.

    Derived from the purchases, like every other order view here.
    """
    service = _get_catalog_service()
    orders = service.find_captured_orders()

    return render_template(
        'product/orders.html',
        title='Captured Orders',
        orders=orders,
        open_orders=[order for order in orders if not order.is_complete],
    )


@bp.route('/products/orders/<path:vendor>/<order_number>')
def order_detail(vendor, order_number):
    """A captured order, for any vendor (029 FR-028 to FR-032).

    Derived, never stored: the order *is* the purchases carrying its number. An
    order number nothing was captured against renders "not captured" with a way
    forward -- not a 404. Nothing dead-ends.

    ``vendor`` is the vendor's own name as it is stored on the purchase, so this
    also renders an order from a vendor no capture flow knows about --
    ``for_vendor`` returns None there rather than raising, and the page simply
    offers no "capture another" link.
    """
    service = _get_catalog_service()
    lines = service.find_order_lines_for(vendor, order_number)
    order_vendor = order_vendors.for_vendor(vendor)

    capture_url = None
    if vendor == DIGIKEY_VENDOR:
        capture_url = url_for('product.digikey_order_capture')

    receive_hint = 'Scan a part number off a bag to receive its line.'
    if order_vendor is not None:
        if order_vendor.receive_landing == order_vendors.LANDING_ORDER_SCREEN:
            receive_hint = "Scan a bag's label to receive its line."
        elif not order_vendor.carries_payload:
            receive_hint = 'Receive each line as it arrives.'
    if vendor == AMAZON_VENDOR:
        # An Amazon package names neither the order nor the line, and a product
        # created from an order line carries no barcode -- so the screen is the
        # receiving path here rather than a progress display (029 US2).
        receive_hint = 'Receive each line as its box arrives.'

    # 044 US3: an order's page is also the checklist of its products' details,
    # for a vendor whose order capture creates products without them and whose
    # listing address can be built from a line's item id -- Amazon's ASIN,
    # McMaster's part number (issue #170). That is exactly the vendors that
    # register a listing_url; DigiKey's products arrive with their details.
    listing_url = order_vendor.listing_url if order_vendor is not None else None
    details_checklist = listing_url is not None and bool(lines)
    product_ids = {line.product_id for line in lines if line.product_id}
    details_missing = (
        service.products_missing_details(product_ids) if details_checklist else set()
    )

    return render_template(
        'product/order.html',
        title=f'{vendor} Order {order_number}',
        vendor_name=vendor,
        order_number=order_number,
        lines=lines,
        outstanding=[line for line in lines if line.is_outstanding],
        highlight=request.args.get('highlight', ''),
        capture_url=capture_url,
        renameable=bool(order_vendor and order_vendor.adopts_renames),
        receive_hint=receive_hint,
        details_checklist=details_checklist,
        details_missing=details_missing,
        products_total=len(product_ids),
        listing_url=listing_url,
        order_details=service.get_order_details(vendor, order_number) if lines else None,
        show_bundles=any(line.bundle_label for line in lines),
    )


@bp.route('/products/orders/<path:vendor>/<order_number>/receive', methods=['POST'])
def order_receive_lines(vendor, order_number):
    """Receive the ticked lines of an order, as ordered, on one date (060).

    Always lands back on the order page, which is where the operator was and
    which shows the result. The per-line receipt screen stays the way to receive
    a line that arrived differently from how it was ordered.
    """
    service = _get_catalog_service()
    _flash_bulk_receipt(lambda: service.receive_order_lines(
        vendor,
        order_number,
        request.form.getlist('purchase_id'),
        received_date=request.form.get('received_date'),
    ))
    return redirect(url_for('product.order_detail', vendor=vendor, order_number=order_number))


def _flash_bulk_receipt(receive) -> None:
    """Run a bulk receipt and say what it did (060, 062).

    One wording for the order page and Outstanding Products, which receive the
    same way and should report it the same way.
    """
    try:
        received, skipped = receive()
    except ValidationError as e:
        flash(f"Nothing was received: {e.message}", 'error')
        return

    if received:
        message = f"Received {received} line(s)."
        if skipped:
            message += f" {skipped} already received, skipped."
        flash(message, 'success')
    else:
        flash('Nothing to receive: the ticked line(s) were already received.', 'info')


@bp.route('/products/outstanding')
def outstanding_products():
    """Every purchase not yet received, across every order (062, issue #200).

    A delivery day's boxes come from several orders. This is the one page to
    receive them and print their labels from, instead of one order page each.
    Derived from the purchases, like every other order view here.
    """
    service = _get_catalog_service()
    lines = service.find_outstanding_purchases()
    orders = {
        (line.vendor, line.supplier_order_reference)
        for line in lines if (line.supplier_order_reference or '').strip()
    }

    return render_template(
        'product/outstanding.html',
        title='Outstanding Products',
        lines=lines,
        order_count=len(orders),
    )


@bp.route('/products/outstanding/receive', methods=['POST'])
def outstanding_receive():
    """Receive the ticked outstanding lines, from any orders, on one date (062)."""
    service = _get_catalog_service()
    _flash_bulk_receipt(lambda: service.receive_purchases(
        request.form.getlist('purchase_id'),
        received_date=request.form.get('received_date'),
    ))
    return redirect(url_for('product.outstanding_products'))


@bp.route('/products/orders/<path:vendor>/<order_number>/edit', methods=['GET', 'POST'])
def order_edit(vendor, order_number):
    """Correct an order's number, date and customer reference (061 US3).

    Written onto every line at once. An order with no lines has nothing to
    edit, so it is reported not found here -- unlike the order page, which
    renders "not captured" because it has somewhere to send the operator.
    """
    service = _get_catalog_service()
    lines = service.find_order_lines_for(vendor, order_number)
    if not lines:
        raise ItemNotFoundError(
            f"No {vendor} order {order_number}", item_id=order_number
        )

    order_dates = {line.order_date.date() if line.order_date else None for line in lines}
    references = {line.order_reference for line in lines}

    if request.method == 'POST':
        new_number = request.form.get('order_number')
        try:
            updated = service.update_order(
                vendor,
                order_number,
                new_number,
                order_date=request.form.get('order_date'),
                order_reference=request.form.get('order_reference'),
            )
        except ValidationError as e:
            flash(e.message, 'error')
            form_data = request.form
        else:
            if not updated:
                # Every line deleted in another tab since the load above.
                raise ItemNotFoundError(
                    f"No {vendor} order {order_number}", item_id=order_number
                )
            flash(f"Updated {updated} line(s) of the order.", 'success')
            return redirect(url_for(
                'product.order_detail', vendor=vendor, order_number=new_number.strip()
            ))
    else:
        # Where lines disagree there is no one value to show: the first line's
        # is offered, and the page says the save will set them all to it.
        first = lines[0]
        form_data = {
            'order_number': order_number,
            'order_date': first.order_date.strftime('%Y-%m-%d') if first.order_date else '',
            'order_reference': first.order_reference or '',
        }

    return render_template(
        'product/order_edit.html',
        title=f'Edit {vendor} Order {order_number}',
        vendor_name=vendor,
        order_number=order_number,
        order_url=url_for('product.order_detail', vendor=vendor, order_number=order_number),
        line_count=len(lines),
        dates_differ=len(order_dates) > 1,
        references_differ=len(references) > 1,
        form_data=form_data,
    )


@bp.route('/products/digikey/orders/<sales_order_number>')
def digikey_order_detail(sales_order_number):
    """The address a DigiKey order lives at.

    Kept rather than removed: it is in the operator's history, and it is what
    ``_receive_url`` has been sending scans to since feature 024. 029 FR-044 --
    every order captured before this feature stays openable.

    It **renders** rather than redirecting. A redirect would be fine in a
    browser, but it would turn every existing assertion about this page into an
    assertion about a 302 -- and those suites are this feature's regression gate,
    so they are not edited to accommodate the refactor. Delegating keeps one
    implementation either way.
    """
    return order_detail(DIGIKEY_VENDOR, sales_order_number)


# -- McMaster-Carr orders ---------------------------------------------------


# The vendors whose orders are read off a page and ride /api/capture as one
# hidden JSON field. DigiKey is absent deliberately: its order is fetched by
# number and re-read at confirmation, so it has no payload and no ambiguity
# about which vendor a submission belongs to.
def _payload_vendors():
    """(OrderVendor, order type, page title) for each page-read vendor."""
    return (
        (MCMASTER_ORDER_VENDOR, McMasterOrder, 'Capture a McMaster-Carr Order'),
        (AMAZON_ORDER_VENDOR, AmazonOrder, 'Capture an Amazon Order'),
    )


def _page_order(raw):
    """Which page-read vendor's order a payload is, and the parsed order.

    Returns ``(vendor, order, title)``. ``order`` is None for a payload this
    server cannot read -- an unknown version, no order number, unparseable JSON
    -- and that is the ordinary answer rather than an error. It is what makes a
    stale cached agent harmless.

    The payload's own ``vendor`` field picks the reader, so an Amazon payload
    that is otherwise unreadable still renders Amazon's wording. When it names
    no vendor this tries each reader in turn, and when nothing matches it falls
    back to McMaster -- which is the vendor this endpoint had before Amazon
    existed, so a payload that was rendered a certain way yesterday still is.
    """
    candidates = _payload_vendors()

    if not raw:
        return candidates[0][0], None, candidates[0][2]

    try:
        body = json.loads(raw, parse_float=Decimal)
    except (TypeError, ValueError):
        logger.info('A capture payload carried an unreadable order field')
        return candidates[0][0], None, candidates[0][2]

    declared = body.get('vendor') if isinstance(body, dict) else None
    for vendor, order_type, title in candidates:
        if declared == vendor.name:
            return vendor, order_type.from_payload(body), title

    for vendor, order_type, title in candidates:
        order = order_type.from_payload(body)
        if order is not None:
            return vendor, order, title

    return candidates[0][0], None, candidates[0][2]


def _page_order_review(service, raw, form_data=None):
    """Render the review for a payload the agent just read. Writes nothing.

    A payload naming no order -- unreadable, or naming no order number --
    renders the "this page yielded no order" statement with the hand-entry way
    forward, rather than an error page.

    One implementation for every page-read vendor since feature 029.
    """
    vendor, order, title = _page_order(raw)

    if order is None:
        return render_template(
            'product/order_review.html',
            title=title,
            **_review_context(vendor, None, None, form_data, payload=raw or ''),
        )

    review = service.review_order(order, vendor)
    order_number = vendor.order_fields(order)['supplier_order_reference']
    return render_template(
        'product/order_review.html',
        title=f'{vendor.name} Order {order_number}',
        # `payload` is carried through verbatim. This is the FR-006 mechanism:
        # there is nothing to re-read at confirmation, so the payload the review
        # was built from has to survive the round trip or the capture is lost.
        **_review_context(vendor, order, review, form_data, payload=raw),
    )


def _confirm_page_order(expected_vendor, thin_sentence):
    """Confirm a reviewed order that was read off a page, and write it.

    **The payload is the authority**, and it is re-parsed here rather than
    trusted from the review's rendering. DigiKey's equivalent re-reads the order
    from DigiKey; there is nothing to re-read from a page the operator has since
    navigated away from, so what the review displayed is what this writes.

    One implementation for every page-read vendor since feature 029.
    """
    service = _get_catalog_service()
    raw = request.form.get('order') or ''
    vendor, order, _ = _page_order(raw)

    if order is None or vendor.name != expected_vendor.name:
        # Either unreadable, or posted to the wrong vendor's confirm route --
        # which a stale cached agent can do. Neither writes anything.
        return _page_order_review(service, raw, form_data=request.form)

    decisions = _order_decisions(request.form, order)

    try:
        result = service.capture_order_lines(
            order, vendor, decisions,
            arrived_date=request.form.get('arrived_date'),
        )
    except ValidationError as e:
        # Re-render the review carrying what was submitted, so a description the
        # operator spent time on is not lost.
        flash(e.message, 'error')
        return _page_order_review(service, raw, form_data=request.form)

    images_note = None
    still_missing = None
    if vendor.name == AMAZON_VENDOR:
        # 044 US4: the listings the agent read ride the payload, and are applied
        # now that the order's own transaction has committed (research.md §6).
        # What falls short leaves its product reading "missing" on the order
        # page this redirects to, which is the fallback the spec asks for.
        detailed, images_note = _apply_order_listings(service, order, result)
        result = dataclasses.replace(result, products_detailed=detailed)
        still_missing = len(service.products_missing_details(
            {product_id for _, product_id in result.line_products}
        ))

    flash(
        _order_capture_summary(
            result, thin_sentence,
            # Amazon says how many products still need details instead, which
            # is the sentence the order page then shows the list for.
            thin_products=vendor.enrich is None and still_missing is None,
            still_missing=still_missing,
            images_note=images_note,
        ),
        'success',
    )
    return redirect(_order_url(
        vendor.name, vendor.order_fields(order)['supplier_order_reference']
    ))


def _apply_order_listings(service, order, result):
    """Fill in each product an order's lines landed on from that line's listing.

    Returns ``(products_detailed, images_note)``. Fill-blanks only: nothing a
    product already holds is replaced (044 FR-027) -- the review has no place to
    ask, and a details-only capture of that listing is where differences are
    shown. The brand and the listing's own part number are proposed as a
    single-listing capture proposes them.

    **One product, once.** Two lines naming one ASIN land on one product, and
    applying its listing twice would store its gallery twice over.

    **Never un-writes the order.** A refused value or a product that has gone is
    logged and skipped, and that product reads as missing details on the page
    the operator lands on (FR-031).
    """
    listed = {line.form_key: line for line in order.lines if line.listing is not None}
    done = set()
    detailed = 0
    images = ImageCaptureResult()
    attempted = False

    for form_key, product_id in result.line_products:
        line = listed.get(form_key)
        if line is None or product_id in done:
            continue
        done.add(product_id)
        listing = line.listing

        proposed = {'manufacturer_part_number': listing.manufacturer_part_number()}
        if listing.brand and len(listing.brand) <= DETAIL_FIELD_MAX_LENGTHS['manufacturer']:
            proposed['manufacturer'] = listing.brand
        try:
            outcome = service.apply_listing_details(product_id, listing, proposed=proposed)
        except (ValidationError, ItemNotFoundError) as e:
            logger.warning(
                f"Listing for order line {form_key} not applied to product "
                f"{product_id}: {e.message}"
            )
            continue
        if outcome.changed_anything:
            detailed += 1

        if listing.images:
            attempted = True
            stored = store_listing_images(
                product_id, listing.images, _get_storage_backend(),
                vendor_item_id=line.asin or None,
            )
            images.stored += stored.stored
            images.pdfs += stored.pdfs
            images.failed += stored.failed
            images.skipped += stored.skipped
            images.duplicates += stored.duplicates
            images.cap_reached = images.cap_reached or stored.cap_reached

    return detailed, (_image_tally(images) if attempted else None)


@bp.route('/products/mcmaster/orders/capture', methods=['POST'])
def mcmaster_order_confirm():
    """Confirm a reviewed McMaster order. See :func:`_confirm_page_order`.

    Same-origin, so CSRF-protected like every other form in the application --
    unlike ``/api/capture``, which posts from the vendor's origin and cannot be.
    """
    return _confirm_page_order(MCMASTER_ORDER_VENDOR, _page_thin_sentence)


@bp.route('/products/amazon/orders/capture', methods=['POST'])
def amazon_order_confirm():
    """Confirm a reviewed Amazon order (029 FR-035). See :func:`_confirm_page_order`.

    Same-origin, so CSRF-protected, for the same reason McMaster's is.
    """
    return _confirm_page_order(AMAZON_ORDER_VENDOR, _page_thin_sentence)


@bp.route('/products/purchases/receive-choice')
def purchase_receive_choice():
    """Which outstanding line did this bag come from? (FR-032a)

    Reached when a scanned McMaster part number names more than one outstanding
    line. **The catalog does not pick one**, and it cannot: the same part can be
    outstanding on two orders placed weeks apart, and nothing about the bag says
    which.

    Its own page rather than DigiKey's answer, because DigiKey's candidates are
    two lines of *one* order and the order screen shows them both. McMaster's
    are not, and no single order screen shows them (research.md §11). DigiKey's
    path is left exactly as it was -- this is an additional landing, not a
    replacement.

    Zero candidates by the time it loads -- received in another tab -- renders
    "nothing outstanding for this part" and offers the product. Never an empty
    list, and never a 404.
    """
    scan = (request.args.get('scan') or '').strip()
    candidates, product = _receive_choice(scan)

    return render_template(
        'product/receive_choice.html',
        title='Which Line Did This Come From?',
        scan=scan,
        candidates=candidates,
        product=product,
    )


def _receive_choice(scan: str) -> tuple[list, Optional[Product]]:
    """The candidates for a receive-choice page, and the fallback product (068 D7).

    The outstanding McMaster lines the scan names; with none, the McMaster
    product carrying it, so the page can offer it. Shared by the desktop
    receive-choice page and the handheld one.
    """
    service = _get_catalog_service()
    candidates = service.find_mcmaster_receivable(scan)

    product = None
    if not candidates and scan:
        for id_type in VENDOR_SCOPED_TYPES:
            product = service.find_product_by_identifier(
                scan, id_type=id_type.value, vendor=MCMASTER_VENDOR
            )
            if product is not None:
                break
    return candidates, product


@bp.route('/products/mcmaster/orders/<order_number>')
def mcmaster_order_detail(order_number):
    """The address a McMaster order lives at. See :func:`digikey_order_detail`."""
    return order_detail(MCMASTER_VENDOR, order_number)


@bp.route('/products/digikey/part', methods=['GET', 'POST'])
def digikey_part_capture():
    """Catalog one DigiKey part on its own (FR-027).

    Accepts a DigiKey part number, a manufacturer part number, or a DigiKey
    product-page address. **Writes nothing**: it renders a review whose form
    posts to the ordinary product-create route, so there is one place products
    are created rather than two.
    """
    client = _get_digikey_client()

    if request.method == 'GET':
        return render_template(
            'product/digikey_part_review.html',
            title='Capture a DigiKey Part',
            part=None,
            existing=None,
            part_number=request.args.get('part_number', ''),
            problem=None if client is not None else 'not_configured',
            message=None,
        )

    entered = (request.form.get('part_number') or '').strip()
    part_number = _digikey_part_from_url(entered)

    def _refuse(problem, message=None):
        return render_template(
            'product/digikey_part_review.html',
            title='Capture a DigiKey Part',
            part=None,
            existing=None,
            part_number=entered,
            problem=problem,
            message=message,
        )

    if not part_number:
        return _refuse('blank', 'Enter a DigiKey part number, a manufacturer '
                                'part number, or a DigiKey product page address.')
    if client is None:
        return _refuse('not_configured')

    try:
        part = client.get_part(part_number)
    except WorkshopInventoryError as e:
        # FR-032: say so plainly and offer the ordinary form carrying what they
        # typed. Never an error page, never a silent empty draft.
        return _refuse(_digikey_problem(e), e.message)

    # FR-031: if the catalog already holds it, name that product rather than
    # inviting a second one.
    service = _get_catalog_service()
    existing = service.find_product_by_identifier(
        part.manufacturer_part_number, id_type=IdentifierType.MPN.value
    ) or service.find_product_by_identifier(
        part.digikey_part_number or part_number,
        id_type=IdentifierType.DISTRIBUTOR.value,
        vendor=DIGIKEY_VENDOR,
    )

    return render_template(
        'product/digikey_part_review.html',
        title=f'Capture {part.manufacturer_part_number or part_number}',
        part=part,
        existing=existing,
        part_number=part_number,
        problem=None,
        message=None,
    )


@bp.route('/products/reorder')
def product_reorder():
    """One view of everything low, with what is already coming marked.

    Both halves are derived at query time (FR-027, FR-028): a manually flagged
    product and one at or below its threshold appear side by side, and the
    on-order marker comes from purchase data rather than from anything the
    operator recorded separately.
    """
    service = _get_catalog_service()
    return render_template(
        'product/reorder.html',
        title='Reorder List',
        entries=service.get_reorder_products(),
    )


@bp.route('/products/categories')
def product_categories():
    """Browse the category tree.

    A hierarchy is worth browsing, and a rename has to be aimed at a row you can
    see -- which is the same reason the tags page exists now that near-duplicate
    tags need spotting before they can be merged.
    """
    service = _get_catalog_service()
    return render_template(
        'product/categories.html',
        title='Categories',
        categories=service.category_tree(),
    )


@bp.route('/products/categories/rename', methods=['POST'])
def category_rename():
    """Rename a category, carrying its subtree (FR-001..FR-007)."""
    service = _get_catalog_service()

    try:
        report = service.rename_category(
            request.form.get('old_path', ''),
            request.form.get('new_path', ''),
        )
    except ValidationError as e:
        # Nothing was written -- the service validates inside the transaction and
        # a raise rolls it back, so the operator sees the tree exactly as it was.
        flash(str(e.message), 'error')
        return redirect(url_for('product.product_categories'))

    flash(
        f'Renamed "{report["from"]}" to "{report["to"]}" -- '
        f'{report["products"]} product{"" if report["products"] == 1 else "s"} '
        f'moved.',
        'success'
    )
    return redirect(url_for('product.product_categories'))


@bp.route('/products/tags')
def product_tags():
    """Every tag with its product count (FR-013).

    Near-duplicate spellings cannot be corrected until they can be seen next to
    each other, which is what this page is for.
    """
    service = _get_catalog_service()
    return render_template(
        'product/tags.html',
        title='Tags',
        tags=service.tag_list_with_counts(),
    )


@bp.route('/products/tags/rename', methods=['POST'])
def tag_rename():
    """Rename a tag, merging into the target when it already exists (FR-008..FR-013)."""
    service = _get_catalog_service()

    try:
        report = service.rename_tag(
            request.form.get('old_name', ''),
            request.form.get('new_name', ''),
        )
    except ValidationError as e:
        flash(str(e.message), 'error')
        return redirect(url_for('product.product_tags'))

    count = report['products']
    plural = '' if count == 1 else 's'
    if report['merged']:
        message = (
            f'Merged "{report["from"]}" into "{report["to"]}" -- '
            f'{count} product{plural} gained it.'
        )
    else:
        message = (
            f'Renamed "{report["from"]}" to "{report["to"]}" -- '
            f'{count} product{plural} carry it.'
        )
    flash(message, 'success')
    return redirect(url_for('product.product_tags'))


@bp.route('/api/categories')
def api_categories():
    """Distinct category paths, for the filter and the inline-create datalist."""
    service = _get_catalog_service()
    return jsonify({
        'success': True,
        'categories': service.list_categories(request.args.get('prefix')),
    })


@bp.route('/api/tags')
def api_tags():
    """Tag names in use (FR-031)."""
    service = _get_catalog_service()
    return jsonify({
        'success': True,
        'tags': service.list_tags(request.args.get('prefix')),
    })


@bp.route('/api/specification-names')
def api_specification_names():
    """Specification names in use, for the name datalists (FR-019)."""
    service = _get_catalog_service()
    return jsonify({
        'success': True,
        'specification_names': service.list_specification_names(
            request.args.get('prefix')
        ),
    })


@bp.route('/api/specification-values')
def api_specification_values():
    """Values recorded under one specification name (FR-020).

    A missing, blank or unrecorded ``name`` is 200 with an empty list rather than
    400: the operator is mid-word, and a suggestion endpoint that errors while
    someone types is worse than one that offers nothing.
    """
    service = _get_catalog_service()
    return jsonify({
        'success': True,
        'specification_values': service.list_specification_values(
            request.args.get('name', ''), request.args.get('prefix')
        ),
    })


@bp.route('/api/products/by-code/<code>')
def api_product_by_code(code):
    """Fetch one product by the internal code on its label (057).

    The product Move page's lookup, used both when a move is queued (to show
    where the product is now) and when the queue is validated. Upper-cased for
    the same reason as ``product_by_code``.
    """
    normalized = code.strip().upper()
    product = None
    if internal_id.is_internal_id(normalized):
        product = _get_catalog_service().find_product_by_identifier(
            normalized, id_type=IdentifierType.INTERNAL.value
        )
    if product is None:
        return jsonify({'success': False, 'error': f'No product carries the code {code}'}), 404
    return jsonify({'success': True, 'product': product.to_dict()})


def _move_products(moves: list) -> dict:
    """Move each product in ``moves``, keyed by ``code``.

    The body of ``POST /api/products/batch-move`` after its request is parsed,
    shared with the MCP ``move_products`` tool. One failed move never stops the
    rest.

    Returns:
        The ``batch_result`` response body.
    """
    service = _get_catalog_service()
    moved_count = 0
    failed = []
    for move in moves:
        code = move.get('code') if isinstance(move, dict) else None
        new_location = move.get('new_location') if isinstance(move, dict) else None
        if (not isinstance(code, str) or not code.strip()
                or not isinstance(new_location, str) or not new_location.strip()):
            failed.append({'code': code, 'error': 'Missing product code or location'})
            continue
        try:
            service.move_product(code, new_location, move.get('new_sub_location'))
            moved_count += 1
        except ItemNotFoundError:
            failed.append({'code': code, 'error': 'Product not found'})
        except ValidationError as e:
            failed.append({'code': code, 'error': e.message})

    return batch_result(moved_count, len(moves), failed)


@bp.route('/api/products/batch-move', methods=['POST'])
def api_batch_move_products():
    """Execute the product Move page's queue (057).

    Same request and response as ``/api/inventory/batch-move``, with each move
    keyed by ``code``. One failed move never stops the rest.
    """
    try:
        moves = parse_moves(request.get_json(silent=True))
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400

    return jsonify(_move_products(moves))


@bp.route('/api/products/category', methods=['POST'])
def api_set_product_category():
    """Give the selected products one category (063).

    All or nothing. The success message is flashed rather than rendered by the
    caller: the page reloads after a success, and that reload is what shows it.
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({'success': False, 'error': 'Expected a JSON object'}), 400

    product_ids = payload.get('product_ids')
    category_path = payload.get('category_path')
    # bool is an int subclass; True is not a product id.
    if (not isinstance(product_ids, list) or not product_ids
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in product_ids)):
        return jsonify({'success': False, 'error': 'No products were selected'}), 400
    if not isinstance(category_path, str):
        return jsonify({'success': False, 'error': 'A category is required'}), 400

    try:
        report = _get_catalog_service().set_category(product_ids, category_path)
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400
    except ItemNotFoundError as e:
        return jsonify({'success': False, 'error': e.message}), 404

    count = report['products']
    flash(
        f'Set category "{report["category_path"]}" on {count} '
        f'product{"" if count == 1 else "s"}.',
        'success'
    )
    return jsonify({
        'success': True,
        'updated': count,
        'category_path': report['category_path'],
    })


@bp.route('/api/products/search')
def api_search_products():
    """Search and filter the catalog (FR-032)."""
    service = _get_catalog_service()

    try:
        products = service.search_products(
            query=request.args.get('q'),
            category=request.args.get('category'),
            tag=request.args.get('tag'),
            stock=request.args.get('stock'),
            spec_name=request.args.get('spec_name'),
            spec_value=request.args.get('spec_value'),
            missing=request.args.get('missing'),
        )
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400

    return jsonify({
        'success': True,
        'count': len(products),
        'products': [p.to_dict() for p in products],
    })


@bp.route('/api/scan', methods=['POST'])
@csrf.exempt
def api_scan():
    """Resolve a scan to a product, an offer to create one, a search, or an
    inventory item when the scan is a JA ID.

    Returns 200 for every well-formed request. An unrecognized scan is not an
    error -- it is ``outcome='search'``, which is a successful answer (SC-008).
    4xx is reserved for a malformed *request*.
    """
    data = request.get_json(silent=True) or {}
    scan = data.get('scan')
    # Sent by a handheld screen's scan box (068): only the URL chosen below
    # differs. Resolution is the same either way.
    handheld = bool(data.get('handheld'))

    if not isinstance(scan, str):
        return jsonify({
            'success': False,
            'error': 'Request body must be {"scan": "<text>"} with scan as a string'
        }), 400

    service = _get_catalog_service()
    resolution = service.scan(scan)

    payload = resolution.to_dict()
    payload['success'] = True
    if resolution.outcome == 'item' and handheld:
        payload['url'] = url_for('handheld.item', ja_id=resolution.classification.value)
    elif resolution.outcome == 'item':
        # No existence check: the edit page answers a missing JA ID with "not
        # found" and opens an inactive-only one, as the old lookup box relied on.
        payload['url'] = url_for(
            'main.inventory_edit', ja_id=resolution.classification.value
        )
    elif resolution.outcome == 'receive':
        payload['url'] = _receive_url(resolution, handheld=handheld)
    elif resolution.outcome == 'product' and handheld:
        payload['url'] = url_for('handheld.product', product_id=resolution.product.id)
    elif resolution.outcome == 'product':
        # from_scan is what makes FR-019 work: arriving at a known product from a
        # scan offers "add a purchase to this one", because during receiving that
        # is what the operator is holding the thing to do.
        payload['url'] = url_for(
            'product.product_detail', product_id=resolution.product.id, from_scan=1
        )
    elif resolution.outcome == 'create':
        payload['url'] = _create_url(resolution)
    else:
        payload['url'] = url_for('product.product_search', q=resolution.classification.raw)

    return jsonify(payload)


def _order_url(vendor, order_number, highlight=''):
    """The address a captured order lives at.

    DigiKey keeps its original address. Scans have landed there since feature
    024, it is in the operator's history, and 029 FR-041 says every existing
    path behaves exactly as it did. Everything else uses the converged one.

    **Both render the same view**, so this is about which address is shown and
    nothing else -- it is deliberately not a branch in the capture flow, which
    FR-036 keeps vendor-neutral.
    """
    if vendor == DIGIKEY_VENDOR:
        return url_for(
            'product.digikey_order_detail',
            sales_order_number=order_number,
            highlight=highlight,
        )
    return url_for(
        'product.order_detail',
        vendor=vendor,
        order_number=order_number,
        highlight=highlight,
    )


def _receive_url(resolution, handheld: bool = False) -> str:
    """Where a scanned package should land.

    **One rule, every vendor** (029 FR-038 to FR-040). Three cases, and the
    difference between them is what the operator needs to be told:

    * **one outstanding line** -- straight to its receipt, with the label's own
      quantity pre-filled where the label carried one, because the label
      describes what is in the package rather than what was ordered;
    * **several** -- the operator chooses. The catalog does not pick one;
    * **none outstanding but some received** -- said plainly. Nothing is
      received twice.

    Which screen "the operator chooses" means is the vendor's one contribution,
    and it follows from what the package names. A DigiKey bag label names its
    sales order *and* its part, so every candidate is a line of one order and
    that order's screen shows them all -- ``LANDING_ORDER_SCREEN``. A McMaster
    bag names only the part, and the same part can be outstanding on two orders
    placed weeks apart, so no single order screen shows the candidates and the
    choice page does -- ``LANDING_CHOICE_PAGE``. Amazon is the choice page too,
    for a different reason: a package names neither, so a scan only ever reaches
    a line by the product's own barcode.

    **The vendor and the order number come off the matched purchases, not off
    the scan.** They used to be read from ``classification.ecia_fields``, which a
    distributor label populates and a **free-text scan leaves empty** -- so a
    McMaster match would have built an order URL with a blank order number. The
    purchases carry both either way, and they are the record rather than the
    scan.

    ``app/static/js/scan-capture.js`` navigates to whatever this returns without
    inspecting the outcome, so it needs no change.

    ``handheld`` (068, scan-api.md) swaps each target for its handheld screen
    and changes nothing else: the branching, and the "already received" flash,
    are the same for both.
    """
    purchases = resolution.purchases
    outstanding = [purchase for purchase in purchases if purchase.is_outstanding]
    fields = resolution.classification.ecia_fields

    # Off the purchases. A free-text scan has no ecia_fields at all.
    matched = outstanding or purchases
    vendor = matched[0].vendor if matched else ''
    order_number = matched[0].supplier_order_reference if matched else ''

    if len(outstanding) == 1:
        params = {'purchase_id': outstanding[0].id}
        if fields.get('Q'):
            # Uncoerced, as every value off a distributor label is: a cut-tape
            # quantity may be a length, and the field stays editable either way.
            params['quantity'] = fields['Q']
        if handheld:
            return url_for('handheld.receive', **params)
        return url_for('product.purchase_receive', **params)

    landing = order_vendors.for_vendor(vendor)
    if landing is not None and landing.receive_landing == order_vendors.LANDING_CHOICE_PAGE:
        if handheld:
            return url_for('handheld.receive_choose', scan=resolution.classification.value)
        return url_for(
            'product.purchase_receive_choice', scan=resolution.classification.value
        )

    if not outstanding:
        flash(
            f"That line of {vendor} order {order_number} is already received.",
            'info',
        )

    if handheld:
        return url_for(
            'handheld.order', vendor=vendor, order_number=order_number,
            highlight=fields.get('P', ''),
        )
    return _order_url(vendor, order_number, fields.get('P', ''))


def _create_url(resolution) -> str:
    """Build the create-form URL carrying everything the scan yielded (FR-018)."""
    prefill = resolution.prefill
    params = {
        'identifier': prefill.get('identifier', ''),
        'id_type': prefill.get('id_type', 'MPN'),
        'raw_scan': resolution.classification.raw,
    }
    if prefill.get('quantity'):
        params['quantity'] = prefill['quantity']
    if prefill.get('order_reference'):
        params['order_reference'] = prefill['order_reference']
    if prefill.get('supplier_order_reference'):
        params['supplier_order_reference'] = prefill['supplier_order_reference']
    if prefill.get('date_code'):
        params['date_code'] = prefill['date_code']
    if prefill.get('distributor_part_number'):
        params['distributor_part_number'] = prefill['distributor_part_number']
    return url_for('product.product_new', **params)


@bp.route('/api/products', methods=['POST'])
def api_create_product():
    """Create a product from JSON."""
    service = _get_catalog_service()
    data = request.get_json(silent=True) or {}

    try:
        product = service.create_product(
            description=data.get('description', ''),
            manufacturer=data.get('manufacturer'),
            manufacturer_part_number=data.get('manufacturer_part_number'),
            specifications=data.get('specifications'),
            category_path=data.get('category_path'),
            location=data.get('location'),
            quantity=data.get('quantity'),
            reorder_threshold=data.get('reorder_threshold'),
            notes=data.get('notes'),
            identifiers=data.get('identifiers'),
            tags=data.get('tags'),
        )
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400

    return jsonify({'success': True, 'product': product.to_dict(include_related=True)}), 201


@bp.route('/api/products/<int:product_id>', methods=['GET'])
def api_get_product(product_id):
    """Fetch one product as JSON."""
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)
    return jsonify({'success': True, 'product': product.to_dict(include_related=True)})


@bp.route('/api/products/<int:product_id>', methods=['DELETE'])
@csrf.exempt
def api_delete_product(product_id: int):
    """Delete a product with no purchases, and what only it owns (077)."""
    deletion = _get_catalog_service().delete_product(product_id)
    if deletion is None:
        raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))
    return jsonify({
        'success': True,
        'product': deletion.product,
        'attachments_deleted': deletion.attachments_deleted,
    })


@bp.route('/api/products/<int:product_id>/quantity', methods=['PATCH'])
def api_set_quantity(product_id):
    """Set, change or stop tracking a quantity (FR-022, FR-023).

    An explicit ``null`` stops tracking, which is a different thing from omitting
    the field -- that distinction is the API-level expression of the tri-state,
    and it is what SC-007 is measured on.
    """
    service = _get_catalog_service()
    data = request.get_json(silent=True)

    if not isinstance(data, dict) or 'quantity' not in data:
        return jsonify({
            'success': False,
            'error': 'Request body must include "quantity" (a number, or null to stop tracking)'
        }), 400

    try:
        product = service.set_quantity(product_id, data['quantity'])
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400

    return jsonify({'success': True, 'product': product.to_dict()})


@bp.route('/api/products/<int:product_id>/stock-status', methods=['PATCH'])
def api_set_stock_status(product_id):
    """Set or clear the manual low/out flag (FR-025)."""
    service = _get_catalog_service()
    data = request.get_json(silent=True)

    if not isinstance(data, dict) or 'stock_status' not in data:
        return jsonify({
            'success': False,
            'error': 'Request body must include "stock_status" ("low", "out", or null)'
        }), 400

    try:
        product = service.set_stock_status(product_id, data['stock_status'])
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400

    return jsonify({'success': True, 'product': product.to_dict()})


class LabelPrintError(RuntimeError):
    """The printer failed on a product label that passed validation."""


def _print_product_label(
    service: CatalogService, product: Product, label_type: Any, label_count: Any = 1
) -> dict:
    """Validate a product label request, compose the label and print it.

    Shared by ``POST /api/products/<id>/label`` and the MCP
    ``print_product_labels`` tool.

    Returns:
        The success body of the label endpoint.

    Raises:
        ValueError: when the request is invalid; the message is the 400's.
        LabelPrintError: when printing fails (already logged).
    """
    from app.services.label_printer import LABEL_TYPES, get_available_label_types
    from app.services.product_label import format_provenance, print_product_label

    label_type = str(label_type).strip()

    if label_type not in LABEL_TYPES:
        raise ValueError(f'Invalid label type. Available types: {get_available_label_types()}')

    # Same rules and the same wording as the item label endpoint in
    # app/main/routes.py, deliberately restated rather than shared: extracting
    # eight lines would mean editing a second blueprint that has nothing else to
    # do with this. Absent means 1, which is what lets a caller that sends no
    # count keep working unchanged.
    # bool is a subclass of int, so True would otherwise pass as 1.
    if isinstance(label_count, bool) or not isinstance(label_count, int):
        raise ValueError('label_count must be a whole number')
    if label_count < 1 or label_count > 99:
        raise ValueError('label_count must be between 1 and 99')

    product_id = product.id

    # Not history[-1]: undated purchases sort last but are not the most recent.
    # Manufacturer and part number come off the product, not the purchase: they
    # are attributes of the thing rather than of the transaction, so a product
    # that has never been bought still has them to print.
    provenance_lines = format_provenance(
        service.get_latest_purchase(product_id),
        manufacturer=product.manufacturer,
        part_number=product.manufacturer_part_number,
    )

    # A tracked product's label says so (071). The count is printed as the
    # operator's day, not the UTC one it was recorded in; a tracked product with
    # no recorded count prints without a date.
    count_date = None
    if product.is_tracked and product.quantity_updated_at is not None:
        count_date = local_date(product.quantity_updated_at)

    try:
        print_product_label(
            description=product.description,
            code=product.internal_code,
            provenance_lines=provenance_lines,
            label_config=LABEL_TYPES[label_type],
            num_copies=label_count,
            count=product.quantity,
            count_date=count_date,
        )
    except Exception as e:
        current_app.logger.error(f'Error printing product label for {product_id}: {e}')
        raise LabelPrintError(str(e)) from e

    current_app.logger.info(
        f'Printed {label_count} {label_type} label(s) for product {product_id} '
        f'({product.internal_code})'
    )

    if label_count == 1:
        message = f'Label printed for {product.description}'
    else:
        message = f'{label_count} labels printed for {product.description}'

    return {
        'success': True,
        'message': message,
        'product_id': product_id,
        'code': product.internal_code,
        'label_type': label_type,
        'label_count': label_count,
    }


@bp.route('/api/products/<int:product_id>/label', methods=['POST'])
def api_print_product_label(product_id):
    """Compose and print a product label (FR-011, FR-013).

    Composes from the stored record every time -- there is no cached image, so a
    reprint after an edited description reflects the edit. What "no re-entry"
    means is that the operator types nothing, which holds unconditionally.
    """
    service = _get_catalog_service()
    product = _product_or_404(service, product_id)

    data = request.get_json(silent=True) or {}

    try:
        return jsonify(_print_product_label(
            service, product, data.get('label_type', ''), data.get('label_count', 1)
        ))
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except LabelPrintError:
        return jsonify({'success': False, 'error': 'Failed to print label'}), 500


@bp.route('/api/products/<int:product_id>/attachments', methods=['GET'])
def api_list_product_attachments(product_id: int):
    """A product's attachments in display order (072)."""
    _product_or_404(_get_catalog_service(), product_id)
    return jsonify({'success': True, 'attachments': _attachments_json('product', product_id)})


@bp.route('/api/purchases/<int:purchase_id>/attachments', methods=['GET'])
def api_list_purchase_attachments(purchase_id: int):
    """A purchase's attachments in display order (072)."""
    _purchase_or_404(_get_catalog_service(), purchase_id)
    return jsonify({'success': True, 'attachments': _attachments_json('purchase', purchase_id)})


@bp.route('/api/products/<int:product_id>/attachments', methods=['POST'])
@csrf.exempt
def api_add_product_attachment(product_id: int):
    """Attach files to a product -- a datasheet, a diagram (FR-034, 072 US3)."""
    _product_or_404(_get_catalog_service(), product_id)
    return _upload_attachments('product', product_id)


@bp.route('/api/purchases/<int:purchase_id>/attachments', methods=['POST'])
@csrf.exempt
def api_add_purchase_attachment(purchase_id: int):
    """Attach files to a purchase -- a saved listing, a receipt (FR-034, 072 US3)."""
    _purchase_or_404(_get_catalog_service(), purchase_id)
    return _upload_attachments('purchase', purchase_id)


@bp.route('/api/products/<int:product_id>/attachments/order', methods=['PUT'])
@csrf.exempt
def api_reorder_product_attachments(product_id: int):
    """Set the display order of a product's attachments (072 FR-007)."""
    return _reorder_attachments('product', product_id)


@bp.route('/api/purchases/<int:purchase_id>/attachments/order', methods=['PUT'])
@csrf.exempt
def api_reorder_purchase_attachments(purchase_id: int):
    """Set the display order of a purchase's attachments (072 FR-007)."""
    return _reorder_attachments('purchase', purchase_id)


@bp.route('/api/attachments/<int:attachment_id>', methods=['DELETE'])
@csrf.exempt
def api_delete_attachment(attachment_id):
    """Remove an attachment, and its bytes if nothing else references them."""
    from app.photo_service import PhotoService

    with PhotoService(_get_storage_backend()) as photos:
        if not photos.delete_attachment(attachment_id):
            raise ItemNotFoundError(
                f"Attachment {attachment_id} not found", item_id=str(attachment_id)
            )

    return '', 204


def _purchase_or_404(service: CatalogService, purchase_id: int):
    """The purchase, or ItemNotFoundError (a 404 under /api/)."""
    purchase = service.get_purchase(purchase_id)
    if purchase is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))
    return purchase


def _owner_attachments(photos: PhotoService, owner: str, owner_id: int) -> list:
    if owner == 'product':
        return photos.get_product_attachments(owner_id)
    return photos.get_purchase_attachments(owner_id)


def _attachments_json(owner: str, owner_id: int) -> List[dict]:
    with PhotoService(_get_storage_backend()) as photos:
        return [attachment_json(a) for a in _owner_attachments(photos, owner, owner_id)]


def _reorder_attachments(owner: str, owner_id: int):
    """Shared PUT handling; the service refuses anything but the full set."""
    body = _json_body()
    with PhotoService(_get_storage_backend()) as photos:
        ordered = photos.reorder_attachments(owner, owner_id, body.get('attachment_ids'))
        return jsonify({'success': True, 'attachments': [attachment_json(a) for a in ordered]})


def _upload_attachments(owner: str, owner_id: int):
    """Shared upload handling for both owners, multipart or JSON (072 R7).

    Multipart sends one or more ``file`` parts; JSON sends
    ``{urls: [...], files: [{filename, content_base64, content_type?}]}``.
    Each entry gets its own outcome, and bytes the owner already holds are a
    duplicate rather than a second copy. Neither form needs a CSRF token: a
    script posts a local file as multipart just as the product page does (073).

    201 when anything was stored; 400 when nothing was and something was
    refused; 200 when every entry was a duplicate. A single multipart file that
    was stored also answers ``attachment`` -- the shape the product page's
    upload script reads.

    An attachment belongs to a product **or** a purchase, never both -- which the
    database enforces, and which this keeps honest by never offering a way to say
    both at once.
    """
    if request.files:
        uploads = [f for f in request.files.getlist('file') if f.filename]
        if not uploads:
            return jsonify({'success': False, 'error': 'A file is required'}), 400
        entries: List[dict] = [
            {'filename': f.filename, 'data': f.read(), 'content_type': f.mimetype}
            for f in uploads
        ]
        single = len(entries) == 1
    else:
        entries = entries_from_json(_json_body())
        single = False

    with PhotoService(_get_storage_backend()) as photos:
        if owner == 'product':
            store = partial(photos.upload_product_attachment_if_new, owner_id)
        else:
            store = partial(photos.upload_purchase_attachment_if_new, owner_id)
        outcomes = add_files(entries, store)
        body: dict = {
            'results': [outcome_json(o, attachment_json, 'attachment') for o in outcomes],
            'attachments': [
                attachment_json(a) for a in _owner_attachments(photos, owner, owner_id)
            ],
        }
        if single and outcomes[0]['outcome'] == 'stored':
            body['attachment'] = outcomes[0]['stored'].to_dict()

    status = intake_status(outcomes)
    body['success'] = status != 400
    if status == 400:
        body['error'] = first_refusal(outcomes)
    return jsonify(body), status


@bp.route('/api/products/<int:product_id>/identifiers', methods=['POST'])
@csrf.exempt
def api_add_identifier(product_id):
    """Attach a coded name to a product (FR-007, FR-010)."""
    service = _get_catalog_service()
    data = request.get_json(silent=True) or {}

    try:
        identifier = service.add_identifier(
            product_id,
            id_type=data.get('id_type', ''),
            value=data.get('value', ''),
            vendor=data.get('vendor'),
            override=bool(data.get('override', False)),
        )
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400
    except DuplicateItemError as e:
        # The value is fine; another product already claims it. Say which one, so
        # the operator can resolve it rather than guess.
        return jsonify({
            'success': False,
            'error': e.message,
            'owning_product_id': int(e.item_id),
        }), 409

    return jsonify({'success': True, 'identifier': identifier.to_dict()}), 201


@bp.route('/api/products/<int:product_id>/identifiers/<int:identifier_id>', methods=['DELETE'])
@csrf.exempt
def api_remove_identifier(product_id, identifier_id):
    """Detach a coded name. The product itself survives losing every name."""
    service = _get_catalog_service()

    if not service.remove_identifier(product_id, identifier_id):
        raise ItemNotFoundError(
            f"Identifier {identifier_id} not found on product {product_id}",
            item_id=str(identifier_id)
        )

    return '', 204


# --- 072: the JSON API for orders, purchases, tags and categories -----------
#
# Every route here is CSRF-exempt: it is called by scripts and agents on the
# LAN, not by a page that holds a token. Refusals are ValidationError and
# ItemNotFoundError, answered by the central handlers (400 and 404 under /api/).

_MONEY_KEYS = frozenset({'unit_price', 'pack_price', 'total', 'shipping', 'tax', 'fees', 'price'})


def _money_as_text(value: Any) -> Any:
    """``value`` with every JSON number under a money key turned into its text.

    The services take money as Decimal-parseable text and refuse a float, so a
    JSON ``1.25`` must reach them as ``'1.25'``. Walks dicts and lists, so line,
    details and bundle prices are all covered.
    """
    if isinstance(value, dict):
        return {
            key: (str(entry) if key in _MONEY_KEYS and isinstance(entry, (int, float))
                  and not isinstance(entry, bool) else _money_as_text(entry))
            for key, entry in value.items()
        }
    if isinstance(value, list):
        return [_money_as_text(entry) for entry in value]
    return value


def _json_body(allowed: Optional[frozenset] = None) -> dict:
    """The request's JSON object, money as text; unknown keys refused by name.

    Raises:
        ValidationError: The request is not ``application/json``, the body is
            not a JSON object, or it carries a key not in
            ``allowed`` (when given).
    """
    # These routes are CSRF-exempt, so the content type is the guard: a
    # cross-site page can send a form or text/plain body without a preflight,
    # but not application/json. An empty JSON body still means "no fields".
    if not request.is_json:
        raise ValidationError(
            'Request body must be JSON (Content-Type: application/json)', field='body'
        )
    body = request.get_json(silent=True)
    if body is None and not request.get_data():
        body = {}
    if not isinstance(body, dict):
        raise ValidationError('Request body must be a JSON object', field='body')
    if allowed is not None:
        unknown = sorted(set(body) - allowed)
        if unknown:
            raise ValidationError(f"Unknown field: {unknown[0]}", field=unknown[0])
    return _money_as_text(body)


def _receive_json(result: dict) -> dict:
    """A ReceiveResult as JSON: its products as their dicts."""
    result = dict(result)
    result['products'] = [product.to_dict() for product in result['products']]
    return json_ready(result)


def _order_lines_json(service: CatalogService, purchase_ids: List[int]) -> list:
    return json_ready(service.get_purchase_lines(purchase_ids))


_ORDER_CREATE_FIELDS = frozenset({
    'vendor', 'order_number', 'order_date', 'order_reference', 'details', 'lines',
})
_ORDER_PATCH_FIELDS = frozenset({'order_number', 'order_date', 'order_reference', 'details'})


@bp.route('/api/orders', methods=['GET'])
def api_list_orders():
    """Orders, most recent first; ``?status=open|complete&vendor=`` (072 US1)."""
    service = _get_catalog_service()
    orders = service.list_orders(
        status=request.args.get('status'), vendor=request.args.get('vendor')
    )
    return jsonify({'success': True, 'orders': json_ready(orders)})


@bp.route('/api/orders', methods=['POST'])
@csrf.exempt
def api_record_order():
    """Record a whole order in one call: every line is written, or none (072 US1)."""
    body = _json_body(_ORDER_CREATE_FIELDS)
    order = _get_catalog_service().record_order(
        body.get('vendor'),
        body.get('order_number'),
        order_date=body.get('order_date'),
        order_reference=body.get('order_reference'),
        lines=body.get('lines'),
        details=body.get('details'),
    )
    return jsonify({'success': True, 'order': json_ready(order)}), 201


@bp.route('/api/orders/<path:vendor>/<order_number>/lines', methods=['POST'])
@csrf.exempt
def api_add_order_lines(vendor: str, order_number: str):
    """Add lines to an existing order, all or none (072 US1)."""
    body = _json_body(frozenset({'lines', 'details'}))
    order = _get_catalog_service().add_order_lines(
        vendor, order_number, body.get('lines'), details=body.get('details')
    )
    return jsonify({'success': True, 'order': json_ready(order)}), 201


@bp.route('/api/orders/<path:vendor>/<order_number>/receive', methods=['POST'])
@csrf.exempt
def api_receive_order(vendor: str, order_number: str):
    """Receive an order's lines; no ``lines`` receives every outstanding one (072 US2)."""
    body = _json_body(frozenset({'received_date', 'lines'}))
    result = _get_catalog_service().receive_order(
        vendor, order_number, lines=body.get('lines'), received_date=body.get('received_date')
    )
    return jsonify({'success': True, **_receive_json(result)})


@bp.route('/api/orders/<path:vendor>/<order_number>', methods=['GET'])
def api_get_order(vendor: str, order_number: str):
    """One order with its details and lines; 404 when it has no lines (072 US1)."""
    order = _get_catalog_service().get_order(vendor, order_number)
    return jsonify({'success': True, 'order': json_ready(order)})


@bp.route('/api/orders/<path:vendor>/<order_number>', methods=['PATCH'])
@csrf.exempt
def api_update_order(vendor: str, order_number: str):
    """Correct an order's number, date, reference and details (072 US1).

    A key the body leaves out is left alone on every line; an explicit null
    clears it.
    """
    service = _get_catalog_service()
    body = _json_body(_ORDER_PATCH_FIELDS)
    current = service.get_order(vendor, order_number)

    new_number = body['order_number'] if 'order_number' in body else current['order_number']
    updated = service.update_order(
        vendor,
        order_number,
        new_number,
        order_date=body.get('order_date', KEEP),
        order_reference=body.get('order_reference', KEEP),
        details=body.get('details'),
    )
    if not updated:
        raise ItemNotFoundError(f"No {vendor} order {order_number}", item_id=order_number)

    order = service.get_order(vendor, str(new_number).strip())
    return jsonify({'success': True, 'order': json_ready(order)})


_PURCHASE_CREATE_FIELDS = frozenset({
    'packs', 'pack_size', 'pack_price', 'vendor', 'vendor_item_id', 'listing_title',
    'listing_url', 'order_date', 'received_date', 'quantity', 'unit_price', 'order_reference',
    'supplier_order_reference', 'notes', 'order_line_number',
})
_PURCHASE_PATCH_FIELDS = frozenset({
    'vendor', 'vendor_item_id', 'listing_title', 'listing_url', 'order_date',
    'received_date', 'quantity', 'unit_price', 'pack_size', 'pack_price',
    'order_reference', 'supplier_order_reference', 'order_line_number', 'notes',
    'bundle_label',
})


@bp.route('/api/products/<int:product_id>/purchases', methods=['GET'])
def api_list_product_purchases(product_id: int):
    """A product's purchases, oldest first (072 US4)."""
    service = _get_catalog_service()
    _product_or_404(service, product_id)
    ids = [purchase.id for purchase in service.get_purchase_history(product_id)]
    return jsonify({'success': True, 'purchases': _order_lines_json(service, ids)})


@bp.route('/api/products/<int:product_id>/purchases', methods=['POST'])
@csrf.exempt
def api_record_purchase(product_id: int):
    """Record a purchase, as the product's Record a Purchase form does (072 US4).

    Also takes ``order_line_number``, which that form does not show.
    """
    service = _get_catalog_service()
    _product_or_404(service, product_id)
    body = _json_body(_PURCHASE_CREATE_FIELDS)
    body.setdefault('vendor', '')

    purchase = service.record_purchase_with_pack(product_id, **body)

    return jsonify({
        'success': True, 'purchase': _order_lines_json(service, [purchase.id])[0],
    }), 201


@bp.route('/api/purchases/outstanding', methods=['GET'])
def api_outstanding_purchases():
    """Every outstanding purchase, in the Outstanding Products order (072 US4)."""
    service = _get_catalog_service()
    ids = [purchase.id for purchase in service.find_outstanding_purchases()]
    return jsonify({'success': True, 'purchases': _order_lines_json(service, ids)})


@bp.route('/api/purchases/receive', methods=['POST'])
@csrf.exempt
def api_receive_purchases():
    """Receive purchases by id, from any orders, all or none (072 US2)."""
    body = _json_body(frozenset({'received_date', 'lines'}))
    result = _get_catalog_service().receive_purchase_lines(
        body.get('lines'), received_date=body.get('received_date')
    )
    return jsonify({'success': True, **_receive_json(result)})


@bp.route('/api/purchases/<int:purchase_id>', methods=['GET'])
def api_get_purchase(purchase_id: int):
    """One purchase as an order line (072 US4)."""
    lines = _order_lines_json(_get_catalog_service(), [purchase_id])
    if not lines:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))
    return jsonify({'success': True, 'purchase': lines[0]})


@bp.route('/api/purchases/<int:purchase_id>', methods=['PATCH'])
@csrf.exempt
def api_update_purchase(purchase_id: int):
    """Correct a purchase in place (072 US4).

    An absent field is left alone; null or ``""`` clears it, as the MCP
    ``edit_purchase`` tool does. ``update_purchase`` reads None as "leave it",
    so a null is passed on as blank.
    """
    service = _get_catalog_service()
    body = {
        name: '' if value is None else value
        for name, value in _json_body(_PURCHASE_PATCH_FIELDS).items()
    }
    if service.update_purchase(purchase_id, **body) is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))
    return jsonify({
        'success': True, 'purchase': _order_lines_json(service, [purchase_id])[0],
    })


@bp.route('/api/purchases/<int:purchase_id>', methods=['DELETE'])
@csrf.exempt
def api_delete_purchase(purchase_id: int):
    """Delete a purchase and its attachments (072 US4)."""
    deletion = _get_catalog_service().delete_purchase(purchase_id)
    if deletion is None:
        raise ItemNotFoundError(f"Purchase {purchase_id} not found", item_id=str(purchase_id))
    return jsonify({
        'success': True,
        'attachments_deleted': deletion.attachments_deleted,
        'product_id': deletion.product_id,
    })


@bp.route('/api/tags/counts', methods=['GET'])
def api_tag_counts():
    """Every tag with how many products carry it (072 US6)."""
    tags = _get_catalog_service().tag_list_with_counts()
    return jsonify({
        'success': True,
        'tags': [{'name': tag['name'], 'count': tag['count']} for tag in tags],
    })


@bp.route('/api/tags/rename', methods=['POST'])
@csrf.exempt
def api_rename_tag():
    """Rename a tag, merging into the target when it exists (072 US6)."""
    body = _json_body(frozenset({'old_name', 'new_name'}))
    report = _get_catalog_service().rename_tag(
        body.get('old_name', ''), body.get('new_name', '')
    )
    return jsonify({'success': True, **json_ready(report)})


@bp.route('/api/categories/rename', methods=['POST'])
@csrf.exempt
def api_rename_category():
    """Rename a category with its sub-categories (072 US6)."""
    body = _json_body(frozenset({'old_path', 'new_path'}))
    report = _get_catalog_service().rename_category(
        body.get('old_path', ''), body.get('new_path', '')
    )
    return jsonify({'success': True, **json_ready(report)})
