"""MCP tools for catalog products (070): search, read, add, edit, count, flag, move, labels.

Each tool calls the ``CatalogService`` method the product pages and JSON APIs
call, or the product route helper the page uses (``_move_products``,
``_print_product_label``), so validation is the web's. ``ValidationError`` and
``ItemNotFoundError`` become tool errors with the service's message.

Author: Jason Antman, 2026.
"""

from typing import Any

from app.catalog_service import CatalogService
from app.database import Product
from app.exceptions import (
    CaptureDecisionRequired,
    DuplicateItemError,
    ItemNotFoundError,
    ValidationError,
)
from app.mcp.item_tools import LABEL_PROPERTIES, label_outcome
from app.mcp.tools import (
    PAGING_PROPERTIES,
    ToolError,
    boolean,
    integer,
    nullable_string,
    paginate,
    product_detail,
    product_summary,
    schema,
    string,
    tool,
)
from app.models import IdentifierType
from app.product.routes import (
    LabelPrintError,
    _asin_from_url,
    _get_catalog_service,
    _mcmaster_part_from_url,
    _move_products,
    _print_product_label,
    _vendor_from_url,
)
from app.utils.json_ready import json_ready

PRODUCT_REF_PROPERTIES = {
    'code': string('The product\'s internal code (WIT plus ten characters, on its label).'),
    'product_id': integer('The product\'s numeric ID (as in its web page URL).'),
}

PRODUCT_LIST = {
    'type': 'array',
    'minItems': 1,
    'items': {'type': ['string', 'integer']},
    'description': 'Products, each an internal code (string) or a product ID (integer).',
}


def _load(service: CatalogService, product_id: int) -> Product:
    product = service.get_product(product_id)
    if product is None:
        raise ToolError(f'Product {product_id} not found')
    return product


def _by_code(service: CatalogService, code: str) -> Product:
    normalized = code.strip().upper()
    found = service.find_product_by_identifier(normalized, id_type=IdentifierType.INTERNAL.value)
    if found is None:
        raise ToolError(f'No product carries the code {code}')
    return _load(service, found.id)


def _resolve_product(service: CatalogService, args: dict) -> Product:
    """The product ``code`` or ``product_id`` names; exactly one must be given."""
    has_code = args.get('code') is not None
    has_id = args.get('product_id') is not None
    if has_code == has_id:
        raise ToolError('Give exactly one of code or product_id')
    if has_code:
        return _by_code(service, args['code'])
    return _load(service, args['product_id'])


def _resolve_reference(service: CatalogService, reference: Any) -> Product:
    """A product named by a code (string) or an ID (integer)."""
    if isinstance(reference, str):
        return _by_code(service, reference)
    return _load(service, reference)


def _detail(service: CatalogService, product_id: int) -> dict:
    product = _load(service, product_id)
    return product_detail(product, service.get_latest_purchase(product_id))


def _service_call(func: Any, *args: Any, **kwargs: Any) -> Any:
    """Run a service write, turning its refusals into tool errors."""
    try:
        return func(*args, **kwargs)
    except (ValidationError, ItemNotFoundError) as e:
        raise ToolError(e.message)


# --------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------

@tool(
    name='search_products',
    title='Search products',
    description=(
        'Search the product catalog by text (description, specifications, manufacturer, '
        'part numbers, notes and every identifier, including internal codes), category '
        'subtree, tag, stock state, specification, or missing category/location. '
        'At most 500 matches are considered; results are paged.'
    ),
    input_schema=schema({
        'query': string('Free text, or an identifier such as a part number or code.'),
        'category': string('Category path; matches it and its sub-categories.'),
        'tag': string('Tag name.'),
        'stock': string('Stock state, as the Products page filter.',
                        enum=['low', 'on-order', 'tracked', 'untracked', 'none-on-hand']),
        'spec_name': string('Specification name (whole, case-insensitive).'),
        'spec_value': string('With spec_name: text the value contains.'),
        'missing': string('Only products still missing this.',
                          enum=['category', 'location', 'either']),
        **PAGING_PROPERTIES,
    }),
    read_only=True,
)
def search_products(args: dict) -> dict:
    products = _get_catalog_service().search_products(
        query=args.get('query'),
        category=args.get('category'),
        tag=args.get('tag'),
        stock=args.get('stock'),
        spec_name=args.get('spec_name'),
        spec_value=args.get('spec_value'),
        missing=args.get('missing'),
    )
    page, paging = paginate(products, args.get('limit'), args.get('offset'))
    return {**paging, 'products': [product_summary(p) for p in page]}


@tool(
    name='get_product',
    title='Get a product',
    description=(
        'Full details of one product by internal code or product ID: identifiers, '
        'category, specifications, tags, quantity with when it was counted, low/out flag '
        'with when it was set, location, and the latest purchase.'
    ),
    input_schema=schema(PRODUCT_REF_PROPERTIES),
    read_only=True,
)
def get_product(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    return {'product': product_detail(product, service.get_latest_purchase(product.id))}


@tool(
    name='get_reorder_list',
    title='Get the reorder list',
    description=(
        'Products that need buying: counted below their reorder threshold, or flagged '
        'low/out. on_order says whether an order for one is already outstanding.'
    ),
    input_schema=schema({}),
    read_only=True,
)
def get_reorder_list(args: dict) -> dict:
    service = _get_catalog_service()
    entries = []
    for entry in service.get_reorder_products():
        product = entry['product']
        reasons = []
        if entry['is_threshold_low']:
            reasons.append('below reorder threshold')
        if entry['is_manually_low']:
            reasons.append(f'flagged {product.stock_status}')
        entries.append({
            # Reloaded: the reorder query does not load identifiers, and the
            # summary carries the internal code.
            'product': product_summary(_load(service, product.id)),
            'reason': '; '.join(reasons),
            'on_order': entry['is_on_order'],
        })
    return {'products': entries}


# --------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------

_SPECIFICATIONS = {
    'type': 'array',
    'description': 'Specifications in display order.',
    'items': schema({'name': string('Name.'), 'value': string('Value.')},
                    required=('name', 'value')),
}

_EDITABLE_PROPERTIES = {
    'description': string('The product\'s description (its name in the catalog).'),
    'manufacturer': nullable_string('Manufacturer.'),
    'manufacturer_part_number': nullable_string('Manufacturer part number.'),
    'category_path': nullable_string('Category path, e.g. "electronics/ics/op-amps".'),
    'location': nullable_string('Storage location.'),
    'sub_location': nullable_string('Bin or drawer within the location.'),
    'notes': nullable_string('Notes.'),
    'reorder_threshold': {'type': ['integer', 'null'], 'minimum': 0,
                          'description': 'Reorder when the count falls to this; needs a count.'},
}


NEW_PRODUCT_SCHEMA = schema({
    **_EDITABLE_PROPERTIES,
    'quantity': {'type': ['integer', 'null'], 'minimum': 0,
                 'description': 'Count on hand; omit or null for not tracked.'},
    'specifications': _SPECIFICATIONS,
    'tags': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Tag names.'},
    'identifiers': {
        'type': 'array',
        'description': 'Identifiers to attach.',
        'items': schema({
            'type': string('Identifier type.',
                           enum=[t.value for t in IdentifierType
                                 if t is not IdentifierType.INTERNAL]),
            'value': string('Identifier value.'),
            'vendor': string('Vendor, for VENDOR and DISTRIBUTOR identifiers.'),
        }, required=('type', 'value')),
    },
}, required=('description',))


def product_fields(args: dict) -> dict:
    """``add_product`` arguments as ``CatalogService.create_product`` keywords."""
    fields = dict(args)
    if 'identifiers' in fields:
        fields['identifiers'] = [
            {'id_type': i['type'], 'value': i['value'], 'vendor': i.get('vendor')}
            for i in fields['identifiers']
        ]
    return fields


@tool(
    name='add_product',
    title='Add a product',
    description=(
        'Add a product to the catalog. Only the description is required. Returns the '
        'product with its new internal code. quantity omitted means the count is not tracked.'
    ),
    input_schema=NEW_PRODUCT_SCHEMA,
    read_only=False,
)
def add_product(args: dict) -> dict:
    service = _get_catalog_service()
    product = _service_call(service.create_product, **product_fields(args))
    return {'product': _detail(service, product.id)}


@tool(
    name='edit_product',
    title='Edit a product',
    description=(
        'Change fields of one product (by code or product_id). Only the fields given '
        'change; null clears an optional field. specifications, when given, replaces the '
        'whole set. Counts, flags and moves have their own tools.'
    ),
    input_schema=schema({**PRODUCT_REF_PROPERTIES, **_EDITABLE_PROPERTIES,
                         'specifications': _SPECIFICATIONS}),
    read_only=False,
)
def edit_product(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    fields = {k: v for k, v in args.items() if k not in PRODUCT_REF_PROPERTIES}
    if not fields:
        raise ToolError('No fields to change were given')
    _service_call(service.update_product, product.id, **fields)
    return {'product': _detail(service, product.id)}


@tool(
    name='set_product_category',
    title='Set product category',
    description=(
        'Give one or more products the same category. All or nothing: if any product is '
        'unknown or the category is invalid, nothing changes. A new category path is created.'
    ),
    input_schema=schema({
        'products': PRODUCT_LIST,
        'category_path': string('The category path to set; blank is refused.'),
    }, required=('products', 'category_path')),
    read_only=False,
    idempotent=True,
)
def set_product_category(args: dict) -> dict:
    service = _get_catalog_service()
    products = [_resolve_reference(service, ref) for ref in args['products']]
    report = _service_call(service.set_category, [p.id for p in products], args['category_path'])
    return {
        'category_path': report['category_path'],
        'products': [product_summary(_load(service, p.id)) for p in products],
    }


@tool(
    name='set_product_count',
    title='Record a product count',
    description=(
        'Record how many of a product are on hand (a fresh count, which resets its age), '
        'or null to stop tracking the count.'
    ),
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'quantity': {'type': ['integer', 'null'], 'minimum': 0,
                     'description': 'Count on hand, or null for not tracked.'},
    }, required=('quantity',)),
    read_only=False,
    idempotent=True,
)
def set_product_count(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    _service_call(service.set_quantity, product.id, args['quantity'])
    return {'product': _detail(service, product.id)}


@tool(
    name='adjust_product_count',
    title='Adjust a product count',
    description=(
        'Add to or take from a tracked product count, as the +/- buttons on the product '
        'page do (a fresh count). Refused for an untracked product or below zero.'
    ),
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'delta': integer('Signed amount to add (negative to take away); not zero.'),
    }, required=('delta',)),
    read_only=False,
)
def adjust_product_count(args: dict) -> dict:
    delta = args['delta']
    if delta == 0:
        raise ToolError("Argument 'delta' must not be zero")
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    previous = product.quantity
    if previous is None:
        raise ToolError('This product\'s count is not tracked; record a count with set_product_count first')
    if previous + delta < 0:
        raise ToolError(f'The count would go below zero ({previous} {delta:+d})')
    _service_call(service.set_quantity, product.id, previous + delta)
    return {'product': _detail(service, product.id), 'previous_quantity': previous}


@tool(
    name='set_product_stock_flag',
    title='Set product low/out flag',
    description='Flag a product low or out, or clear the flag with null. Independent of any count.',
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'flag': {'type': ['string', 'null'], 'enum': ['low', 'out', None],
                 'description': '"low", "out", or null to clear.'},
    }, required=('flag',)),
    read_only=False,
    idempotent=True,
)
def set_product_stock_flag(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    _service_call(service.set_stock_status, product.id, args['flag'])
    return {'product': _detail(service, product.id)}


@tool(
    name='move_products',
    title='Move products',
    description=(
        'Move one or more products (by internal code) to a location. The sub-location is '
        'replaced: give one, or the old one is cleared. Reports each product that could '
        'not be moved; the rest still move.'
    ),
    input_schema=schema({
        'products': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'},
                     'description': 'Internal codes of the products to move.'},
        'location': string('Destination location.'),
        'sub_location': nullable_string('Destination sub-location; omitted or null clears it.'),
    }, required=('products', 'location')),
    read_only=False,
    idempotent=True,
)
def move_products(args: dict) -> dict:
    result = _move_products([
        {'code': code, 'new_location': args['location'],
         'new_sub_location': args.get('sub_location')}
        for code in args['products']
    ])
    outcome = {
        'moved': result['moved_count'],
        'total': result['total_count'],
        'failed': result['failed_moves'],
    }
    if outcome['moved'] == 0:
        raise ToolError('No products were moved', details=outcome)
    return outcome


@tool(
    name='print_product_labels',
    title='Print product labels',
    description='Print labels (description, code barcode, provenance) for one or more products.',
    input_schema=schema({'products': PRODUCT_LIST, **LABEL_PROPERTIES},
                        required=('products', 'label_type')),
    read_only=False,
)
def print_product_labels(args: dict) -> dict:
    service = _get_catalog_service()
    printed: list[str] = []
    failed: list[dict] = []
    for reference in args['products']:
        try:
            product = _resolve_reference(service, reference)
        except ToolError as e:
            failed.append({'code': reference, 'error': e.message})
            continue
        try:
            _print_product_label(service, product, args['label_type'], args.get('label_count', 1))
            printed.append(product.internal_code)
        except ValueError as e:
            failed.append({'code': product.internal_code, 'error': str(e)})
        except LabelPrintError as e:
            failed.append({'code': product.internal_code, 'error': f'Failed to print label: {e}'})
    return label_outcome(printed, failed)


@tool(
    name='delete_product',
    title='Delete a product',
    description=(
        'Permanently delete one product recorded in error, with everything recorded on it: '
        'identifiers, specifications, tags, count, notes and attachments. There is no undo. Needs both product_id and code, '
        'which must name the same product. Refused while the product has purchases. The '
        'answer describes the deleted product, so an identifier worth keeping can be added '
        'to another with add_product_identifier.'
    ),
    input_schema=schema(PRODUCT_REF_PROPERTIES, required=('product_id', 'code')),
    read_only=False,
    destructive=True,
)
def delete_product(args: dict) -> dict:
    service = _get_catalog_service()
    product = _load(service, args['product_id'])
    if product.internal_code != args['code'].strip().upper():
        # Without the right code: handing it over would make the check a
        # formality for a caller that had the wrong product.
        raise ToolError(
            f'product_id {args["product_id"]} and code {args["code"]} do not name the same '
            f'product; nothing was deleted. Check which product is meant with get_product.'
        )
    deleted = _detail(service, product.id)
    deletion = _service_call(service.delete_product, product.id)
    if deletion is None:
        raise ToolError(f'Product {product.id} not found')
    return {'deleted': deleted, 'attachments_deleted': deletion.attachments_deleted}


# --------------------------------------------------------------------------
# Identifiers, capture, scans, tags and categories (072)
# --------------------------------------------------------------------------

@tool(
    name='add_product_identifier',
    title='Add a product identifier',
    description=(
        'Attach an identifier (part number, UPC, vendor item id...) to a product. Refused '
        'when another product already carries it, naming that product. A GTIN with a bad '
        'check digit is refused unless override is true.'
    ),
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'type': string('Identifier type.', enum=[t.value for t in IdentifierType
                                                 if t is not IdentifierType.INTERNAL]),
        'value': string('Identifier value.'),
        'vendor': string('Vendor, for VENDOR and DISTRIBUTOR identifiers.'),
        'override': boolean('Store a GTIN whose check digit failed anyway.'),
    }, required=('type', 'value')),
    read_only=False,
)
def add_product_identifier(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    try:
        _service_call(service.add_identifier, product.id, id_type=args['type'],
                      value=args['value'], vendor=args.get('vendor'),
                      override=args.get('override', False))
    except DuplicateItemError as e:
        owner = service.get_product(int(e.item_id)) if e.item_id else None
        named = f'{owner.internal_code} ({owner.description})' if owner else e.item_id
        raise ToolError(f'{e.message} -- it belongs to product {named}',
                        details={'owning_product_id': int(e.item_id) if e.item_id else None})
    return {'product': _detail(service, product.id)}


@tool(
    name='remove_product_identifier',
    title='Remove a product identifier',
    description=(
        'Detach one identifier from a product, by the identifier_id get_product lists.'
    ),
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'identifier_id': integer('The identifier row to remove.'),
    }, required=('identifier_id',)),
    read_only=False,
    destructive=True,
)
def remove_product_identifier(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    if not _service_call(service.remove_identifier, product.id, args['identifier_id']):
        raise ToolError(f'Product {product.internal_code} has no identifier '
                        f'{args["identifier_id"]}')
    return {'product': _detail(service, product.id)}


@tool(
    name='capture_listing',
    title='Capture a listing',
    description=(
        'Record an order for a vendor listing (URL) as an outstanding purchase, attached to '
        'the product the listing\'s item id already names or a new one. The vendor and item '
        'id are derived from the URL when not given. When the capture looks like one '
        'already recorded, or the item id names a product without corroboration, it is '
        'refused with details.assessment; call again with the same arguments plus '
        'acknowledged_duplicate_of for the first and attach_to for the second, or both when '
        'both are reported. Acknowledging does not choose the product: without attach_to, a '
        'listing whose item id names no product gets a new one.'
    ),
    input_schema=schema({
        'url': string('The listing URL.'),
        'description': string('Your own wording for the product. Replaces the description of '
                              'the product it is attached to.'),
        'unit_price': {'type': ['string', 'number'], 'description': 'Price of one item.'},
        'quantity': integer('How many.', minimum=1),
        'order_date': string('When it was ordered, YYYY-MM-DD; defaults to today.'),
        'vendor': string('The vendor; derived from the URL when omitted.'),
        'vendor_item_id': string('The vendor\'s item id; derived from the URL when omitted.'),
        'listing_title': string('The listing\'s title, as the vendor wrote it.'),
        'manufacturer': string('Manufacturer.'),
        'manufacturer_part_number': string('Manufacturer part number.'),
        'acknowledged_duplicate_of': integer('A purchase the assessment showed, to record '
                                             'alongside anyway.'),
        'attach_to': {'type': ['string', 'integer'],
                      'description': '"new" for a new product, or the ID of an existing '
                                     'product to attach to. When the item id already names '
                                     'a product, only that product\'s ID or "new". Attaching does '
                                     'not add the item id to the product; '
                                     'add_product_identifier does.'},
    }, required=('url',)),
    read_only=False,
)
def capture_listing(args: dict) -> dict:
    service = _get_catalog_service()
    url = args['url'].strip()
    unit_price = args.get('unit_price')
    # capture_order takes anything unreadable as not given; say so instead.
    attach_to = args.get('attach_to')
    if attach_to not in (None, '', 'new'):
        try:
            int(attach_to)
        except ValueError:
            raise ToolError('attach_to must be "new" or a product ID')
    try:
        purchase = service.capture_order(
            vendor=args.get('vendor') or _vendor_from_url(url),
            vendor_item_id=(args.get('vendor_item_id') or _asin_from_url(url)
                            or _mcmaster_part_from_url(url)),
            listing_title=args.get('listing_title'),
            url=url,
            unit_price=None if unit_price is None else str(unit_price),
            quantity=args.get('quantity'),
            order_date=args.get('order_date'),
            description=args.get('description'),
            manufacturer=args.get('manufacturer'),
            manufacturer_part_number=args.get('manufacturer_part_number'),
            acknowledged_duplicate_of=args.get('acknowledged_duplicate_of'),
            attach_to=attach_to,
            refuse_missing_product=True,
        )
    except CaptureDecisionRequired as e:
        raise ToolError(e.message, details={
            'assessment': json_ready(e.assessment.to_dict()) if e.assessment else None,
        })
    except (ValidationError, ItemNotFoundError) as e:
        raise ToolError(e.message)
    return {'purchase': json_ready(service.get_purchase_lines([purchase.id])[0])}


@tool(
    name='resolve_scan',
    title='Resolve a scan',
    description=(
        'What a scanned or typed code is: a product we hold, a line of a captured order to '
        'receive, an inventory item, or unknown (with what to prefill or search for). An '
        'INTERNAL code answered with outcome search is one no product carries.'
    ),
    input_schema=schema({'scan': string('The text exactly as scanned or typed.')},
                        required=('scan',)),
    read_only=True,
)
def resolve_scan(args: dict) -> dict:
    return json_ready(_get_catalog_service().scan(args['scan']).to_dict())


@tool(
    name='list_tags',
    title='List tags',
    description='Every product tag with how many products carry it, alphabetically.',
    input_schema=schema({}),
    read_only=True,
)
def list_tags(args: dict) -> dict:
    return {'tags': [{'name': t['name'], 'count': t['count']}
                     for t in _get_catalog_service().tag_list_with_counts()]}


@tool(
    name='rename_tag',
    title='Rename a tag',
    description='Rename a tag on every product; when the new name exists the two are merged.',
    input_schema=schema({'old_name': string('The tag now.'), 'new_name': string('Its new name.')},
                        required=('old_name', 'new_name')),
    read_only=False,
    idempotent=True,
)
def rename_tag(args: dict) -> dict:
    return _service_call(_get_catalog_service().rename_tag, args['old_name'], args['new_name'])


@tool(
    name='rename_category',
    title='Rename a category',
    description=(
        'Rename a category path, carrying its sub-categories and their products. All or '
        'nothing.'
    ),
    input_schema=schema({'old_path': string('The category now, e.g. "electronics/ics".'),
                         'new_path': string('What it becomes.')},
                        required=('old_path', 'new_path')),
    read_only=False,
    idempotent=True,
)
def rename_category(args: dict) -> dict:
    return _service_call(_get_catalog_service().rename_category,
                         args['old_path'], args['new_path'])
