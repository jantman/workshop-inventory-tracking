"""MCP tools for orders, purchases and receiving (072).

Each tool calls the ``CatalogService`` method the JSON routes call, so
validation is the service's: a refused write changes nothing and its message
becomes the tool error. Results pass through :func:`json_ready`, so money is a
decimal string and a date is ISO 8601 text. Money arguments accept a string or
a JSON number; a number is turned into its text by :func:`money_strings`
before the service sees it, because the service refuses floats.

Author: Jason Antman, 2026.
"""

from typing import Any, Optional

from app.catalog_service import KEEP, CatalogService
from app.mcp.product_tools import (
    NEW_PRODUCT_SCHEMA,
    PRODUCT_REF_PROPERTIES,
    _resolve_product,
    _service_call,
    product_fields,
)
from app.mcp.tools import (
    PAGING_PROPERTIES,
    ToolError,
    integer,
    measurement,
    nullable_string,
    paginate,
    product_summary,
    schema,
    string,
    tool,
)
from app.product.routes import _get_catalog_service
from app.utils.json_ready import json_ready

MONEY_KEYS = ('unit_price', 'pack_price', 'total', 'shipping', 'tax', 'fees', 'price')


def money_strings(value: Any) -> Any:
    """``value`` with every number under a money key turned into its text.

    Walks dicts and lists; a money key's string or null is left as it is.
    """
    if isinstance(value, list):
        return [money_strings(entry) for entry in value]
    if isinstance(value, dict):
        return {
            key: measurement(entry) if key in MONEY_KEYS and entry is not None
            and not isinstance(entry, (dict, list)) else money_strings(entry)
            for key, entry in value.items()
        }
    return value


def _money(description: str, nullable: bool = False) -> dict:
    types = ['string', 'number', 'null'] if nullable else ['string', 'number']
    return {'type': types, 'description': f'{description} Dollars, e.g. "12.50" or 12.5.'}


def _date(description: str) -> dict:
    return string(f'{description} YYYY-MM-DD (or ISO 8601 date and time; one with an offset '
                  f'is converted to local time).')


# --------------------------------------------------------------------------
# Shared argument shapes (the REST contract's Line, details and ReceiveLine)
# --------------------------------------------------------------------------

LINE = schema({
    'product': {'type': ['string', 'integer'],
                'description': 'An existing product: internal code (string) or product ID '
                               '(integer). Give this or new_product.'},
    'new_product': {**NEW_PRODUCT_SCHEMA,
                    'description': 'A product to create with the order, as add_product takes '
                                   'it. Give this or product.'},
    'quantity': integer('Items brought in.', minimum=1),
    'unit_price': _money('Price of one item; blank for a line in a bundle.'),
    'packs': integer('Packs bought; needs pack_size 2 or more.', minimum=1),
    'pack_size': integer('Units in one pack.', minimum=1),
    'pack_price': _money('Paid for one pack; needs pack_size 2 or more.'),
    'line_number': integer('Line number on the order; omitted continues after the highest.',
                           minimum=1),
    'bundle_label': string('The bundle (from details.bundles) this line was priced in.'),
    'vendor_item_id': string('The vendor\'s identifier for the item, e.g. an ASIN.'),
    'listing_title': string('The vendor\'s title for the item.'),
    'listing_url': string('The listing\'s address.'),
    'notes': string('Notes for this line.'),
})

LINES = {'type': 'array', 'minItems': 1, 'items': LINE,
         'description': 'Order lines; each names product or new_product.'}

DETAILS = schema({
    'total': _money('Order total.', nullable=True),
    'shipping': _money('Shipping.', nullable=True),
    'tax': _money('Tax.', nullable=True),
    'fees': _money('Other fees.', nullable=True),
    'notes': nullable_string('Order notes.'),
    'bundles': {
        'type': 'array',
        'description': 'Bundles: several lines sold for one price. Lines name one by label.',
        'items': schema({'label': string('Bundle label.'),
                         'price': _money('What the bundle cost.', nullable=True)},
                        required=('label',)),
    },
})
DETAILS_PROPERTY = {**DETAILS, 'description': 'Order-level data: totals, notes, bundles.'}

RECEIVE_LINE = schema({
    'purchase_id': integer('The purchase (order line) to receive.'),
    'quantity': integer('How many arrived, when not as ordered. Refused on a line already '
                        'received.', minimum=1),
    'count': integer('Shelf count after the receipt; sets the product\'s count, dated now.',
                     minimum=0),
    'location': string('Move the product here.'),
    'sub_location': string('With location: the bin or drawer.'),
    'notes': string('Notes recorded on the purchase. Refused on a line already received.'),
}, required=('purchase_id',))

RECEIVE_LINES = {'type': 'array', 'minItems': 1, 'items': RECEIVE_LINE,
                 'description': 'Lines to receive, each with optional count and location.'}

ORDER_KEY = {
    'vendor': string('The order\'s vendor, as stored (see list_orders).'),
    'order_number': string('The vendor\'s order number.'),
}


def _order_call(func: Any, *args: Any, **kwargs: Any) -> Any:
    """Run a service call, turning its refusals into tool errors."""
    return _service_call(func, *args, **money_strings(kwargs))


def _order(service: CatalogService, vendor: str, order_number: str) -> dict:
    return json_ready(_service_call(service.get_order, vendor, order_number))


def _receive_result(result: dict) -> dict:
    """A ReceiveResult with its products as product summaries."""
    products = result.pop('products')
    return {**json_ready(result), 'products': [product_summary(p) for p in products]}


def _purchase_line(service: CatalogService, purchase_id: int) -> dict:
    lines = service.get_purchase_lines([purchase_id])
    if not lines:
        raise ToolError(f'Purchase {purchase_id} not found')
    return json_ready(lines[0])


# --------------------------------------------------------------------------
# Orders
# --------------------------------------------------------------------------

@tool(
    name='record_order',
    title='Record an order',
    description=(
        'Record a whole order in one step: its lines (existing products by code or ID, '
        'or new products created with the order), and optional order-level details '
        '(total, shipping, tax, fees, notes, bundles). All or nothing: any refused line '
        'writes nothing. Refused when the vendor already has that order number; use '
        'add_order_lines to extend one.'
    ),
    input_schema=schema({
        **ORDER_KEY,
        'order_date': _date('When it was ordered.'),
        'order_reference': string('Your own reference for the order.'),
        'details': DETAILS_PROPERTY,
        'lines': LINES,
    }, required=('vendor', 'order_number', 'lines')),
    read_only=False,
)
def record_order(args: dict) -> dict:
    lines = [_line_fields(line) for line in args['lines']]
    order = _order_call(
        _get_catalog_service().record_order, vendor=args['vendor'],
        order_number=args['order_number'], order_date=args.get('order_date'),
        order_reference=args.get('order_reference'), lines=lines,
        details=args.get('details'),
    )
    return {'order': json_ready(order)}


def _line_fields(line: dict) -> dict:
    """A Line argument as the service takes it (``new_product`` in create_product terms)."""
    if ('product' in line) == ('new_product' in line):
        raise ToolError('Each line needs exactly one of product or new_product')
    if 'new_product' in line:
        return {**line, 'new_product': product_fields(line['new_product'])}
    return line


@tool(
    name='add_order_lines',
    title='Add lines to an order',
    description=(
        'Add lines to an order already recorded. The new lines take the order\'s date and '
        'reference. details, when given, merges: fields given are written and bundles '
        'given are added (or update the price of the bundle with that label).'
    ),
    input_schema=schema({**ORDER_KEY, 'lines': LINES, 'details': DETAILS_PROPERTY},
                        required=('vendor', 'order_number', 'lines')),
    read_only=False,
)
def add_order_lines(args: dict) -> dict:
    lines = [_line_fields(line) for line in args['lines']]
    order = _order_call(
        _get_catalog_service().add_order_lines, vendor=args['vendor'],
        order_number=args['order_number'], lines=lines, details=args.get('details'),
    )
    return {'order': json_ready(order)}


@tool(
    name='list_orders',
    title='List orders',
    description=(
        'Orders, most recent first, with line and outstanding counts. status "open" means '
        'something is still to arrive. vendor matches ignoring case.'
    ),
    input_schema=schema({
        'status': string('Only open or only complete orders.', enum=['open', 'complete']),
        'vendor': string('Only this vendor\'s orders.'),
        **PAGING_PROPERTIES,
    }),
    read_only=True,
)
def list_orders(args: dict) -> dict:
    orders = _service_call(_get_catalog_service().list_orders,
                           status=args.get('status'), vendor=args.get('vendor'))
    page, paging = paginate(orders, args.get('limit'), args.get('offset'))
    return {**paging, 'orders': json_ready(page)}


@tool(
    name='get_order',
    title='Get an order',
    description='One order with its details and every line (purchase), by vendor and number.',
    input_schema=schema(ORDER_KEY, required=('vendor', 'order_number')),
    read_only=True,
)
def get_order(args: dict) -> dict:
    return {'order': _order(_get_catalog_service(), args['vendor'], args['order_number'])}


@tool(
    name='edit_order',
    title='Edit an order',
    description=(
        'Correct an order\'s number, date or reference on every line, or its details. '
        'Omitted fields are left alone; null clears order_date or order_reference. '
        'details: keys given are written; bundles, when given, replaces the whole set.'
    ),
    input_schema=schema({
        **ORDER_KEY,
        'new_order_number': string('The order\'s number after the edit.'),
        'order_date': {'type': ['string', 'null'],
                       'description': 'When it was ordered, YYYY-MM-DD; null clears it.'},
        'order_reference': nullable_string('Your own reference; null clears it.'),
        'details': DETAILS_PROPERTY,
    }, required=('vendor', 'order_number')),
    read_only=False,
    idempotent=True,
)
def edit_order(args: dict) -> dict:
    service = _get_catalog_service()
    # A field left out is left alone on every line (KEEP); null clears it.
    current = _service_call(service.get_order, args['vendor'], args['order_number'])
    new_number = args.get('new_order_number') or current['order_number']
    _order_call(
        service.update_order, current['vendor'], current['order_number'], new_number,
        order_date=args.get('order_date', KEEP),
        order_reference=args.get('order_reference', KEEP),
        details=args.get('details'),
    )
    return {'order': _order(service, current['vendor'], new_number)}


@tool(
    name='receive_order',
    title='Receive an order',
    description=(
        'Mark an order (or chosen lines of it) received. Each line may set the product\'s '
        'shelf count (a fresh count, dated now) and move it. Receiving a line clears its '
        'product\'s low/out flag. lines omitted receives every line as ordered. All or '
        'nothing. A line already received is not received or counted twice, and its '
        'quantity and notes are left alone; a count or move given for it still applies.'
    ),
    input_schema=schema({
        **ORDER_KEY,
        'received_date': _date('When it arrived; omitted means now.'),
        'lines': RECEIVE_LINES,
    }, required=('vendor', 'order_number')),
    read_only=False,
)
def receive_order(args: dict) -> dict:
    result = _service_call(
        _get_catalog_service().receive_order, args['vendor'], args['order_number'],
        lines=args.get('lines'), received_date=args.get('received_date'),
    )
    return _receive_result(result)


@tool(
    name='receive_purchases',
    title='Receive purchases',
    description=(
        'Receive purchases from any orders at once (a delivery day\'s boxes), with the same '
        'per-line count and location options as receive_order. All or nothing.'
    ),
    input_schema=schema({
        'received_date': _date('When they arrived; omitted means now.'),
        'lines': RECEIVE_LINES,
    }, required=('lines',)),
    read_only=False,
)
def receive_purchases(args: dict) -> dict:
    result = _service_call(_get_catalog_service().receive_purchase_lines, args['lines'],
                           received_date=args.get('received_date'))
    return _receive_result(result)


# --------------------------------------------------------------------------
# Purchases
# --------------------------------------------------------------------------

@tool(
    name='list_outstanding_purchases',
    title='List outstanding purchases',
    description=(
        'Purchases not yet received, from every order (and none): lines of one order '
        'together, oldest order first.'
    ),
    input_schema=schema({'vendor': string('Only this vendor\'s (ignoring case).'),
                         **PAGING_PROPERTIES}),
    read_only=True,
)
def list_outstanding_purchases(args: dict) -> dict:
    service = _get_catalog_service()
    outstanding = service.find_outstanding_purchases()
    vendor = args.get('vendor')
    if vendor:
        outstanding = [p for p in outstanding if (p.vendor or '').lower() == vendor.lower()]
    page, paging = paginate(outstanding, args.get('limit'), args.get('offset'))
    return {**paging, 'purchases': json_ready(service.get_purchase_lines([p.id for p in page]))}


@tool(
    name='list_purchases',
    title='List a product\'s purchases',
    description='Every purchase of one product (by code or product_id), oldest first.',
    input_schema=schema(PRODUCT_REF_PROPERTIES),
    read_only=True,
)
def list_purchases(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    ids = [p.id for p in service.get_purchase_history(product.id)]
    return {'purchases': json_ready(service.get_purchase_lines(ids))}


# Output names (OrderLine's) to the service's keywords.
_EDIT_RENAMES = {'order_number': 'supplier_order_reference', 'line_number': 'order_line_number'}

_PURCHASE_FIELDS = {
    'vendor_item_id': string('The vendor\'s identifier for the item.'),
    'listing_title': string('The vendor\'s title for the item.'),
    'listing_url': string('The listing\'s address.'),
    'order_date': _date('When it was ordered.'),
    'received_date': _date('When it arrived; omitted means still outstanding.'),
    'order_number': string('The vendor\'s order number.'),
    'order_reference': string('Your own reference for the order.'),
    'notes': string('Notes.'),
}


@tool(
    name='record_purchase',
    title='Record a purchase',
    description=(
        'Record one purchase of a product (by code or product_id), as the product\'s '
        'Record Purchase form does. Give quantity and unit_price, or the pack fields '
        '(packs, pack_size, pack_price) and they are worked out. Use record_order for a '
        'whole order.'
    ),
    input_schema=schema({
        **PRODUCT_REF_PROPERTIES,
        'vendor': string('Who it came from.'),
        **_PURCHASE_FIELDS,
        'quantity': integer('Items brought in.', minimum=1),
        'unit_price': _money('Price of one item.'),
        'packs': integer('Packs bought; blank means one. More than one needs pack_size 2 '
                         'or more.', minimum=1),
        'pack_size': integer('Units in one pack.', minimum=1),
        'pack_price': _money('Paid for one pack; needs pack_size 2 or more.'),
        'line_number': integer('Line number on its order (needs order_number).', minimum=1),
    }, required=('vendor',)),
    read_only=False,
)
def record_purchase(args: dict) -> dict:
    service = _get_catalog_service()
    product = _resolve_product(service, args)
    fields = {k: v for k, v in args.items() if k not in PRODUCT_REF_PROPERTIES}
    for name, renamed in _EDIT_RENAMES.items():
        if name in fields:
            fields[renamed] = fields.pop(name)
    purchase = _order_call(service.record_purchase_with_pack, product.id, **fields)
    return {'purchase': _purchase_line(service, purchase.id)}


def _nullable(prop: dict) -> dict:
    types = prop['type'] if isinstance(prop['type'], list) else [prop['type']]
    return {**prop, 'type': [*types, 'null'] if 'null' not in types else types}


@tool(
    name='edit_purchase',
    title='Edit a purchase',
    description=(
        'Correct one purchase in place. Only the fields given change; "" or null clears '
        'one. Moving it to another order_number keeps it unless that order already uses '
        'its line_number. Editing never changes the product\'s count. Clearing '
        'received_date marks the purchase outstanding but does not take its quantity back '
        'off the count, so receiving it again adds the quantity a second time; to fix a '
        'receipt date, set the new date instead.'
    ),
    input_schema=schema({
        'purchase_id': integer('The purchase to edit.'),
        'vendor': string('Who it came from.'),
        **{name: _nullable(prop) for name, prop in _PURCHASE_FIELDS.items()},
        'received_date': _nullable(_date(
            'When it arrived; omitted leaves it as it is, null or "" marks it outstanding '
            'again (see the warning above about receiving it a second time).'
        )),
        'quantity': {'type': ['integer', 'string', 'null'], 'description': 'Items brought in.'},
        'unit_price': _money('Price of one item.', nullable=True),
        'pack_size': {'type': ['integer', 'string', 'null'], 'description': 'Units in one pack.'},
        'pack_price': _money('Paid for one pack.', nullable=True),
        'line_number': {'type': ['integer', 'string', 'null'],
                        'description': 'Line number on its order.'},
        'bundle_label': nullable_string('The bundle this line was priced in.'),
    }, required=('purchase_id',)),
    read_only=False,
    idempotent=True,
)
def edit_purchase(args: dict) -> dict:
    service = _get_catalog_service()
    fields: dict[str, Any] = {}
    for name, value in args.items():
        if name == 'purchase_id':
            continue
        # The service reads None as "leave it"; a null argument means clear.
        fields[_EDIT_RENAMES.get(name, name)] = '' if value is None else value
    if not fields:
        raise ToolError('No fields to change were given')
    purchase = _order_call(service.update_purchase, args['purchase_id'], **fields)
    if purchase is None:
        raise ToolError(f'Purchase {args["purchase_id"]} not found')
    return {'purchase': _purchase_line(service, args['purchase_id'])}


@tool(
    name='delete_purchase',
    title='Delete a purchase',
    description=(
        'Remove one purchase recorded in error, with its attachments. The product\'s '
        'count is left alone.'
    ),
    input_schema=schema({'purchase_id': integer('The purchase to delete.')},
                        required=('purchase_id',)),
    read_only=False,
    destructive=True,
)
def delete_purchase(args: dict) -> dict:
    deletion: Optional[Any] = _service_call(_get_catalog_service().delete_purchase,
                                            args['purchase_id'])
    if deletion is None:
        raise ToolError(f'Purchase {args["purchase_id"]} not found')
    return {
        'deleted': args['purchase_id'],
        'product_id': deletion.product_id,
        'attachments_deleted': deletion.attachments_deleted,
    }
