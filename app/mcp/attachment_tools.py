"""MCP tools for product and purchase attachments and item photos (072).

Files arrive as URLs (fetched by the server) or as base64 content, and go
through ``add_files`` (app/services/listing_images.py), which the JSON routes
use too: each entry gets its own outcome, and one failure never stops the
others. A call that stored nothing and refused something is a tool error, with
the outcomes in its details, so a total failure cannot read as success.

Author: Jason Antman, 2026.
"""

from functools import partial
from typing import Any, Callable

from app.exceptions import ItemNotFoundError, ValidationError
from app.main.routes import _get_inventory_service
from app.mcp.item_tools import JA_ID, _ja_id
from app.mcp.product_tools import PRODUCT_REF_PROPERTIES, _resolve_product
from app.mcp.tools import ToolError, integer, schema, string, tool
from app.photo_service import PhotoService
from app.product.routes import _get_catalog_service, _get_storage_backend
from app.services.listing_images import add_files
from app.utils.json_ready import attachment_json

OWNER_PROPERTIES = {
    **PRODUCT_REF_PROPERTIES,
    'purchase_id': integer('A purchase (order line), instead of a product.'),
}

FILE_PROPERTIES = {
    'urls': {'type': 'array', 'items': {'type': 'string'},
             'description': 'Addresses of files to fetch (images or PDFs).'},
    'files': {
        'type': 'array',
        'description': 'Files sent inline.',
        'items': schema({
            'filename': string('File name, e.g. datasheet.pdf.'),
            'content_base64': string('The file\'s bytes, base64-encoded.'),
            'content_type': string('MIME type; defaults to the one the filename implies.'),
        }, required=('filename', 'content_base64')),
    },
}


def _owner(args: dict) -> tuple[str, int]:
    """``('product', id)`` or ``('purchase', id)``; exactly one must be named."""
    has_product = args.get('code') is not None or args.get('product_id') is not None
    has_purchase = args.get('purchase_id') is not None
    if has_product == has_purchase:
        raise ToolError('Give a product (code or product_id) or a purchase_id, not both')
    service = _get_catalog_service()
    if has_product:
        return 'product', _resolve_product(service, args).id
    if service.get_purchase(args['purchase_id']) is None:
        raise ToolError(f'Purchase {args["purchase_id"]} not found')
    return 'purchase', args['purchase_id']


def _attachments(photos: PhotoService, owner: str, owner_id: int) -> list[dict]:
    rows = (photos.get_product_attachments(owner_id) if owner == 'product'
            else photos.get_purchase_attachments(owner_id))
    return [attachment_json(row) for row in rows]


def _entries(args: dict) -> list[dict]:
    entries = [{'url': url} for url in args.get('urls', [])] + list(args.get('files', []))
    if not entries:
        raise ToolError('Give at least one entry in urls or files')
    return entries


def _intake(args: dict, store: Callable[..., Any], shape: Callable[[Any], dict],
            key: str) -> list[dict]:
    """Run ``add_files`` and shape each stored row as ``key``; refuse a total failure."""
    results = []
    for outcome in add_files(_entries(args), store):
        stored = outcome.pop('stored', None)
        if stored is not None:
            outcome[key] = shape(stored)
        results.append(outcome)
    outcomes = {r['outcome'] for r in results}
    if 'stored' not in outcomes and 'refused' in outcomes:
        raise ToolError('No files were stored', details={'results': results})
    return results


def photo_json(association: Any) -> dict:
    """An item photo. ``item_photo_id`` is what delete_item_photo takes."""
    photo = association.photo
    return {
        'item_photo_id': association.id,
        'photo_id': association.photo_id,
        'filename': photo.filename if photo else None,
        'content_type': photo.content_type if photo else None,
        'size': photo.file_size if photo else None,
        'display_order': association.display_order,
        'url': f'/api/photos/{association.photo_id}',
        'download_url': f'/api/photos/{association.photo_id}/download',
    }


def _require_item(ja_id: str) -> None:
    if _get_inventory_service().get_canonical_item(ja_id) is None:
        raise ToolError(f'Item {ja_id} not found')


# --------------------------------------------------------------------------
# Product and purchase attachments
# --------------------------------------------------------------------------

@tool(
    name='add_attachments',
    title='Add attachments',
    description=(
        'Attach files (photos, datasheets, receipts) to a product (code or product_id) or '
        'a purchase (purchase_id), from URLs the server fetches and/or base64 content. '
        'Each entry is reported stored, duplicate (the same bytes are already attached) '
        'or refused with the reason; one failure does not stop the others. A new '
        'attachment goes last; reorder_attachments changes which is primary.'
    ),
    input_schema=schema({**OWNER_PROPERTIES, **FILE_PROPERTIES}),
    read_only=False,
)
def add_attachments(args: dict) -> dict:
    owner, owner_id = _owner(args)
    with PhotoService(_get_storage_backend()) as photos:
        upload = (photos.upload_product_attachment_if_new if owner == 'product'
                  else photos.upload_purchase_attachment_if_new)
        results = _intake(args, partial(upload, owner_id), attachment_json, 'attachment')
        return {'results': results, 'attachments': _attachments(photos, owner, owner_id)}


@tool(
    name='list_attachments',
    title='List attachments',
    description='A product\'s or purchase\'s attachments in display order (the first is primary).',
    input_schema=schema(OWNER_PROPERTIES),
    read_only=True,
)
def list_attachments(args: dict) -> dict:
    owner, owner_id = _owner(args)
    with PhotoService(_get_storage_backend()) as photos:
        return {'attachments': _attachments(photos, owner, owner_id)}


@tool(
    name='delete_attachment',
    title='Delete an attachment',
    description='Remove one attachment (its file too, when nothing else uses it).',
    input_schema=schema({'attachment_id': integer('The attachment to remove.')},
                        required=('attachment_id',)),
    read_only=False,
    destructive=True,
)
def delete_attachment(args: dict) -> dict:
    with PhotoService(_get_storage_backend()) as photos:
        if not photos.delete_attachment(args['attachment_id']):
            raise ToolError(f'Attachment {args["attachment_id"]} not found')
    return {'deleted': args['attachment_id']}


@tool(
    name='reorder_attachments',
    title='Reorder attachments',
    description=(
        'Set the display order of a product\'s or purchase\'s attachments. attachment_ids '
        'must name every one of its attachments exactly once; the first becomes primary.'
    ),
    input_schema=schema({
        **OWNER_PROPERTIES,
        'attachment_ids': {'type': 'array', 'minItems': 1, 'items': {'type': 'integer'},
                           'description': 'Every attachment, in the order wanted.'},
    }, required=('attachment_ids',)),
    read_only=False,
    idempotent=True,
)
def reorder_attachments(args: dict) -> dict:
    owner, owner_id = _owner(args)
    with PhotoService(_get_storage_backend()) as photos:
        try:
            rows = photos.reorder_attachments(owner, owner_id, args['attachment_ids'])
        except (ValidationError, ItemNotFoundError) as e:
            raise ToolError(e.message)
        return {'attachments': [attachment_json(row) for row in rows]}


# --------------------------------------------------------------------------
# Item photos
# --------------------------------------------------------------------------

@tool(
    name='add_item_photos',
    title='Add item photos',
    description=(
        'Add photos (or PDFs) to an inventory item, from URLs the server fetches and/or '
        'base64 content. Each entry is reported stored or refused with the reason.'
    ),
    input_schema=schema({'ja_id': JA_ID, **FILE_PROPERTIES}, required=('ja_id',)),
    read_only=False,
)
def add_item_photos(args: dict) -> dict:
    ja_id = _ja_id(args['ja_id'])
    _require_item(ja_id)
    with PhotoService(_get_storage_backend()) as photos:
        results = _intake(args, partial(photos.upload_photo, ja_id), photo_json, 'photo')
        return {'results': results, 'photos': [photo_json(p) for p in photos.get_photos(ja_id)]}


@tool(
    name='list_item_photos',
    title='List item photos',
    description='An inventory item\'s photos in display order.',
    input_schema=schema({'ja_id': JA_ID}, required=('ja_id',)),
    read_only=True,
)
def list_item_photos(args: dict) -> dict:
    ja_id = _ja_id(args['ja_id'])
    _require_item(ja_id)
    with PhotoService(_get_storage_backend()) as photos:
        return {'photos': [photo_json(p) for p in photos.get_photos(ja_id)]}


@tool(
    name='delete_item_photo',
    title='Delete an item photo',
    description=(
        'Remove one photo from an item, by the item_photo_id list_item_photos gives '
        '(the file goes too when no other item uses it).'
    ),
    input_schema=schema({'item_photo_id': integer('The item photo to remove.')},
                        required=('item_photo_id',)),
    read_only=False,
    destructive=True,
)
def delete_item_photo(args: dict) -> dict:
    with PhotoService(_get_storage_backend()) as photos:
        if not photos.delete_photo(args['item_photo_id']):
            raise ToolError(f'Item photo {args["item_photo_id"]} not found')
    return {'deleted': args['item_photo_id']}


@tool(
    name='copy_item_photos',
    title='Copy item photos',
    description=(
        'Copy every photo of one item to one or more others (the files are shared, not '
        'duplicated). Reports each target; the rest still copy when one fails.'
    ),
    input_schema=schema({
        'source_ja_id': JA_ID,
        'target_ja_ids': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'},
                          'description': 'JA IDs to copy the photos to.'},
    }, required=('source_ja_id', 'target_ja_ids')),
    read_only=False,
)
def copy_item_photos(args: dict) -> dict:
    source = _ja_id(args['source_ja_id'])
    details = []
    with PhotoService(_get_storage_backend()) as photos:
        if not photos.get_photos(source):
            raise ToolError(f'Item {source} has no photos to copy')
        for target in (_ja_id(t) for t in args['target_ja_ids']):
            try:
                copied = photos.copy_photos(source, target)
                details.append({'ja_id': target, 'photos_copied': copied, 'success': True})
            except (ValueError, RuntimeError) as e:
                details.append({'ja_id': target, 'photos_copied': 0, 'success': False,
                                'error': str(e)})
    report = {
        'source_ja_id': source,
        'photos_copied': sum(d['photos_copied'] for d in details),
        'items_updated': sum(1 for d in details if d['success']),
        'details': details,
    }
    if report['items_updated'] == 0:
        raise ToolError('No photos were copied', details=report)
    return report
