from flask import render_template, current_app, jsonify, abort, request, flash, redirect, url_for, send_file
from datetime import datetime
from typing import Any
from app.main import bp
from app import csrf, __version__
from app.mariadb_storage import MariaDBStorage
# Using unified InventoryService (MariaDB-based implementation)
from app.mariadb_inventory_service import InventoryService, SearchFilter
# Performance optimizations removed - no longer needed with MariaDB
from app.taxonomy import type_shape_validator
from app.models import ItemType, ItemShape, Dimensions, Thread, ThreadSeries, ThreadHandedness
from app.database import InventoryItem
from app.error_handlers import with_error_handling, ErrorHandler, wants_json
from app.exceptions import ValidationError, StorageError, ItemNotFoundError
from app.logging_config import log_audit_operation, log_audit_batch_operation
from app.utils.handoff import resolve_handoff
from app.utils.batch_move import batch_result, destination, parse_moves
from decimal import Decimal, InvalidOperation
import traceback
from werkzeug.datastructures import MultiDict
from werkzeug.wrappers import Response
from config import Config

def _get_storage_backend():
    """Get the appropriate storage backend for the current app context"""
    # Check if test storage is injected
    if 'STORAGE_BACKEND' in current_app.config:
        return current_app.config['STORAGE_BACKEND']
    
    # Use MariaDB storage (switched from Google Sheets in Milestone 2)
    from app.mariadb_storage import MariaDBStorage
    return MariaDBStorage()

def _item_to_audit_dict(item):
    """Convert InventoryItem object to dictionary for audit logging"""
    if not item:
        return None
    return {
        'ja_id': item.ja_id,
        'item_type': item.item_type if item.item_type else None,  # InventoryItem stores as string
        'shape': item.shape if item.shape else None,  # InventoryItem stores as string
        'material': item.material,
        'dimensions': item.dimensions.to_dict() if item.dimensions else None,
        'thread': item.thread.to_dict() if item.thread else None,
        'location': item.location,
        'sub_location': item.sub_location,
        'purchase_date': item.purchase_date.isoformat() if item.purchase_date else None,
        'purchase_price': str(item.purchase_price) if item.purchase_price else None,
        'purchase_location': item.purchase_location,
        'notes': item.notes,
        'vendor': item.vendor,
        'vendor_part': item.vendor_part,
        'original_material': item.original_material,
        'original_thread': item.original_thread,
        'precision': item.precision,
        'active': item.active,
        'date_added': item.date_added.isoformat() if item.date_added else None,
        'last_modified': item.last_modified.isoformat() if item.last_modified else None
    }

def _detect_item_changes(item_before, item_after):
    """Detect changes between two Item objects for audit logging"""
    if not item_before or not item_after:
        return {}
    
    before_dict = _item_to_audit_dict(item_before)
    after_dict = _item_to_audit_dict(item_after)
    
    changes = {}
    for key, after_value in after_dict.items():
        before_value = before_dict.get(key)
        if before_value != after_value:
            changes[key] = {'before': before_value, 'after': after_value}
    
    return changes

def _get_inventory_service():
    """Get the MariaDB inventory service (only supported backend)"""
    storage = _get_storage_backend()
    
    # All storage now uses MariaDB backend
    return InventoryService(storage)

def _get_photo_info(ja_id):
    """Get photo information for an item"""
    try:
        from app.photo_service import PhotoService
        with PhotoService(_get_storage_backend()) as photo_service:
            photos = photo_service.get_photos(ja_id)
            
            return {
                'count': len(photos),
                'photos': [photo.to_dict() for photo in photos]
            }
    except Exception as e:
        current_app.logger.error(f'Error getting photo info for {ja_id}: {e}')
        return {'count': 0, 'photos': []}

@bp.route('/')
@bp.route('/index')
def index():
    """Home page with application overview"""
    return render_template('index.html', title='Home')

@bp.route('/favicon.ico')
def favicon():
    """The logo, for clients that ask the root path instead of reading <head>"""
    return current_app.send_static_file('img/favicon.ico')

@bp.route('/health')
def health():
    """Health check endpoint for monitoring"""
    return {
        'status': 'healthy',
        'service': 'workshop-inventory-tracking',
        'version': __version__,
    }

@bp.route('/inventory')
def inventory_list():
    """Inventory list view"""
    return render_template('inventory/list.html', title='Inventory', ItemType=ItemType)

def _get_valid_materials():
    """Get list of valid materials from the appropriate storage backend"""
    try:
        storage = _get_storage_backend()

        # All storage now uses MariaDB backend

        # For MariaDB, use the inventory service
        from app.mariadb_inventory_service import InventoryService
        service = InventoryService(storage)
        return service.get_valid_materials()

    except Exception as e:
        current_app.logger.error(f'Failed to load materials taxonomy: {e}')
        # Fallback to some basic materials if database query fails
        return ['Steel', 'Carbon Steel', 'Stainless Steel', 'Aluminum', 'Brass', 'Copper']


def _add_item_with_logging(service, item, operation='add_item', context=None):
    """
    Helper function to add an item and log the operation.

    Args:
        service: InventoryService instance
        item: InventoryItem object to add
        operation: Operation name for audit logging (default: 'add_item')
        context: Optional dict with logging context (e.g., bulk_context, duplicate_context)

    Returns:
        Tuple of (success: bool, ja_id: str, error_message: str or None)
    """
    try:
        result = service.add_item(item)

        if result:
            # AUDIT: Log successful operation
            log_audit_operation(operation, 'success',
                              item_id=item.ja_id,
                              item_after=_item_to_audit_dict(item),
                              form_data=context if context else None)

            return (True, item.ja_id, None)
        else:
            error_msg = 'Service add_item returned False'

            log_audit_operation(operation, 'error',
                              item_id=item.ja_id,
                              error_details=error_msg,
                              form_data=context if context else None)

            return (False, item.ja_id, error_msg)

    except Exception as e:
        error_msg = str(e)
        current_app.logger.error(f'Error adding item {item.ja_id}: {error_msg}')
        log_audit_operation(operation, 'error',
                          item_id=item.ja_id,
                          error_details=error_msg,
                          form_data=context if context else None)
        return (False, item.ja_id, error_msg)


def _missing_dimensions_error(input_data: dict) -> str | None:
    """Name every field this item's type and shape require and it lacks.

    Returns None when nothing is missing, or when the type or shape is not one
    the taxonomy knows — enforcing type/shape compatibility is a separate gap
    and is not this check's business.
    """
    try:
        item_type = ItemType(input_data.get('item_type'))
        shape = ItemShape(input_data.get('shape'))
    except ValueError:
        return None

    missing = type_shape_validator.get_missing_required_fields(
        item_type, shape, input_data)
    if not missing:
        return None

    return (f'Missing required field(s) for {item_type.value}/{shape.value}: '
            f'{", ".join(missing)}')


def _create_single_item(
    service,
    form_data: dict,
    bulk_context: dict | None = None,
) -> tuple[bool, str | None, str | None, str | None]:
    """Parse, persist, and log a single add-item submission.

    Returns ``(success, ja_id, error_message, error_kind)`` where
    ``error_kind`` distinguishes user-input parse failures (the string
    ``'validation_error'``) from backend persistence failures (the
    string ``'error'``). It is ``None`` on success. Callers map
    ``error_kind`` onto an HTTP status — parse failures should surface
    as 400, persistence failures as 500.
    """
    try:
        item = _parse_item_from_form(form_data)
    except (ValueError, InvalidOperation) as e:
        error_msg = str(e)
        current_app.logger.error(f'Validation error parsing item: {error_msg}')
        return (False, form_data.get('ja_id'), error_msg, 'validation_error')
    except Exception as e:
        # Unexpected parse-stage failure (not user input). Treat as a
        # backend error rather than user-facing validation.
        error_msg = str(e)
        current_app.logger.error(f'Unexpected error parsing item: {error_msg}')
        return (False, form_data.get('ja_id'), error_msg, 'error')

    context = None
    if bulk_context:
        context = {
            'bulk_creation': True,
            'bulk_index': bulk_context['index'],
            'bulk_total': bulk_context['total'],
        }

    try:
        success, ja_id, error_msg = _add_item_with_logging(service, item, 'add_item', context)
    except Exception as e:
        error_msg = str(e)
        current_app.logger.error(f'Error persisting item: {error_msg}')
        return (False, form_data.get('ja_id'), error_msg, 'error')

    return (success, ja_id, error_msg, None if success else 'error')


def _process_item_creation(input_data: dict) -> dict[str, Any]:
    """Run validation, parsing, and persistence for an add-item
    submission, including bulk creation when ``quantity_to_create > 1``.
    Audit logging is performed inside.

    Args:
        input_data: form-style dict (string keys/values) such as
            ``request.form.to_dict()``. JSON callers should normalize
            their payload via ``_normalize_json_item_payload`` first.

    Returns:
        dict with keys:
            ``status`` - one of ``'ok'``, ``'partial'``,
                ``'validation_error'``, ``'error'``.
            ``created_ja_ids`` - list of successfully-created JA IDs.
            ``errors`` - list of ``{'index', 'ja_id', 'message'}``
                dicts. Indices are 1-based, matching the natural
                "Nth attempted item" phrasing.
            ``message`` - human-readable summary.
            ``requested_quantity`` - quantity the caller asked for
                (0 if validation failed before that field could be
                parsed).
    """
    log_audit_operation('add_item', 'input',
                        item_id=input_data.get('ja_id'),
                        form_data=input_data)

    def _validation_error(msg: str, requested_quantity: int = 0) -> dict[str, Any]:
        log_audit_operation('add_item', 'error',
                            item_id=input_data.get('ja_id'),
                            error_details=msg)
        return {
            'status': 'validation_error',
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': input_data.get('ja_id'), 'message': msg}],
            'message': msg,
            'requested_quantity': requested_quantity,
        }

    required_fields = ['ja_id', 'item_type', 'shape', 'material', 'location']
    missing_fields = [field for field in required_fields if not input_data.get(field)]
    if missing_fields:
        return _validation_error(f'Missing required fields: {", ".join(missing_fields)}')

    missing_dimensions = _missing_dimensions_error(input_data)
    if missing_dimensions:
        return _validation_error(missing_dimensions)

    material = input_data.get('material', '').strip()
    valid_materials = _get_valid_materials()
    valid_materials_lower = [m.lower() for m in (valid_materials or []) if m]
    if material and valid_materials_lower and material.lower() not in valid_materials_lower:
        return _validation_error(
            f'Material "{material}" is not valid. Please select from materials taxonomy.'
        )

    try:
        quantity_to_create = int(input_data.get('quantity_to_create', '1'))
    except (TypeError, ValueError):
        return _validation_error('Quantity to create must be a valid integer')

    current_app.logger.info(f'Add item: quantity_to_create={quantity_to_create} from input_data')

    if quantity_to_create < 1 or quantity_to_create > 100:
        return _validation_error(
            'Quantity to create must be between 1 and 100',
            requested_quantity=quantity_to_create,
        )

    service = _get_inventory_service()

    if quantity_to_create == 1:
        success, ja_id, error_msg, error_kind = _create_single_item(service, input_data)
        if success:
            return {
                'status': 'ok',
                'created_ja_ids': [ja_id],
                'errors': [],
                'message': 'Item added successfully',
                'requested_quantity': 1,
            }
        # Parse-time failures (invalid dimensions, etc.) are user input
        # validation errors and surface as 400, not 500.
        status = 'validation_error' if error_kind == 'validation_error' else 'error'
        return {
            'status': status,
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': ja_id, 'message': error_msg or 'Failed to add item'}],
            'message': error_msg or 'Failed to add item',
            'requested_quantity': 1,
        }

    current_app.logger.info(
        f'Bulk creation: Creating {quantity_to_create} items starting from {input_data.get("ja_id")}'
    )

    next_number = service.get_max_ja_id_number() + 1

    starting_ja_id = input_data.get('ja_id', '').strip()
    if starting_ja_id and starting_ja_id.startswith('JA'):
        try:
            next_number = max(next_number, int(starting_ja_id[2:]))
        except ValueError:
            pass

    created_ja_ids: list[str] = []
    errors: list[dict[str, Any]] = []
    error_kinds: list[str] = []

    for i in range(quantity_to_create):
        ja_id = f"JA{next_number:06d}"
        next_number += 1
        position = i + 1

        item_input = dict(input_data)
        item_input['ja_id'] = ja_id

        bulk_context = {'index': position, 'total': quantity_to_create}
        success, created_ja_id, error_msg, error_kind = _create_single_item(
            service, item_input, bulk_context
        )

        if success:
            created_ja_ids.append(created_ja_id)
        else:
            current_app.logger.error(
                f'Failed to create item {position}/{quantity_to_create}: {ja_id} - {error_msg}'
            )
            errors.append({'index': position, 'ja_id': ja_id, 'message': error_msg or 'Unknown error'})
            error_kinds.append(error_kind or 'error')

    if len(created_ja_ids) == quantity_to_create:
        first_ja_id = created_ja_ids[0]
        last_ja_id = created_ja_ids[-1]
        current_app.logger.info(
            f'Bulk creation complete: Created {len(created_ja_ids)} items ({first_ja_id} - {last_ja_id})'
        )
        return {
            'status': 'ok',
            'created_ja_ids': created_ja_ids,
            'errors': [],
            'message': f'Successfully created {len(created_ja_ids)} items: {first_ja_id} - {last_ja_id}',
            'requested_quantity': quantity_to_create,
        }

    if created_ja_ids:
        msg = f'Created {len(created_ja_ids)} of {quantity_to_create} items. Some items failed.'
        log_audit_operation('add_item', 'error',
                            error_details=msg,
                            form_data={
                                'bulk_creation': True,
                                'bulk_total': quantity_to_create,
                                'bulk_succeeded': len(created_ja_ids),
                            })
        return {
            'status': 'partial',
            'created_ja_ids': created_ja_ids,
            'errors': errors,
            'message': msg,
            'requested_quantity': quantity_to_create,
        }

    msg = 'Failed to create any items'
    log_audit_operation('add_item', 'error',
                        error_details=msg,
                        form_data={
                            'bulk_creation': True,
                            'bulk_total': quantity_to_create,
                        })
    # If every failure was a parse-time validation problem, surface the
    # whole request as a 400 rather than 500 — bulk requests share input
    # data, so a parse failure on the first item is a request-level
    # validation problem.
    status = 'validation_error' if error_kinds and all(k == 'validation_error' for k in error_kinds) else 'error'
    return {
        'status': status,
        'created_ja_ids': [],
        'errors': errors or [{'index': 0, 'ja_id': None, 'message': msg}],
        'message': msg,
        'requested_quantity': quantity_to_create,
    }


_JSON_ITEM_FIELDS = frozenset({
    'item_type', 'shape', 'material',
    'length', 'width', 'thickness', 'wall_thickness', 'weight',
    'thread_series', 'thread_handedness', 'thread_size',
    'location', 'sub_location',
    'purchase_date', 'purchase_price', 'purchase_location',
    'vendor', 'vendor_part_number', 'notes',
    'active', 'precision',
    'quantity_to_create',
})
# Note: 'ja_id' is intentionally NOT accepted from JSON callers. The
# server always allocates the next free JA ID server-side, removing
# the round-trip a client would otherwise have to make to learn the
# next-free ID and the race that would imply.

_JSON_BOOLEAN_FIELDS = frozenset({'active', 'precision'})


def _normalize_json_item_payload(json_body: Any) -> dict[str, str]:
    """Convert a JSON request body into the form-style dict that
    ``_process_item_creation`` and ``_parse_item_from_form`` expect.

    Native booleans for ``active`` / ``precision`` are mapped to the
    HTML checkbox semantics used by the form parser ("on" when true,
    omitted when false). Numbers are coerced to strings for dimension
    parsing. Unknown top-level keys raise ``ValueError`` so typos
    surface as a 400 instead of being silently ignored. String inputs
    on boolean fields are rejected outright: the form parser only
    treats the literal ``"on"`` as truthy, so accepting unrestricted
    strings here would silently misinterpret values like ``"true"``
    or ``"yes"`` as false. JSON callers must send native booleans.
    """
    if not isinstance(json_body, dict):
        raise ValueError('Request body must be a JSON object')

    unknown = set(json_body.keys()) - _JSON_ITEM_FIELDS
    if unknown:
        raise ValueError(f'Unknown field(s): {", ".join(sorted(unknown))}')

    normalized = {}
    for key, value in json_body.items():
        if value is None:
            continue
        if key in _JSON_BOOLEAN_FIELDS:
            # Reject anything but a JSON boolean. Strings like "true" or
            # "yes" would otherwise be silently interpreted as false by
            # the form parser, which only recognizes the literal "on".
            # ``isinstance(value, bool)`` correctly excludes plain ints
            # (since 1/0 are not bool instances even though bool is an
            # int subclass).
            if isinstance(value, bool):
                if value:
                    normalized[key] = 'on'
                continue
            raise ValueError(
                f'Field "{key}" must be a JSON boolean (true or false)'
            )
        normalized[key] = str(value)

    return normalized


@bp.route('/api/inventory/items', methods=['POST'])
@csrf.exempt
def api_create_items() -> Any:
    """JSON API to create one or more inventory items.

    Returns 200 on full success, 207 on partial success, 400 on
    request-level validation errors, and 500 on unexpected failures.
    The response body always contains ``created_ja_ids`` and
    ``errors`` lists so callers can rely on a consistent shape.
    """
    json_body = request.get_json(silent=True)
    if json_body is None:
        msg = 'Request body must be a JSON object'
        return jsonify({
            'success': False,
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': None, 'message': msg}],
            'error': msg,
        }), 400

    try:
        normalized = _normalize_json_item_payload(json_body)
    except ValueError as e:
        msg = str(e)
        return jsonify({
            'success': False,
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': None, 'message': msg}],
            'error': msg,
        }), 400

    # The server always allocates JA IDs for JSON callers. The shared
    # helper expects ja_id to be present in input_data (it's required
    # by the form path and used by _parse_item_from_form), so we
    # allocate the next free ID and inject it before delegating. For
    # bulk requests, the helper's own loop allocates each per-item ID;
    # the value we set here becomes the floor for that loop, which
    # equals what the loop would have computed itself.
    try:
        service = _get_inventory_service()
        next_number = service.get_max_ja_id_number() + 1
        normalized['ja_id'] = f'JA{next_number:06d}'
    except Exception as e:
        current_app.logger.error(
            f'Failed to allocate JA ID for API request: {e}\n{traceback.format_exc()}'
        )
        return jsonify({
            'success': False,
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': None, 'message': str(e)}],
            'error': f'Failed to allocate JA ID: {str(e)}',
        }), 500

    try:
        result = _process_item_creation(normalized)
    except Exception as e:
        current_app.logger.error(
            f'Unexpected error in API item creation: {e}\n{traceback.format_exc()}'
        )
        return jsonify({
            'success': False,
            'created_ja_ids': [],
            'errors': [{'index': 0, 'ja_id': normalized.get('ja_id'), 'message': str(e)}],
            'error': f'Unexpected error: {str(e)}',
        }), 500

    status_to_code = {
        'ok': 200,
        'partial': 207,
        'validation_error': 400,
        'error': 500,
    }
    http_status = status_to_code[result['status']]

    response = {
        'success': result['status'] == 'ok',
        'created_ja_ids': result['created_ja_ids'],
        'errors': result['errors'],
    }
    if result.get('message'):
        response['message'] = result['message']
    if result['status'] != 'ok':
        response['error'] = result['message']

    return jsonify(response), http_status


@bp.route('/inventory/add', methods=['GET', 'POST'])
def inventory_add():
    """Add new inventory item"""
    if request.method == 'GET':
        # Log add form access for carry forward debugging
        referer = request.headers.get('Referer', 'unknown')
        current_app.logger.info(f'Add form accessed: referer="{referer}" (for carry forward workflow debugging)')
        
        valid_materials = _get_valid_materials()
        return render_template('inventory/add.html', title='Add Item',
                             ItemType=ItemType, ItemShape=ItemShape, ThreadSeries=ThreadSeries,
                             valid_materials=valid_materials,
                             type_shape_requirements=type_shape_validator.requirements_by_name())
    
    # Handle POST request for adding item
    try:
        form_data = request.form.to_dict()

        result = _process_item_creation(form_data)

        if result['status'] == 'validation_error':
            return jsonify({
                'success': False,
                'error': result['message'],
            }), 400

        quantity = result['requested_quantity']

        if quantity > 1:
            if result['status'] == 'ok':
                return jsonify({
                    'success': True,
                    'count': len(result['created_ja_ids']),
                    'ja_ids': result['created_ja_ids'],
                    'message': result['message'],
                }), 200
            if result['status'] == 'partial':
                return jsonify({
                    'success': False,
                    'count': len(result['created_ja_ids']),
                    'ja_ids': result['created_ja_ids'],
                    'error': result['message'],
                }), 500
            return jsonify({
                'success': False,
                'error': result['message'],
            }), 500

        if result['status'] == 'ok':
            ja_id = result['created_ja_ids'][0]
            flash('Item added successfully!', 'success')

            submit_type = request.form.get('submit_type')
            current_app.logger.info(f'Add item workflow: submit_type="{submit_type}" for item {ja_id}')

            if submit_type == 'continue':
                current_app.logger.info(f'Add & Continue: Redirecting to add form after successfully adding item {ja_id}')
                log_audit_operation('add_item', 'continue_workflow', item_id=ja_id)
                return redirect(url_for('main.inventory_add'))
            current_app.logger.info(f'Normal Add: Redirecting to inventory list after adding item {ja_id}')
            return redirect(url_for('main.inventory_list'))

        flash('Failed to add item. Please try again.', 'error')
        return redirect(url_for('main.inventory_add'))

    except ValueError as e:
        # AUDIT: Log validation exception
        log_audit_operation('add_item', 'error', 
                          item_id=form_data.get('ja_id') if 'form_data' in locals() else None, 
                          error_details=f'Validation error: {str(e)}')
        current_app.logger.error(f'Validation error adding item: {e}')
        flash(f'Validation error: {str(e)}', 'error')
        return redirect(url_for('main.inventory_add'))
    except Exception as e:
        # AUDIT: Log general exception
        log_audit_operation('add_item', 'error', 
                          item_id=form_data.get('ja_id') if 'form_data' in locals() else None, 
                          error_details=f'Exception: {str(e)}')
        current_app.logger.error(f'Error adding item: {e}\n{traceback.format_exc()}')
        flash('An error occurred while adding the item. Please try again.', 'error')
        return redirect(url_for('main.inventory_add'))

@bp.route('/inventory/edit/<ja_id>', methods=['GET', 'POST'])
def inventory_edit(ja_id):
    """Edit inventory item"""
    try:
        service = _get_inventory_service()

        # Get the item (active or inactive)
        item = service.get_canonical_item(ja_id)
        if not item:
            flash(f'Item {ja_id} not found.', 'error')
            return redirect(url_for('main.inventory_list'))
        
        if request.method == 'GET':
            # Populate form with existing item data
            valid_materials = _get_valid_materials()
            return render_template('inventory/edit.html', title=f'Edit {ja_id}',
                                 item=item, ItemType=ItemType, ItemShape=ItemShape, ThreadSeries=ThreadSeries,
                                 valid_materials=valid_materials, validation_errors={},
                                 type_shape_requirements=type_shape_validator.requirements_by_name())
        
        # Handle POST request for updating item
        form_data = request.form.to_dict()
        outcome = _edit_item_from_form(ja_id, item, form_data)
        status = outcome['status']

        if status == 'ok':
            flash('Item updated successfully!', 'success')
            return redirect(url_for('main.inventory_list'))

        flash(outcome['message'], 'error')

        if status == 'invalid_material':
            # Create a temporary item with the submitted form data to preserve user input
            temp_item = _parse_item_from_form(form_data)
            temp_item.date_added = item.date_added  # Preserve original dates

            # Re-render the form with validation errors and user input
            valid_materials = _get_valid_materials()
            return render_template('inventory/edit.html', title=f'Edit {ja_id}',
                                 item=temp_item, ItemType=ItemType, ItemShape=ItemShape,
                                 ThreadSeries=ThreadSeries, valid_materials=valid_materials,
                                 validation_errors={'material': outcome['message']},
                                 type_shape_requirements=type_shape_validator.requirements_by_name())

        if status == 'error':
            return redirect(url_for('main.inventory_list'))
        return redirect(url_for('main.inventory_edit', ja_id=ja_id))

    except ValueError as e:
        # AUDIT: Log validation exception
        log_audit_operation('edit_item', 'error', 
                          item_id=ja_id, 
                          error_details=f'Validation error: {str(e)}')
        current_app.logger.error(f'Validation error updating item {ja_id}: {e}')
        flash(f'Validation error: {str(e)}', 'error')
        return redirect(url_for('main.inventory_edit', ja_id=ja_id))
    except Exception as e:
        # AUDIT: Log general exception
        log_audit_operation('edit_item', 'error', 
                          item_id=ja_id, 
                          error_details=f'Exception: {str(e)}')
        current_app.logger.error(f'Error updating item {ja_id}: {e}\n{traceback.format_exc()}')
        flash('An error occurred while updating the item. Please try again.', 'error')
        return redirect(url_for('main.inventory_list'))


def _edit_item_from_form(ja_id: str, item: InventoryItem, form_data: dict) -> dict[str, Any]:
    """Validate an edit submission and write it, with its audit trail.

    The body of the Edit Item page's POST, shared with the MCP ``edit_item``
    tool so both apply the same rules and leave the same audit entries.

    Args:
        ja_id: the JA ID the edit was addressed to (the URL's, on the web).
        item: that item's canonical row as it stood before the edit.
        form_data: the edit form's fields, as ``request.form.to_dict()``.

    Returns:
        ``{'status', 'message', 'item'}``. ``status`` is ``'ok'`` (``item`` is
        the row as persisted), ``'invalid'`` (missing fields or dimensions),
        ``'invalid_material'``, ``'failed'`` (the service refused the write),
        ``'value_error'`` or ``'error'`` (an exception). ``message`` is what
        the Edit page flashes.
    """
    try:
        # AUDIT: Log input phase with original item and form data
        log_audit_operation('edit_item', 'input', 
                          item_id=ja_id, 
                          form_data=form_data,
                          item_before=_item_to_audit_dict(item))
        
        # Validate required fields
        required_fields = ['ja_id', 'item_type', 'shape', 'material', 'location']
        missing_fields = [field for field in required_fields if not form_data.get(field)]
        
        if missing_fields:
            error_msg = f'Missing required fields: {", ".join(missing_fields)}'
            # AUDIT: Log validation error
            log_audit_operation('edit_item', 'error',
                              item_id=ja_id,
                              error_details=error_msg)
            return {'status': 'invalid', 'message': error_msg, 'item': None}

        # The same rule the Add paths apply, so an item one path accepts every
        # path accepts (FR-006, FR-017).
        missing_dimensions = _missing_dimensions_error(form_data)
        if missing_dimensions:
            log_audit_operation('edit_item', 'error',
                              item_id=ja_id,
                              error_details=missing_dimensions)
            return {'status': 'invalid', 'message': missing_dimensions, 'item': None}


        # Validate material is in taxonomy
        material = form_data.get('material', '').strip()
        valid_materials = _get_valid_materials()
        # Defensive: handle case where valid_materials might be None or contain None values
        valid_materials_lower = [m.lower() for m in (valid_materials or []) if m]

        if material and valid_materials_lower and material.lower() not in valid_materials_lower:
            error_msg = f'Material "{material}" is not valid. Please select from materials taxonomy.'
            # AUDIT: Log validation error
            log_audit_operation('edit_item', 'error',
                              item_id=ja_id,
                              error_details=error_msg)
            return {'status': 'invalid_material', 'message': error_msg, 'item': None}
        
        service = _get_inventory_service()

        # Parse form data into updated item
        updated_item = _parse_item_from_form(form_data)
        
        # Preserve the original creation time across an edit. last_modified is
        # not set here -- update_item stamps it on the row it actually writes.
        updated_item.date_added = item.date_added
        result = service.update_item(updated_item)
        
        if result:
            # AUDIT: Log successful edit operation with changes.
            #
            # Read the row back rather than auditing `updated_item`. That object
            # is transient -- it never joins a session -- so `update_item`
            # stamps last_modified on its own DB-loaded row and nothing sets it
            # here. Auditing the transient object reports last_modified as null
            # and a change entry claiming the timestamp was cleared, on every
            # successful edit. Found in review of PR #148.
            #
            # **Canonical, and keyed on the submitted id.** `get_item` is
            # active-only, so an edit that deactivates the item would read back
            # None and fall through to the transient object -- the same bug,
            # conditioned on `active == False`. And `update_item` finds its
            # target by `item.ja_id`, so a submitted id differing from the URL's
            # would have this auditing an untouched row. The GET path above
            # reads the same way, for the same reason.
            persisted_item = service.get_canonical_item(updated_item.ja_id) or updated_item
            changes = _detect_item_changes(item, persisted_item)
            # `item_id` names the row that was written, so it agrees with
            # `item_after`. The JA ID field on the edit form is editable, so a
            # submitted id can differ from the URL's; labelling the record with
            # the URL's id would leave the audit pointing at a row it does not
            # describe. `item_before` stays the row the operator opened, which
            # is what makes `changes` carry the ja_id difference -- the only
            # trail that a different row was written. Review of PR #148.
            log_audit_operation('edit_item', 'success',
                              item_id=persisted_item.ja_id,
                              item_before=_item_to_audit_dict(item),
                              item_after=_item_to_audit_dict(persisted_item),
                              changes=changes)
            return {'status': 'ok', 'message': 'Item updated successfully!',
                    'item': persisted_item, 'changes': changes}
        else:
            # AUDIT: Log failed edit operation
            log_audit_operation('edit_item', 'error', 
                              item_id=ja_id, 
                              error_details='Service update_item returned False')
            return {'status': 'failed', 'message': 'Failed to update item. Please try again.',
                    'item': None}
            
    except ValueError as e:
        # AUDIT: Log validation exception
        log_audit_operation('edit_item', 'error', 
                          item_id=ja_id, 
                          error_details=f'Validation error: {str(e)}')
        current_app.logger.error(f'Validation error updating item {ja_id}: {e}')
        return {'status': 'value_error', 'message': f'Validation error: {str(e)}', 'item': None}
    except Exception as e:
        # AUDIT: Log general exception
        log_audit_operation('edit_item', 'error', 
                          item_id=ja_id, 
                          error_details=f'Exception: {str(e)}')
        current_app.logger.error(f'Error updating item {ja_id}: {e}\n{traceback.format_exc()}')
        return {'status': 'error',
                'message': 'An error occurred while updating the item. Please try again.',
                'item': None, 'detail': str(e)}


def _item_to_form_data(item: InventoryItem) -> dict[str, str]:
    """The Edit Item form's fields as they would be posted for ``item`` unchanged.

    What the edit page pre-fills, in the shape ``_edit_item_from_form`` takes,
    so a caller that changes only some fields can overlay them on this.
    Dimensions are the stored exact decimals; checkboxes are ``'on'`` when set
    and absent when not, as a browser posts them.
    """
    dimensions = item.dimensions
    form_data = {
        'ja_id': item.ja_id,
        'item_type': item.item_type or '',
        'shape': item.shape or '',
        'material': item.material or '',
        'location': item.location or '',
        'sub_location': item.sub_location or '',
        'purchase_date': item.purchase_date.strftime('%Y-%m-%d') if item.purchase_date else '',
        'purchase_price': str(item.purchase_price) if item.purchase_price is not None else '',
        'purchase_location': item.purchase_location or '',
        'vendor': item.vendor or '',
        'vendor_part_number': item.vendor_part or '',
        'notes': item.notes or '',
        'thread_series': item.thread_series or '',
        'thread_handedness': item.thread_handedness or '',
        'thread_size': item.thread_size or '',
    }
    for field in ('length', 'width', 'thickness', 'wall_thickness', 'weight'):
        value = getattr(dimensions, field)
        form_data[field] = str(value) if value is not None else ''
    if item.active:
        form_data['active'] = 'on'
    if item.precision:
        form_data['precision'] = 'on'
    return form_data

@bp.route('/api/items/<ja_id>/duplicate', methods=['POST'])
@csrf.exempt
def duplicate_item(ja_id):
    """Duplicate an inventory item N times with sequential JA IDs"""
    try:
        # Get JSON request data
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        quantity = data.get('quantity', 1)
        save_changes = data.get('save_changes', False)
        updated_fields = data.get('updated_fields', {})

        # Validate quantity
        if not isinstance(quantity, int) or quantity < 1 or quantity > 100:
            return jsonify({'success': False, 'error': 'Quantity must be between 1 and 100'}), 400

        service = _get_inventory_service()

        # Get the source item
        source_item = service.get_item(ja_id)
        if not source_item:
            return jsonify({'success': False, 'error': f'Item {ja_id} not found'}), 404

        # If save_changes is True, update the source item first
        if save_changes and updated_fields:
            updated_fields = _normalize_duplicate_updated_fields(updated_fields)
            for field, value in updated_fields.items():
                if hasattr(source_item, field):
                    setattr(source_item, field, value)
            service.update_item(source_item)
            # Reload the item to get fresh data
            source_item = service.get_item(ja_id)

        # Get next available JA ID via a single SQL aggregate
        next_number = service.get_max_ja_id_number() + 1

        created_ja_ids = []
        photos_copied_per_item = 0  # Track photo count for success message

        # Create N duplicates with sequential JA IDs
        for i in range(quantity):
            new_ja_id = f"JA{next_number:06d}"
            next_number += 1

            # Create duplicate item (copy all fields except JA ID, photos, history)
            from app.database import InventoryItem
            from app.models import Dimensions
            duplicate = InventoryItem()

            # Copy all basic fields
            duplicate.ja_id = new_ja_id
            duplicate.item_type = source_item.item_type
            duplicate.shape = source_item.shape
            duplicate.material = source_item.material

            # Copy dimensions
            if source_item.dimensions:
                duplicate.dimensions = Dimensions(
                    length=source_item.dimensions.length,
                    width=source_item.dimensions.width,
                    thickness=source_item.dimensions.thickness,
                    wall_thickness=source_item.dimensions.wall_thickness,
                    weight=source_item.dimensions.weight
                )

            # Copy thread info
            if source_item.thread:
                # Get the string value from enum if it's an enum, otherwise use as-is
                duplicate.thread_series = source_item.thread.series.value if hasattr(source_item.thread.series, 'value') else source_item.thread.series
                duplicate.thread_handedness = source_item.thread.handedness.value if hasattr(source_item.thread.handedness, 'value') else source_item.thread.handedness
                duplicate.thread_size = source_item.thread.size

            # Copy location
            duplicate.location = source_item.location
            duplicate.sub_location = source_item.sub_location

            # Copy purchase info
            duplicate.purchase_date = source_item.purchase_date
            duplicate.purchase_price = source_item.purchase_price
            duplicate.purchase_location = source_item.purchase_location
            duplicate.vendor = source_item.vendor
            duplicate.vendor_part = source_item.vendor_part

            # Copy notes
            duplicate.notes = source_item.notes

            # Copy original material/thread
            duplicate.original_material = source_item.original_material
            duplicate.original_thread = source_item.original_thread

            # Set precision flag
            duplicate.precision = source_item.precision if hasattr(source_item, 'precision') else False

            # Set as active
            duplicate.active = True

            # Add the duplicate using helper
            duplicate_context = {
                'source_ja_id': ja_id,
                'duplicate_index': i+1,
                'duplicate_total': quantity
            }
            success, created_ja_id, error_msg = _add_item_with_logging(service, duplicate, 'duplicate_item', duplicate_context)

            if success:
                created_ja_ids.append(created_ja_id)

                # Copy photos from source item to duplicate
                try:
                    from app.photo_service import PhotoService
                    with PhotoService(_get_storage_backend()) as photo_service:
                        photo_count = photo_service.copy_photos(ja_id, created_ja_id)
                        if i == 0:  # Store count from first duplicate (all should be same)
                            photos_copied_per_item = photo_count
                        if photo_count > 0:
                            current_app.logger.info(f"Copied {photo_count} photos from {ja_id} to {created_ja_id}")
                            log_audit_operation('copy_photos', 'success',
                                              item_id=created_ja_id,
                                              form_data={'source_ja_id': ja_id, 'photos_copied': photo_count})
                except Exception as photo_error:
                    current_app.logger.warning(f"Failed to copy photos from {ja_id} to {created_ja_id}: {photo_error}")
                    # Don't fail the entire duplication if photo copying fails
            else:
                current_app.logger.error(f'Failed to duplicate item {i+1}/{quantity}: {new_ja_id} - {error_msg}')

        # Return results
        if len(created_ja_ids) == quantity:
            first_id = created_ja_ids[0]
            last_id = created_ja_ids[-1]
            photo_msg = f' {photos_copied_per_item} photos copied to each item.' if photos_copied_per_item > 0 else ''
            return jsonify({
                'success': True,
                'count': len(created_ja_ids),
                'ja_ids': created_ja_ids,
                'message': f'Successfully created {len(created_ja_ids)} duplicate(s): {first_id} - {last_id}.{photo_msg}'
            }), 200
        elif len(created_ja_ids) > 0:
            photo_msg = f' {photos_copied_per_item} photos copied to each successful item.' if photos_copied_per_item > 0 else ''
            return jsonify({
                'success': False,
                'count': len(created_ja_ids),
                'ja_ids': created_ja_ids,
                'error': f'Created {len(created_ja_ids)} of {quantity} duplicates. Some failed.{photo_msg}'
            }), 500
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to create any duplicates'
            }), 500

    except Exception as e:
        current_app.logger.error(f'Error duplicating item {ja_id}: {e}\n{traceback.format_exc()}')
        return jsonify({
            'success': False,
            'error': f'Server error: {str(e)}'
        }), 500

@bp.route('/inventory/view/<ja_id>')
def inventory_view(ja_id):
    """View inventory item details (JSON API for modal)"""
    try:
        service = _get_inventory_service()
        
        item = service.get_item(ja_id)
        if not item:
            return jsonify({'success': False, 'error': f'Item {ja_id} not found.'}), 404

        # Convert item to dictionary for JSON response
        item_dict = item.to_dict()

        # Add thread object for consistency with other API endpoints
        item_dict['thread'] = item.thread.to_dict() if item.thread else None

        # Format dimensions for display
        dimensions = item.dimensions
        formatted_dimensions = {}

        if dimensions.length:
            formatted_dimensions['length'] = f"{dimensions.length}\""
        if dimensions.width:
            formatted_dimensions['width'] = f"{dimensions.width}\""
        if dimensions.thickness:
            formatted_dimensions['thickness'] = f"{dimensions.thickness}\""
        if dimensions.wall_thickness:
            formatted_dimensions['wall_thickness'] = f"{dimensions.wall_thickness}\""
        if dimensions.weight:
            formatted_dimensions['weight'] = f"{dimensions.weight} lbs"

        item_dict['formatted_dimensions'] = formatted_dimensions
        item_dict['display_name'] = item.display_name
        
        return jsonify({'success': True, 'item': item_dict})
        
    except Exception as e:
        current_app.logger.error(f'Error viewing item {ja_id}: {e}\n{traceback.format_exc()}')
        return jsonify({'success': False, 'error': 'An error occurred while loading item details.'}), 500

@bp.route('/inventory/search')
def inventory_search():
    """Advanced search interface"""
    valid_materials = _get_valid_materials()
    return render_template('inventory/search.html', title='Search',
                         ItemType=ItemType, ItemShape=ItemShape, ThreadSeries=ThreadSeries,
                         valid_materials=valid_materials)

@bp.route('/inventory/find-stock')
def inventory_find_stock():
    """Fit search interface -- what on the shelves can yield this part?"""
    valid_materials = _get_valid_materials()
    return render_template('inventory/find-stock.html', title='Find Stock',
                           valid_materials=valid_materials)

@bp.route('/inventory/move', methods=['GET', 'POST'])
def inventory_move():
    """Batch move items interface"""
    if request.method == 'GET':
        handoff = resolve_handoff(request.args.get('ja_id'), _get_inventory_service())
        return render_template('inventory/move.html', title='Move Items',
                               preselected_items=handoff.preselected_items,
                               rejected_items=handoff.rejected_items)

    # Handle POST request would go here (currently handled by API)
    return redirect(url_for('main.inventory_move'))

@bp.route('/inventory/shorten', methods=['GET', 'POST'])
def inventory_shorten():
    """Shorten items interface"""
    if request.method == 'GET':
        # The Shorten page handles one item, and its row action only ever sends
        # one, so a longer list is not an error -- it takes the first accepted.
        handoff = resolve_handoff(request.args.get('ja_id'), _get_inventory_service())
        return render_template('inventory/shorten.html', title='Shorten Items',
                               preselected_ja_id=handoff.first_accepted,
                               rejected_items=handoff.rejected_items)

    return handle_shorten_post(request.form, 'main.inventory_shorten')


def handle_shorten_post(form: MultiDict, return_endpoint: str) -> Response:
    """Shorten an item from a submitted shorten form, then redirect.

    The POST side of ``/inventory/shorten``, shared with handheld Shorten
    (``/h/shorten``, feature 068) so both perform the same validation, audit
    log entries, flashes and shortening operation. Every redirect goes to
    ``return_endpoint``.

    :param form: the submitted form (``request.form``)
    :param return_endpoint: the endpoint to redirect to afterwards
    """
    outcome = _shorten_from_form(form.to_dict())
    flash(outcome['message'], 'success' if outcome['success'] else 'error')
    return redirect(url_for(return_endpoint))


def _shorten_from_form(form_data: dict) -> dict[str, Any]:
    """Validate a shorten submission, shorten the item, and audit it.

    Everything ``handle_shorten_post`` does short of flashing and
    redirecting, shared with the MCP ``shorten_item`` tool so every path
    performs the same validation, audit log entries and shortening operation.

    Args:
        form_data: the Shorten form's fields (``source_ja_id``,
            ``new_length``, ``confirm_operation``, optional ``cut_date`` and
            ``shortening_notes``).

    Returns:
        ``{'success', 'message', 'error', 'result'}``: ``message`` is what the
        Shorten page flashes, ``error`` the failure's own text (None on
        success), and ``result`` the shortening operation's result when it ran.
    """
    try:
        # AUDIT: Log shorten operation input
        log_audit_operation('shorten_item', 'input',
                          item_id=form_data.get('source_ja_id'),
                          form_data=form_data)
        
        # Validate required fields
        required_fields = ['source_ja_id', 'new_length', 'confirm_operation']
        missing_fields = [field for field in required_fields if not form_data.get(field)]
        
        if missing_fields:
            error_msg = f'Missing required fields: {", ".join(missing_fields)}'
            # AUDIT: Log validation error
            log_audit_operation('shorten_item', 'error',
                              item_id=form_data.get('source_ja_id'),
                              error_details=error_msg)
            return {'success': False, 'message': error_msg, 'error': error_msg, 'result': None}
        
        if form_data.get('confirm_operation') != 'on':
            error_msg = 'You must confirm the shortening operation'
            # AUDIT: Log validation error
            log_audit_operation('shorten_item', 'error',
                              item_id=form_data.get('source_ja_id'),
                              error_details=error_msg)
            return {'success': False, 'message': error_msg, 'error': error_msg, 'result': None}
        
        # Execute shortening operation
        result = _execute_shortening_operation(form_data)
        
        if result['success']:
            original_length = result.get('original_length')
            new_length = result.get('new_length')
            ja_id = result.get('ja_id')
            
            # AUDIT: Log successful shortening operation
            changes = {
                'length': {'before': original_length, 'after': new_length},
                'operation_type': 'shorten',
                'notes': form_data.get('shortening_notes', ''),
                'cut_date': form_data.get('cut_date', '')
            }
            log_audit_operation('shorten_item', 'success',
                              item_id=ja_id or form_data.get('source_ja_id'),
                              changes=changes)
            
            if original_length and new_length:
                message = f"Item {ja_id} successfully shortened from {original_length}\" to {new_length}\"! History preserved."
            else:
                message = f"Item {ja_id} successfully shortened! History preserved."
            return {'success': True, 'message': message, 'error': None, 'result': result}
        else:
            # AUDIT: Log failed shortening operation
            log_audit_operation('shorten_item', 'error',
                              item_id=form_data.get('source_ja_id'),
                              error_details=f"Shortening operation failed: {result['error']}")
            return {'success': False, 'message': f"Shortening failed: {result['error']}",
                    'error': result['error'], 'result': result}
            
    except Exception as e:
        # AUDIT: Log shortening operation exception
        log_audit_operation('shorten_item', 'error',
                          item_id=form_data.get('source_ja_id'),
                          error_details=f'Exception during shortening: {str(e)}')
        current_app.logger.error(f'Error in shortening operation: {e}\n{traceback.format_exc()}')
        return {'success': False,
                'message': 'An error occurred during the shortening operation. Please try again.',
                'error': str(e), 'result': None}

# API Routes

@bp.route('/api/stats')
def api_stats():
    """API endpoint for dashboard statistics"""
    try:
        from app.mariadb_inventory_service import InventoryService
        
        # Get inventory service
        service = _get_inventory_service()
        
        # For MariaDB service, get counts directly from database to include inactive items
        if isinstance(service, InventoryService):
            from app.database import InventoryItem
            from sqlalchemy import func
            
            session = service.Session()
            try:
                # Get total count (active + inactive)
                total_items = session.query(func.count(InventoryItem.id)).scalar()
                
                # Get active count only
                active_items = session.query(func.count(InventoryItem.id)).filter(
                    InventoryItem.active == True
                ).scalar()
            finally:
                session.close()
        else:
            # Fallback for other service types (e.g., tests)
            items = service.get_all_items()
            total_items = len(items)
            active_items = len([item for item in items if item.active])
        
        return jsonify({
            'success': True,
            'data': {
                'total_items': total_items,
                'active_items': active_items,
                'last_updated': datetime.now().isoformat()
            }
        })
        
    except Exception as e:
        current_app.logger.error(f'Error getting dashboard stats: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to load dashboard statistics'
        }), 500

@bp.route('/api/items/<ja_id>/exists')
def check_ja_id_exists(ja_id):
    """Check if a JA ID already exists"""
    try:
        service = _get_inventory_service()
        
        item = service.get_item(ja_id)
        exists = item is not None
        
        return jsonify({
            'success': True,
            'exists': exists,
            'ja_id': ja_id
        })
        
    except Exception as e:
        current_app.logger.error(f'Error checking JA ID {ja_id}: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to check JA ID'
        }), 500

@bp.route('/api/materials/suggestions')
def material_suggestions():
    """Get material suggestions from MariaDB taxonomy"""
    query = request.args.get('q', '').strip()
    limit = request.args.get('limit', '10')
    
    try:
        limit = int(limit)
        limit = min(max(limit, 1), 20)  # Clamp between 1 and 20
    except (ValueError, TypeError):
        limit = 10
    
    try:
        # Get all valid materials using the appropriate storage backend
        all_materials = _get_valid_materials()
        
        if not query:
            # Return first N materials if no query
            return jsonify(all_materials[:limit])
        
        # Filter materials based on query (case insensitive)
        query_lower = query.lower()
        suggestions = []
        
        # Exact matches first
        for material in all_materials:
            if material.lower() == query_lower:
                suggestions.insert(0, material)
                break
        
        # Starts with matches
        for material in all_materials:
            if (material.lower().startswith(query_lower) and 
                material not in suggestions):
                suggestions.append(material)
        
        # Contains matches
        for material in all_materials:
            if (query_lower in material.lower() and 
                material not in suggestions):
                suggestions.append(material)
        
        # Return limited results
        return jsonify(suggestions[:limit])
        
    except Exception as e:
        current_app.logger.error(f'Error getting material suggestions for "{query}": {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to get material suggestions'
        }), 500


@bp.route('/api/inventory/field-suggestions/<field>')
def inventory_field_suggestions(field):
    """Return distinct existing values for a whitelisted field.

    Used by the metal stock Add/Edit Item forms and by the product
    catalog's forms to autocomplete free-form fields (Thread Size,
    Purchase Location, Vendor, Location, Sub-Location).

    The ``inventory`` segment in the path is historical rather than
    descriptive -- location and vendor values come from both halves of
    the application. Renaming it would touch a route, two templates, a
    JS file and its e2e tests for no user-visible gain.
    """
    query = request.args.get('q', '').strip()
    limit_raw = request.args.get('limit', '10')
    location = request.args.get('location', '').strip() or None

    try:
        limit = int(limit_raw)
    except (ValueError, TypeError):
        limit = 10
    limit = min(max(limit, 1), 50)

    try:
        from app.services.vocabulary import VocabularyService

        service = VocabularyService(_get_storage_backend())
        suggestions = service.suggest(
            field,
            query=query or None,
            limit=limit,
            location=location,
        )
    except ValueError as e:
        return jsonify({
            'success': False,
            'error': str(e),
        }), 400
    except Exception as e:
        current_app.logger.error(
            f'Error getting field suggestions for "{field}": {e}'
        )
        return jsonify({
            'success': False,
            'error': 'Failed to get field suggestions',
        }), 500

    return jsonify({
        'success': True,
        'field': field,
        'suggestions': suggestions,
    })


@bp.route('/api/taxonomy')
def api_taxonomy():
    """Return the full hierarchical materials taxonomy.

    Reuses the canonical tree builder
    (``MariaDBMaterialsAdminService.get_taxonomy_overview``) that powers
    the admin interface, so callers get the same nested structure:
    categories -> ``children`` (families) -> ``children`` (materials),
    each node carrying ``id``, ``name``, ``level``, ``active``,
    ``notes``, ``sort_order`` (plus ``parent`` on families/materials and
    ``aliases`` on materials).

    Query parameters:
      * ``include_inactive`` (``true``/``false``, default ``false``):
        when true, inactive taxonomy entries are included.
    """
    try:
        from app.mariadb_materials_admin_service import MariaDBMaterialsAdminService

        include_inactive = request.args.get('include_inactive', 'false').lower() == 'true'

        admin_service = MariaDBMaterialsAdminService(_get_storage_backend())
        taxonomy = admin_service.get_taxonomy_overview(include_inactive=include_inactive)

        return jsonify({
            'success': True,
            'taxonomy': taxonomy,
        })

    except Exception as e:
        current_app.logger.error(
            f'Error getting materials taxonomy: {e}\n{traceback.format_exc()}'
        )
        return jsonify({
            'success': False,
            'error': 'Failed to get materials taxonomy'
        }), 500


@bp.route('/api/materials/hierarchy')
def materials_hierarchy():
    """Get hierarchical materials taxonomy.

    Powers the material-selector autocomplete UI
    (``app/static/js/material-selector.js``); its response shape is
    tailored to that frontend. Programmatic clients should prefer the
    general-purpose ``GET /api/taxonomy`` endpoint instead.
    """
    try:
        from app.database import MaterialTaxonomy
        from app.mariadb_storage import MariaDBStorage
        from sqlalchemy.orm import sessionmaker
        
        # Use injected storage backend if available (for testing), otherwise create new one
        if current_app.config.get('STORAGE_BACKEND'):
            storage = current_app.config['STORAGE_BACKEND']
            engine = storage.engine
        else:
            # Create MariaDB storage and session directly
            storage = MariaDBStorage()
            storage.connect()
            engine = storage.engine
            
        Session = sessionmaker(bind=engine)
        session = Session()
        
        # Get all active materials ordered by level and sort order
        all_materials = session.query(MaterialTaxonomy).filter(
            MaterialTaxonomy.active == True
        ).order_by(MaterialTaxonomy.level, MaterialTaxonomy.sort_order, MaterialTaxonomy.name).all()
        
        # Group materials by level
        categories = [m for m in all_materials if m.level == 1]
        families = [m for m in all_materials if m.level == 2]  
        materials = [m for m in all_materials if m.level == 3]
        
        # Build hierarchical structure
        hierarchy = []
        
        for category in categories:
            category_families = [f for f in families if f.parent == category.name]
            category_data = {
                'name': category.name,
                'level': category.level,
                'notes': category.notes,
                'families': []
            }
            
            for family in category_families:
                family_materials = [m for m in materials if m.parent == family.name]
                family_data = {
                    'name': family.name,
                    'level': family.level,
                    'parent': family.parent,
                    'notes': family.notes,
                    'materials': [{'name': m.name, 'level': m.level, 'parent': m.parent, 'aliases': m.aliases, 'notes': m.notes} for m in family_materials]
                }
                category_data['families'].append(family_data)
            
            hierarchy.append(category_data)
        
        session.close()
        
        return jsonify({
            'success': True,
            'hierarchy': hierarchy,
            'summary': {
                'categories': len(categories),
                'total_families': sum(len(cat['families']) for cat in hierarchy),
                'total_materials': sum(sum(len(fam['materials']) for fam in cat['families']) for cat in hierarchy)
            }
        })
        
    except Exception as e:
        current_app.logger.error(f'Error getting materials hierarchy: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to get materials hierarchy'
        }), 500


@bp.route('/api/validate/type-shape', methods=['POST'])
@csrf.exempt
def validate_type_shape():
    """Validate type-shape combination and return required dimensions"""
    try:
        data = request.get_json() or {}
        item_type_str = data.get('item_type', '').upper()
        shape_str = data.get('shape', '').upper()
        
        if not item_type_str or not shape_str:
            return jsonify({
                'success': False,
                'error': 'item_type and shape are required'
            }), 400
        
        try:
            item_type = ItemType[item_type_str]
            shape = ItemShape[shape_str]
        except KeyError:
            return jsonify({
                'success': False,
                'error': 'Invalid item_type or shape'
            }), 400
        
        is_valid, errors = type_shape_validator.validate_type_shape_combination(item_type, shape)
        
        if is_valid:
            required_dims = type_shape_validator.get_required_dimensions(item_type, shape)
            optional_dims = type_shape_validator.get_optional_dimensions(item_type, shape)
            
            return jsonify({
                'success': True,
                'valid': True,
                'required_dimensions': required_dims,
                'optional_dimensions': optional_dims
            })
        else:
            return jsonify({
                'success': True,
                'valid': False,
                'errors': errors
            })
            
    except Exception as e:
        current_app.logger.error(f'Error validating type-shape: {e}')
        return jsonify({
            'success': False,
            'error': 'Validation failed'
        }), 500

@bp.route('/api/items/<ja_id>')
def get_item_details(ja_id):
    """Get detailed information about an item"""
    try:
        service = _get_inventory_service()
        
        item = service.get_item(ja_id)
        
        if not item:
            return jsonify({
                'success': False,
                'error': 'Item not found'
            }), 404
        
        # Get photo information
        photo_info = _get_photo_info(ja_id)
        
        return jsonify({
            'success': True,
            'item': {
                'ja_id': item.ja_id,
                'display_name': item.display_name,
                'item_type': item.item_type,  # InventoryItem stores as string
                'shape': item.shape,  # InventoryItem stores as string
                'material': item.material,
                'location': item.location,
                'sub_location': item.sub_location,
                'active': item.active,
                'precision': item.precision,
                'dimensions': item.dimensions.to_dict() if item.dimensions else None,
                'photos': photo_info
            }
        })
        
    except Exception as e:
        current_app.logger.error(f'Error getting item details for {ja_id}: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to get item details'
        }), 500

@bp.route('/api/items/<ja_id>/history')
def get_item_history(ja_id):
    """Get historical versions of an item (for multi-row JA IDs)"""
    try:
        service = _get_inventory_service()
        
        # Check if MariaDB service to use history functionality
        if hasattr(service, 'get_item_history'):
            items = service.get_item_history(ja_id)
        else:
            # Fallback for non-MariaDB storage
            item = service.get_item(ja_id)
            items = [item] if item else []
        
        if not items:
            return jsonify({
                'success': False,
                'error': 'No items found for this JA ID'
            }), 404
        
        history_data = []
        for item in items:
            history_data.append({
                'ja_id': item.ja_id,
                'active': item.active,
                'display_name': item.display_name,
                'item_type': item.item_type if item.item_type else None,  # InventoryItem stores as string
                'shape': item.shape if item.shape else None,  # InventoryItem stores as string
                'material': item.material,
                'location': item.location or '',
                'sub_location': item.sub_location or '',
                'dimensions': item.dimensions.to_dict() if item.dimensions else None,
                'date_added': item.date_added.isoformat() if item.date_added else None,
                'last_modified': item.last_modified.isoformat() if item.last_modified else None,
                'notes': item.notes or ''
            })
        
        return jsonify({
            'success': True,
            'ja_id': ja_id,
            'total_items': len(items),
            'active_item_count': sum(1 for item in items if item.active),
            'history': history_data
        })
        
    except Exception as e:
        current_app.logger.error(f'Error getting item history for {ja_id}: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to get item history'
        }), 500

def _move_items(moves: list) -> dict[str, Any]:
    """Move each item in ``moves``, auditing every move and the batch.

    The body of ``POST /api/inventory/batch-move`` after its request is
    parsed, shared with the MCP ``move_items`` tool. Each move is
    ``{'ja_id', 'new_location', 'new_sub_location'}``; one failed move never
    stops the rest.

    Returns:
        The ``batch_result`` response body.
    """
    # AUDIT: Log batch move input phase
    log_audit_batch_operation('batch_move_items', 'input', 
                            batch_data={
                                'move_count': len(moves),
                                'moves': moves
                            })
    
    service = _get_inventory_service()
    
    successful_moves = 0
    failed_moves = []
    
    for move in moves:
        ja_id = move.get('ja_id')
        new_location = move.get('new_location')
        new_sub_location = move.get('new_sub_location')

        if not ja_id or not new_location:
            failed_moves.append({
                'ja_id': ja_id,
                'error': 'Missing JA ID or location'
            })
            continue

        try:
            # Get the current item
            item = service.get_item(ja_id)
            if not item:
                failed_moves.append({
                    'ja_id': ja_id,
                    'error': 'Item not found'
                })
                continue

            # Store old values for audit logging
            old_location = item.location
            old_sub_location = item.sub_location

            # Moving always replaces the sub-location; one not given clears it.
            item.location, item.sub_location = destination(new_location, new_sub_location)

            # AUDIT: Log individual move operation input
            log_audit_operation('move_item', 'input',
                              item_id=ja_id,
                              form_data={
                                  'ja_id': ja_id,
                                  'new_location': new_location,
                                  'new_sub_location': new_sub_location,
                                  'old_location': old_location,
                                  'old_sub_location': old_sub_location
                              },
                              item_before=_item_to_audit_dict(item))

            # Save the updated item
            if service.update_item(item):
                successful_moves += 1
                # AUDIT: Log successful individual move with location and sub-location changes
                changes = {
                    'location': {'before': old_location, 'after': new_location}
                }
                # Only log sub_location change if it actually changed
                if old_sub_location != item.sub_location:
                    changes['sub_location'] = {'before': old_sub_location, 'after': item.sub_location}

                log_audit_operation('move_item', 'success',
                                  item_id=ja_id,
                                  changes=changes)

                # Build log message
                log_msg = f'Moved {ja_id} from "{old_location}" to "{new_location}"'
                if old_sub_location != item.sub_location:
                    log_msg += f' (sub-location: "{old_sub_location}" -> "{item.sub_location}")'
                current_app.logger.info(log_msg)
            else:
                # AUDIT: Log failed individual move
                log_audit_operation('move_item', 'error',
                                  item_id=ja_id,
                                  error_details='Service update_item returned False')
                failed_moves.append({
                    'ja_id': ja_id,
                    'error': 'Failed to update item'
                })
                
        except Exception as e:
            # AUDIT: Log individual move exception
            import traceback
            tb_str = traceback.format_exc()
            exc_info = traceback.extract_tb(e.__traceback__)[-1] if e.__traceback__ else None
            if exc_info:
                error_details = f'Exception during move: {type(e).__name__}: {str(e)} at {exc_info.filename}:{exc_info.lineno} in {exc_info.name}(). Traceback: {tb_str}'
            else:
                error_details = f'Exception during move: {type(e).__name__}: {str(e)}. Traceback: {tb_str}'
            log_audit_operation('move_item', 'error',
                              item_id=ja_id,
                              error_details=error_details)
            current_app.logger.error(f'Error moving item {ja_id}: {error_details}')
            failed_moves.append({
                'ja_id': ja_id,
                'error': str(e)
            })
    
    response_data = batch_result(successful_moves, len(moves), failed_moves)

    # AUDIT: Log batch move completion with results
    batch_results = {
        'successful_count': successful_moves,
        'failed_count': len(failed_moves),
        'total_count': len(moves),
        'failed_items': [fm['ja_id'] for fm in failed_moves],
        'overall_success': len(failed_moves) == 0
    }
    log_audit_batch_operation('batch_move_items', 'success', 
                            results=batch_results)

    return response_data


@bp.route('/api/inventory/batch-move', methods=['POST'])
@csrf.exempt
def batch_move_items():
    """Execute batch move of inventory items"""
    try:
        try:
            moves = parse_moves(request.get_json())
        except ValueError as e:
            error_msg = str(e)
            # AUDIT: Log input validation error for batch move
            log_audit_batch_operation('batch_move_items', 'error', 
                                    error_details=error_msg)
            return jsonify({
                'success': False,
                'error': error_msg
            }), 400
        
        return jsonify(_move_items(moves))
        
    except Exception as e:
        # AUDIT: Log batch move exception
        import traceback
        tb_str = traceback.format_exc()
        exc_info = traceback.extract_tb(e.__traceback__)[-1] if e.__traceback__ else None
        if exc_info:
            error_details = f'Exception during move: {type(e).__name__}: {str(e)} at {exc_info.filename}:{exc_info.lineno} in {exc_info.name}(). Traceback: {tb_str}'
        else:
            error_details = f'Exception during move: {type(e).__name__}: {str(e)}. Traceback: {tb_str}'
        log_audit_batch_operation('batch_move_items', 'error',
                                error_details=f'Batch move exception: {error_details}')
        current_app.logger.error(f'Batch move error: {error_details}\n{traceback.format_exc()}')
        return jsonify({
            'success': False,
            'error': 'Batch move operation failed'
        }), 500

@bp.route('/api/inventory/next-ja-id')
def get_next_ja_id():
    """Get the next available JA ID"""
    try:
        service = _get_inventory_service()
        next_number = service.get_max_ja_id_number() + 1
        next_id = f"JA{next_number:06d}"

        return jsonify({
            'success': True,
            'next_ja_id': next_id
        })
        
    except Exception as e:
        current_app.logger.error(f'Error generating next JA ID: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to generate next JA ID'
        }), 500

@bp.route('/api/thread-series-lookup', methods=['GET'])
def thread_series_lookup():
    """Look up the thread series for a given thread size"""
    try:
        from app.models import lookup_thread_series

        thread_size = request.args.get('thread_size', '').strip()

        if not thread_size:
            return jsonify({
                'success': False,
                'error': 'thread_size parameter is required'
            }), 400

        # Look up the series
        series = lookup_thread_series(thread_size)

        if series:
            return jsonify({
                'success': True,
                'thread_size': thread_size,
                'series': series
            })
        else:
            return jsonify({
                'success': True,
                'thread_size': thread_size,
                'series': None
            })

    except Exception as e:
        current_app.logger.error(f'Error looking up thread series for "{thread_size}": {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to lookup thread series'
        }), 500

def _print_item_label(ja_id: str, label_type: str, label_count: Any = 1) -> dict[str, Any]:
    """Validate a label request for a JA ID and print it.

    Shared by ``POST /api/labels/print`` and the MCP ``print_item_labels``
    tool.

    Returns:
        The success body of ``POST /api/labels/print``.

    Raises:
        ValueError: when the request is invalid; the message is the 400's.
        Exception: whatever the printer raises.
    """
    from app.services.label_printer import print_label_for_ja_id, get_available_label_types

    if not ja_id:
        raise ValueError('ja_id is required')

    if not label_type:
        raise ValueError('label_type is required')

    # Validate JA ID format
    if not (ja_id.startswith('JA') and len(ja_id) == 8 and ja_id[2:].isdigit()):
        raise ValueError('Invalid JA ID format. Expected format: JA######')

    # Validate label type
    available_types = get_available_label_types()
    if label_type not in available_types:
        raise ValueError(f'Invalid label type. Available types: {available_types}')

    # Validate label count. Absent means 1, which is what lets callers that
    # do not send a count keep working unchanged.
    # bool is a subclass of int, so True would otherwise pass as 1.
    if isinstance(label_count, bool) or not isinstance(label_count, int):
        raise ValueError('label_count must be a whole number')
    if label_count < 1 or label_count > 99:
        raise ValueError('label_count must be between 1 and 99')

    # Print the label
    print_label_for_ja_id(ja_id, label_type, label_count)

    current_app.logger.info(
        f'Successfully printed {label_count} {label_type} label(s) for {ja_id}'
    )

    if label_count == 1:
        message = f'Label printed successfully for {ja_id}'
    else:
        message = f'{label_count} labels printed successfully for {ja_id}'

    return {
        'success': True,
        'message': message,
        'ja_id': ja_id,
        'label_type': label_type,
        'label_count': label_count
    }


@bp.route('/api/labels/print', methods=['POST'])
@csrf.exempt
def print_label():
    """Print a barcode label for a JA ID"""
    try:
        data = request.get_json() or {}
        ja_id = data.get('ja_id', '').strip()
        label_type = data.get('label_type', '').strip()

        return jsonify(_print_item_label(ja_id, label_type, data.get('label_count', 1)))

    except ValueError as e:
        current_app.logger.warning(f'Validation error printing label: {e}')
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400
        
    except Exception as e:
        current_app.logger.error(f'Error printing label: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to print label'
        }), 500

@bp.route('/api/labels/types')
def get_label_types():
    """Get available label types for the UI"""
    try:
        from app.services.label_printer import get_available_label_types
        
        available_types = get_available_label_types()
        
        return jsonify({
            'success': True,
            'label_types': available_types
        })
        
    except Exception as e:
        current_app.logger.error(f'Error getting label types: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to get label types'
        }), 500

@bp.route('/api/inventory/list')
def api_inventory_list():
    """Get inventory list data for the frontend"""
    try:
        service = _get_inventory_service()

        # Get status filter from query parameter (default: all)
        # The frontend will handle filtering based on the dropdown selection
        status = request.args.get('status', 'all')

        # Build filter dict based on status
        filters = {}
        if status == 'active':
            filters['active'] = True
        elif status == 'inactive':
            filters['active'] = False
        elif status == 'all':
            filters['active'] = ''  # Empty string means show all items
        else:
            # Invalid status value, default to all items
            filters['active'] = ''

        # Get items using search_active_items which handles the active filter
        items = service.search_active_items(filters)
        
        # Get photo counts for all items efficiently
        from app.photo_service import PhotoService
        with PhotoService(_get_storage_backend()) as photo_service:
            ja_ids = [item.ja_id for item in items]
            photo_counts = photo_service.get_photo_counts_bulk(ja_ids)
        
        # Convert to JSON-serializable format
        items_data = []
        for item in items:
            item_data = {
                'ja_id': item.ja_id,
                'display_name': item.display_name,
                'item_type': item.item_type,  # InventoryItem stores as string
                'shape': item.shape,  # InventoryItem stores as string
                'material': item.material,
                'dimensions': item.dimensions.to_dict() if item.dimensions else None,
                'thread': item.thread.to_dict() if item.thread else None,
                'location': item.location,
                'sub_location': item.sub_location,
                'purchase_date': item.purchase_date.isoformat() if item.purchase_date else None,
                'purchase_price': str(item.purchase_price) if item.purchase_price else None,
                'purchase_location': item.purchase_location,
                'vendor': item.vendor,
                'vendor_part_number': item.vendor_part,  # InventoryItem field name
                'notes': item.notes,
                'active': item.active,
                'precision': item.precision,  # Add precision field to API response
                'parent_ja_id': None,  # InventoryItem doesn't have parent/child relationships
                'child_ja_ids': [],  # InventoryItem doesn't have parent/child relationships
                'date_added': item.date_added.isoformat() if item.date_added else None,
                'last_modified': item.last_modified.isoformat() if item.last_modified else None,
                'photo_count': photo_counts.get(item.ja_id, 0)
            }
            items_data.append(item_data)
        
        return jsonify({
            'success': True,
            'items': items_data,
            'total_count': len(items_data)
        })
        
    except Exception as e:
        current_app.logger.error(f'Error loading inventory list: {e}')
        return jsonify({
            'success': False,
            'error': 'Failed to load inventory list',
            'items': []
        }), 500

@bp.route('/api/inventory/<ja_id>/status', methods=['PATCH'])
@csrf.exempt
def api_toggle_item_status(ja_id):
    """Toggle item active/inactive status"""
    try:
        data = request.get_json() or {}

        if 'active' not in data:
            return jsonify({
                'success': False,
                'message': 'Missing "active" field in request'
            }), 400

        active = data['active']
        if not isinstance(active, bool):
            return jsonify({
                'success': False,
                'message': '"active" must be a boolean'
            }), 400

        service = _get_inventory_service()
        try:
            item = service.set_item_active(ja_id, active)
        except StorageError:
            return jsonify({
                'success': False,
                'message': f'Failed to update item {ja_id}'
            }), 500

        if item is None:
            return jsonify({
                'success': False,
                'message': f'Item {ja_id} not found'
            }), 404

        action = 'activated' if active else 'deactivated'
        return jsonify({
            'success': True,
            'message': f'Item {ja_id} {action} successfully',
            'active': active
        })

    except Exception as e:
        current_app.logger.error(f'Error toggling item status for {ja_id}: {e}')
        return jsonify({
            'success': False,
            'message': 'Internal server error'
        }), 500

class SearchFilterError(ValueError):
    """A search request the filter cannot be built from; the message is the 400's."""


def _build_search_filter(service: InventoryService, data: dict) -> SearchFilter:
    """Build the SearchFilter an advanced search request describes.

    Shared by ``POST /api/inventory/search`` and the MCP ``search_items`` tool,
    so both apply the same filters to the same keys.

    Raises:
        SearchFilterError: for the requests the search endpoint answers with a
            400; the message is the one that response carries.
    """
    # Build search filter from request data
    search_filter = SearchFilter()

    # Basic identification filters
    if data.get('ja_id'):
        search_filter.add_exact_match('ja_id', data['ja_id'].upper())

    if data.get('location'):
        search_filter.add_text_search('location', data['location'])

    if data.get('notes'):
        search_filter.add_text_search('notes', data['notes'])

    # Type and shape filters
    if data.get('item_type'):
        try:
            item_type = ItemType(data['item_type'])
            search_filter.add_exact_match('item_type', item_type)
        except KeyError:
            raise SearchFilterError(f'Invalid item type: {data["item_type"]}')

    if data.get('shape'):
        try:
            shape = ItemShape(data['shape'])
            search_filter.add_exact_match('shape', shape)
        except KeyError:
            raise SearchFilterError(f'Invalid shape: {data["shape"]}')

    # Active/inactive filter
    if 'active' in data:
        if data['active'] == '':
            # Empty string means show all items - add empty string to filters
            search_filter.add_exact_match('active', '')
        elif data['active'] is not None:
            if isinstance(data['active'], bool):
                search_filter.add_exact_match('active', data['active'])
            elif isinstance(data['active'], str):
                search_filter.add_exact_match('active', data['active'].lower() == 'true')
    # If active is not present at all, search_active_items will default to active items only

    # Precision filter
    if 'precision' in data and data['precision'] is not None:
        if isinstance(data['precision'], bool):
            search_filter.add_exact_match('precision', data['precision'])
        elif isinstance(data['precision'], str):
            search_filter.add_exact_match('precision', data['precision'].lower() == 'true')

    # Material filter with hierarchical support
    if data.get('material'):
        # Get all descendant materials in the hierarchy for hierarchical search
        material_descendants = service.get_material_descendants(data['material'])
        # Add the material list directly to the filter for hierarchical matching
        search_filter.add_exact_match('material', material_descendants)

    # Dimension range filters
    dimension_fields = ['length', 'width', 'thickness', 'wall_thickness']
    for field in dimension_fields:
        min_val = data.get(f'{field}_min')
        max_val = data.get(f'{field}_max')

        if min_val is not None or max_val is not None:
            try:
                min_decimal = Decimal(str(min_val)) if min_val is not None else None
                max_decimal = Decimal(str(max_val)) if max_val is not None else None
                search_filter.add_range(field, min_decimal, max_decimal)
            except (ValueError, InvalidOperation):
                raise SearchFilterError(f'Invalid {field} range values')

    # Thread filters
    if data.get('thread_size'):
        search_filter.add_text_search('thread_size', data['thread_size'])

    if data.get('thread_series'):
        try:
            thread_series = ThreadSeries[data['thread_series'].upper()]
            search_filter.add_exact_match('thread_series', thread_series)
        except KeyError:
            raise SearchFilterError(f'Invalid thread series: {data["thread_series"]}')

    return search_filter


@bp.route('/api/inventory/search', methods=['POST'])
@csrf.exempt
def api_advanced_search():
    """Advanced search API endpoint"""
    try:
        data = request.get_json() or {}
        
        service = _get_inventory_service()

        try:
            search_filter = _build_search_filter(service, data)
        except SearchFilterError as e:
            return jsonify({
                'success': False,
                'message': str(e),
                'items': [],
                'total_count': 0
            }), 400
        
        # Execute search
        items = service.search_items(search_filter)

        # Get photo counts for all items efficiently
        from app.photo_service import PhotoService
        with PhotoService(_get_storage_backend()) as photo_service:
            ja_ids = [item.ja_id for item in items]
            photo_counts = photo_service.get_photo_counts_bulk(ja_ids)

        # Convert to JSON-serializable format
        items_data = []
        for item in items:
            item_data = {
                'ja_id': item.ja_id,
                'display_name': item.display_name,
                'item_type': item.item_type,
                'shape': item.shape,
                'material': item.material,
                'dimensions': item.dimensions.to_dict() if item.dimensions else None,
                'thread': item.thread.to_dict() if item.thread else None,
                'location': item.location,
                'sub_location': item.sub_location,
                'purchase_date': item.purchase_date.isoformat() if item.purchase_date else None,
                'purchase_price': str(item.purchase_price) if item.purchase_price else None,
                'purchase_location': item.purchase_location,
                'vendor': item.vendor,
                'vendor_part_number': item.vendor_part,
                'notes': item.notes,
                'precision': item.precision,
                'active': item.active,
                'date_added': item.date_added.isoformat() if item.date_added else None,
                'last_modified': item.last_modified.isoformat() if item.last_modified else None,
                'photo_count': photo_counts.get(item.ja_id, 0)
            }
            items_data.append(item_data)
        
        return jsonify({
            'success': True,
            'items': items_data,
            'total_count': len(items_data),
            'search_criteria': data
        })

    except Exception as e:
        current_app.logger.error(f'Advanced search error: {e}\n{traceback.format_exc()}')
        return jsonify({
            'success': False,
            'message': 'Search operation failed',
            'error': str(e),
            'items': [],
            'total_count': 0
        }), 500

def _find_stock_error(message):
    """The 400 body `api_advanced_search` uses, so the two read alike."""
    return jsonify({
        'success': False,
        'message': message,
        'items': [],
        'total_count': 0
    }), 400


def _parse_requested_piece(data):
    """Turn the request payload into a RequestedPiece.

    Returns `(piece, None)` or `(None, message)`. Every message names the
    offending dimension as the operator sees it on the form (FR-004, FR-005,
    FR-017); the arithmetic rules themselves live in `RequestedPiece`, which
    raises with the same naming.
    """
    from app.utils.fit import REQUIRED_DIMENSIONS, RequestedPiece, dimension_label

    shape_value = str(data.get('shape') or '').strip()
    try:
        shape = ItemShape(shape_value)
    except ValueError:
        shape = None
    if shape is None or shape not in REQUIRED_DIMENSIONS:
        return None, f'A requested piece must be Rectangular or Round, not "{shape_value}"'

    dimensions = {}
    tolerances = {}

    for name in REQUIRED_DIMENSIONS[shape]:
        raw = data.get(name)
        if raw is None or str(raw).strip() == '':
            return None, f'{dimension_label(name)} is required for a {shape.value} piece'
        try:
            dimensions[name] = Decimal(str(raw).strip())
        except (ValueError, InvalidOperation):
            return None, f'{dimension_label(name)} is not a number: "{raw}"'

        # A blank tolerance means the dimension is exact, so it is sent as
        # nothing rather than as a zero-ish string (FR-015).
        raw_tolerance = data.get(f'{name}_tolerance')
        if raw_tolerance is None or str(raw_tolerance).strip() == '':
            continue
        try:
            tolerances[name] = Decimal(str(raw_tolerance).strip())
        except (ValueError, InvalidOperation):
            return None, (f'The tolerance on {dimension_label(name)} is not a '
                          f'number: "{raw_tolerance}"')

    try:
        return RequestedPiece(shape, dimensions, tolerances), None
    except ValueError as e:
        return None, str(e)


def _fit_to_dict(fit):
    """The one key the fit search adds to a shared-table row.

    Exact decimal strings throughout for everything the operator reads: no area
    figure and no PI-derived number is put in front of them (fit-rules section
    6). `removed_area` is the exception, and it is never rendered -- it is the
    second term of the server's sort key, carried so the shared table's Fit
    column can re-sort on the same figure the server ordered by.
    """
    return {
        'within_tolerance': fit.within_tolerance,
        'tolerance_dimensions': list(fit.tolerance_dimensions),
        'orientation': fit.orientation,
        'item_cross_section': ' × '.join(str(v) for v in fit.item_cross_section),
        'requested_cross_section': ' × '.join(str(v) for v in fit.requested_cross_section),
        'excess': [str(v) for v in fit.excess],
        'removed_area': str(fit.removed_area),
    }


@bp.route('/api/inventory/find-stock', methods=['POST'])
@csrf.exempt
def api_find_stock():
    """Fit search API endpoint -- what can this part be made from?

    There is no `active` parameter: this search asks what can be cut today, and
    an inactive row cannot be (D15).
    """
    try:
        data = request.get_json() or {}

        material = str(data.get('material') or '').strip()
        if not material:
            return _find_stock_error('Material is required')

        piece, message = _parse_requested_piece(data)
        if piece is None:
            return _find_stock_error(message)

        service = _get_inventory_service()
        result = service.find_stock(material, piece)

        from app.photo_service import PhotoService
        with PhotoService(_get_storage_backend()) as photo_service:
            ja_ids = [item.ja_id for item, _ in result.items]
            photo_counts = photo_service.get_photo_counts_bulk(ja_ids)

        items_data = []
        for item, fit in result.items:
            items_data.append({
                'ja_id': item.ja_id,
                'display_name': item.display_name,
                'item_type': item.item_type,
                'shape': item.shape,
                'material': item.material,
                'dimensions': item.dimensions.to_dict() if item.dimensions else None,
                'thread': item.thread.to_dict() if item.thread else None,
                'location': item.location,
                'sub_location': item.sub_location,
                'purchase_date': item.purchase_date.isoformat() if item.purchase_date else None,
                'purchase_price': str(item.purchase_price) if item.purchase_price else None,
                'purchase_location': item.purchase_location,
                'vendor': item.vendor,
                'vendor_part_number': item.vendor_part,
                'notes': item.notes,
                'precision': item.precision,
                'active': item.active,
                'date_added': item.date_added.isoformat() if item.date_added else None,
                'last_modified': item.last_modified.isoformat() if item.last_modified else None,
                'photo_count': photo_counts.get(item.ja_id, 0),
                'fit': _fit_to_dict(fit),
            })

        return jsonify({
            'success': True,
            'items': items_data,
            'total_count': len(items_data),
            'considered': result.considered,
            'skipped_incomplete': result.skipped_incomplete,
            'skipped_hollow': result.skipped_hollow,
            'search_criteria': data
        })

    except Exception as e:
        current_app.logger.error(f'Fit search error: {e}\n{traceback.format_exc()}')
        return jsonify({
            'success': False,
            'message': 'Search operation failed',
            'error': str(e),
            'items': [],
            'total_count': 0
        }), 500

def _execute_shortening_operation(form_data):
    """Execute the shortening operation using keep-same-ID approach"""
    try:
        service = _get_inventory_service()
        
        source_ja_id = form_data['source_ja_id'].upper()
        
        # Parse new length
        try:
            new_length = _parse_dimension_value(form_data['new_length'])
            if not new_length or float(new_length) <= 0:
                return {'success': False, 'error': 'Invalid new length'}
        except Exception:
            return {'success': False, 'error': 'Invalid new length format'}
        
        # Check if this is MariaDB service with keep-same-ID shortening support  
        if hasattr(service, 'shorten_item') and hasattr(service, 'get_item_history'):
            # Use MariaDB-specific shortening method with keep-same-ID approach
            result = service.shorten_item(
                ja_id=source_ja_id,
                new_length=float(new_length),
                cut_date=form_data.get('cut_date'),
                notes=form_data.get('shortening_notes')
            )
            
            if result['success']:
                current_app.logger.info(f'Keep-same-ID shortening completed: {source_ja_id} shortened to {new_length}"')
            
            return result
            
        else:
            # For non-MariaDB storage (like tests), implement keep-same-ID shortening manually
            current_app.logger.info(f'Using manual keep-same-ID shortening for non-MariaDB storage')
            
            # Get current item
            current_item = service.get_item(source_ja_id)
            if not current_item:
                return {'success': False, 'error': f'Item {source_ja_id} not found'}
            
            # Validate new length
            if current_item.dimensions and current_item.dimensions.length:
                original_length = float(current_item.dimensions.length)
                if float(new_length) >= original_length:
                    return {'success': False, 'error': 'New length must be shorter than current length'}
            else:
                return {'success': False, 'error': 'Item has no current length to shorten'}
            
            # Create updated dimensions for shortening
            new_dimensions = Dimensions(
                length=Decimal(str(new_length)),
                width=current_item.dimensions.width,
                thickness=current_item.dimensions.thickness,
                wall_thickness=current_item.dimensions.wall_thickness,
                weight=None  # Weight would change after cutting
            )
            
            # Update the current item to the shortened version (keep-same-ID approach)
            current_item.dimensions = new_dimensions
            current_item.notes = f"Shortened to {new_length}\" - {form_data.get('shortening_notes', '').strip()}" if form_data.get('shortening_notes', '').strip() else f"Shortened to {new_length}\""
            current_item.active = True
            
            if service.update_item(current_item):
                return {
                    'success': True,
                    'ja_id': source_ja_id,
                    'original_length': original_length,
                    'new_length': float(new_length),
                    'message': f'Item {source_ja_id} successfully shortened using keep-same-ID approach'
                }
            else:
                return {'success': False, 'error': 'Failed to add shortened item'}
        
    except Exception as e:
        current_app.logger.error(f'Error in shortening operation: {e}')
        return {'success': False, 'error': str(e)}


def _parse_item_from_form(form_data):
    """Parse form data into an InventoryItem object"""
    # Create InventoryItem directly with form data
    item = InventoryItem(
        ja_id=form_data['ja_id'].upper(),
        item_type=form_data['item_type'],  # Store as string
        shape=form_data['shape'],          # Store as string
        material=form_data['material'].strip(),
        active=form_data.get('active') == 'on',
        precision=form_data.get('precision') == 'on'
    )
    
    # Parse dimensions
    dimension_fields = ['length', 'width', 'thickness', 'wall_thickness', 'weight']
    for field in dimension_fields:
        value = form_data.get(field, '').strip()
        if value:
            try:
                # Handle fraction input and convert to float for database storage
                parsed_value = float(_parse_dimension_value(value))
                setattr(item, field, parsed_value)
            except (ValueError, InvalidOperation) as e:
                raise ValueError(f"Invalid {field}: {value}")
    
    # Parse threading if provided
    thread_series_str = form_data.get('thread_series', '').strip()
    if thread_series_str and thread_series_str != 'None':
        thread_handedness_str = form_data.get('thread_handedness', 'RH').strip() or 'RH'
        thread_size = form_data.get('thread_size', '').strip()
        
        try:
            # Store thread fields as strings in InventoryItem
            item.thread_series = thread_series_str.upper()
            item.thread_handedness = 'RH' if thread_handedness_str.upper() == 'RH' else 'LH'
            item.thread_size = thread_size or None
        except Exception:
            raise ValueError(f"Invalid thread series or handedness: {thread_series_str}, {thread_handedness_str}")

    # Set other fields
    item.location = form_data.get('location', '').strip() or None
    item.sub_location = form_data.get('sub_location', '').strip() or None
    item.purchase_date = _parse_date_from_form(form_data.get('purchase_date'))
    item.purchase_price = form_data.get('purchase_price', '').strip() or None
    item.purchase_location = form_data.get('purchase_location', '').strip() or None
    item.vendor = form_data.get('vendor', '').strip() or None
    item.vendor_part = form_data.get('vendor_part_number', '').strip() or None  # Note: vendor_part not vendor_part_number
    item.notes = form_data.get('notes', '').strip() or None
    
    # No timestamps set here. add_item builds its own row and does not copy
    # them, so anything written here is discarded; the column defaults in
    # app/database.py record both (feature 037).
    return item

def _parse_dimension_value(value):
    """Parse dimension value that might include fractions"""
    value = value.strip()
    if not value:
        return None
    
    # Handle mixed numbers like "1 1/2"
    if ' ' in value and '/' in value:
        parts = value.split(' ', 1)
        try:
            whole = Decimal(parts[0])
            frac_parts = parts[1].split('/')
            if len(frac_parts) == 2:
                numerator = Decimal(frac_parts[0])
                denominator = Decimal(frac_parts[1])
                fraction = numerator / denominator
                return str(whole + fraction)
        except (ValueError, InvalidOperation, ZeroDivisionError):
            pass
    
    # Handle simple fractions like "1/2"
    elif '/' in value:
        try:
            frac_parts = value.split('/')
            if len(frac_parts) == 2:
                numerator = Decimal(frac_parts[0])
                denominator = Decimal(frac_parts[1])
                return str(numerator / denominator)
        except (ValueError, InvalidOperation, ZeroDivisionError):
            pass
    
    # Handle decimal numbers
    try:
        return str(Decimal(value))
    except (ValueError, InvalidOperation):
        raise ValueError(f"Cannot parse dimension value: {value}")

def _parse_date_from_form(date_str):
    """Parse date string from form into datetime object"""
    if not date_str or not date_str.strip():
        return None
    
    date_str = date_str.strip()
    
    try:
        # Try parsing common date formats
        from datetime import datetime
        
        # Try ISO format first (YYYY-MM-DD)
        if '-' in date_str and len(date_str.split('-')) == 3:
            return datetime.strptime(date_str, '%Y-%m-%d')
        
        # Try US format (MM/DD/YYYY)
        elif '/' in date_str and len(date_str.split('/')) == 3:
            return datetime.strptime(date_str, '%m/%d/%Y')
        
        # Try other common formats
        elif '.' in date_str and len(date_str.split('.')) == 3:
            return datetime.strptime(date_str, '%m.%d.%Y')
        
    except ValueError:
        pass
    
    # If all parsing attempts fail, return None
    return None


_DUPLICATE_BOOLEAN_FIELDS = frozenset({'active', 'precision'})


def _coerce_bool(value):
    """Coerce a JSON/form value to bool, accepting True/False, "on"/"off",
    "true"/"false", 1/0 etc. Treats any unrecognized non-empty string as
    truthy to match the lenient behavior callers historically assumed."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ('', 'off', 'false', '0', 'no')
    return bool(value)


def _normalize_duplicate_updated_fields(updated_fields):
    """Normalize the updated_fields payload from the duplicate-with-save flow.

    The edit-page form posts checkbox state as either an HTML form's "on"
    string (legacy) or, after the snapshot-based payload builder, as JSON
    booleans. Either way these need to land on the source item as actual
    Python booleans before setattr, so the in-memory ORM attribute matches
    what SQLAlchemy will persist - especially for unchecked checkboxes,
    which would otherwise either be missing entirely (silently dropping
    the change) or set to a stale string.
    """
    normalized = dict(updated_fields)
    for field in _DUPLICATE_BOOLEAN_FIELDS:
        if field in normalized:
            normalized[field] = _coerce_bool(normalized[field])
    return normalized


# Export Endpoints
# NOTE: /admin/export route moved to admin/routes.py

@bp.route('/api/admin/export', methods=['POST'])
@csrf.exempt
def api_admin_export():
    """API endpoint for triggering data exports"""
    try:
        data = request.get_json() or {}
        
        # Parse export options
        export_type = data.get('type', 'combined')  # 'inventory', 'materials', or 'combined'
        destination = data.get('destination', 'json')  # 'json' or 'sheets'
        options_data = data.get('options', {})
        
        # Validate export type
        if export_type not in ['inventory', 'materials', 'combined']:
            return jsonify({
                'success': False,
                'error': 'Invalid export type. Must be inventory, materials, or combined.'
            }), 400
        
        # Validate destination
        if destination not in ['json', 'sheets']:
            return jsonify({
                'success': False,
                'error': 'Invalid destination. Must be json or sheets.'
            }), 400
        
        # Import export services
        from app.export_service import InventoryExportService, MaterialsExportService, CombinedExportService
        from app.export_schemas import ExportOptions
        
        # Configure export options
        options = ExportOptions()
        options.batch_size = options_data.get('batch_size', 1000)
        options.enable_progress_logging = options_data.get('enable_progress_logging', True)
        
        # Inventory-specific options
        options.inventory_include_inactive = options_data.get('include_inactive', True)
        options.inventory_sort_order = options_data.get('inventory_sort_order', 'ja_id, active DESC, date_added')
        
        # Materials-specific options
        options.materials_active_only = options_data.get('materials_active_only', True)
        options.materials_sort_order = options_data.get('materials_sort_order', 'level, sort_order, name')
        
        # Export metadata
        options.export_generated_by = options_data.get('export_generated_by', 'Workshop Inventory MariaDB Export')
        
        current_app.logger.info(f'Starting {export_type} export to {destination}')
        
        # Execute export based on type
        if export_type == 'inventory':
            service = InventoryExportService()
            headers, rows, metadata = service.export_complete_dataset(options)
            
            result = {
                'type': 'inventory',
                'headers': headers,
                'rows': rows,
                'metadata': metadata.to_dict(),
                'summary': {
                    'total_records': metadata.records_exported,
                    'success': len(metadata.errors) == 0,
                    'errors': metadata.errors,
                    'warnings': metadata.warnings
                }
            }
            
        elif export_type == 'materials':
            service = MaterialsExportService()
            headers, rows, metadata = service.export_complete_dataset(options)
            
            result = {
                'type': 'materials',
                'headers': headers,
                'rows': rows,
                'metadata': metadata.to_dict(),
                'summary': {
                    'total_records': metadata.records_exported,
                    'success': len(metadata.errors) == 0,
                    'errors': metadata.errors,
                    'warnings': metadata.warnings
                }
            }
            
        else:  # combined
            service = CombinedExportService()
            result = service.export_all_data(options)
        
        # Handle destination
        if destination == 'json':
            # Calculate stats for UI display
            total_items = 0
            if export_type == 'combined':
                if 'inventory' in result and 'rows' in result['inventory']:
                    total_items += len(result['inventory']['rows'])
                if 'materials' in result and 'rows' in result['materials']:
                    total_items += len(result['materials']['rows'])
            else:
                total_items = len(result.get('rows', []))
            
            # Return JSON data directly
            return jsonify({
                'success': True,
                'export_data': result,
                'timestamp': result.get('timestamp'),
                'export_type': export_type,
                'stats': {
                    'total_items': total_items,
                    'processing_time': 'Complete'
                }
            })
            
        elif destination == 'sheets':
            # Upload to Google Sheets
            upload_result = _upload_to_google_sheets(result, export_type)
            
            # Debug logging to understand the upload_result structure
            current_app.logger.info(f'Upload result: {upload_result}')
            
            # Check if upload was successful
            upload_success = upload_result.get('success', False)
            
            if upload_success:
                # Calculate stats for UI display
                total_items = upload_result.get('rows_uploaded', 0)
                if export_type == 'combined' and 'results' in upload_result:
                    total_items = sum(r.get('affected_rows', 0) for r in upload_result['results'].values())
                
                return jsonify({
                    'success': True,
                    'message': f'Export to Google Sheets completed successfully',
                    'export_type': export_type,
                    'upload_details': upload_result,
                    'stats': {
                        'total_items': total_items,
                        'processing_time': 'Complete'
                    }
                })
            else:
                # For combined exports, check if individual uploads succeeded even if overall failed
                if export_type == 'combined' and 'results' in upload_result:
                    individual_successes = []
                    individual_errors = []
                    for sheet_name, sheet_result in upload_result['results'].items():
                        if sheet_result.get('success', False):
                            individual_successes.append(f"{sheet_name}: {sheet_result.get('affected_rows', 0)} rows")
                        else:
                            individual_errors.append(f"{sheet_name}: {sheet_result.get('error', 'Unknown error')}")
                    
                    if individual_successes and not individual_errors:
                        # All individual uploads succeeded, treat as success despite overall failure
                        current_app.logger.warning(f'Combined export marked as failed but all individual uploads succeeded: {individual_successes}')
                        
                        # Calculate total items for stats
                        total_items = sum(r.get('affected_rows', 0) for r in upload_result['results'].values())
                        
                        return jsonify({
                            'success': True,
                            'message': f'Export to Google Sheets completed successfully (partial success recovered)',
                            'export_type': export_type,
                            'upload_details': upload_result,
                            'individual_results': individual_successes,
                            'stats': {
                                'total_items': total_items,
                                'processing_time': 'Complete'
                            }
                        })
                
                # Handle failure case
                errors = upload_result.get('errors', [])
                error_msg = '; '.join(filter(None, errors)) if errors else upload_result.get('error', 'Unknown upload error')
                
                return jsonify({
                    'success': False,
                    'error': f'Export completed but Google Sheets upload failed: {error_msg}',
                    'upload_details': upload_result,
                    'export_data': result  # Include data for potential retry
                }), 500
        
    except Exception as e:
        current_app.logger.error(f'Export API error: {e}\n{traceback.format_exc()}')
        return jsonify({
            'success': False,
            'error': f'Export operation failed: {str(e)}'
        }), 500

@bp.route('/api/admin/export/validate', methods=['POST'])
@csrf.exempt
def api_export_validate():
    """Validate export data before uploading to Google Sheets"""
    try:
        data = request.get_json() or {}
        export_data = data.get('export_data')
        
        if not export_data:
            return jsonify({
                'success': False,
                'error': 'No export data provided'
            }), 400
        
        from app.export_service import CombinedExportService
        service = CombinedExportService()
        
        validation_result = service.validate_export_data(export_data)
        
        return jsonify({
            'success': True,
            'validation': validation_result
        })
        
    except Exception as e:
        current_app.logger.error(f'Export validation error: {e}')
        return jsonify({
            'success': False,
            'error': f'Validation failed: {str(e)}'
        }), 500

def _upload_to_google_sheets(export_data, export_type):
    """Upload export data to Google Sheets"""
    try:
        from app.google_sheets_export import GoogleSheetsExportService
        
        current_app.logger.info(f'Starting Google Sheets upload for {export_type} export')
        
        # Initialize export service
        export_service = GoogleSheetsExportService()
        
        # Test connection first
        connection_test = export_service.test_connection()
        if not connection_test.success:
            return {
                'success': False,
                'error': f'Google Sheets connection failed: {connection_test.error}'
            }
        
        # Upload data based on export type
        if export_type == 'combined':
            # Upload both inventory and materials data
            result = export_service.upload_combined_export(export_data)
            
            return {
                'success': result['success'],
                'message': f'Combined upload completed: {result["total_rows_uploaded"]} total rows',
                'upload_type': export_type,
                'rows_uploaded': result['total_rows_uploaded'],
                'sheets_updated': ['Metal_Export', 'Materials_Export'],
                'details': result['results'],
                'errors': result['errors']
            }
            
        elif export_type == 'inventory':
            # Upload inventory data only
            headers = export_data.get('headers', [])
            rows = export_data.get('rows', [])
            
            result = export_service.upload_inventory_export(headers, rows)
            
            return {
                'success': result.success,
                'message': f'Inventory upload completed: {result.affected_rows} rows' if result.success else f'Upload failed: {result.error}',
                'upload_type': export_type,
                'rows_uploaded': result.affected_rows or 0,
                'sheets_updated': ['Metal_Export'] if result.success else [],
                'details': result.data,
                'error': result.error if not result.success else None
            }
            
        elif export_type == 'materials':
            # Upload materials data only
            headers = export_data.get('headers', [])
            rows = export_data.get('rows', [])
            
            result = export_service.upload_materials_export(headers, rows)
            
            return {
                'success': result.success,
                'message': f'Materials upload completed: {result.affected_rows} rows' if result.success else f'Upload failed: {result.error}',
                'upload_type': export_type,
                'rows_uploaded': result.affected_rows or 0,
                'sheets_updated': ['Materials_Export'] if result.success else [],
                'details': result.data,
                'error': result.error if not result.success else None
            }
            
        else:
            return {
                'success': False,
                'error': f'Unknown export type: {export_type}'
            }
        
    except Exception as e:
        current_app.logger.error(f'Google Sheets upload error: {e}\n{traceback.format_exc()}')
        return {
            'success': False,
            'error': f'Upload failed: {str(e)}'
        }

# Photo API endpoints
@bp.route('/api/items/<ja_id>/photos', methods=['POST'])
@csrf.exempt
def upload_photo(ja_id):
    """Upload a photo for an inventory item.

    Multipart takes one ``file`` (or ``photo``) part. A JSON body (072) takes
    ``{urls: [...], files: [{filename, content_base64, content_type?}]}`` and
    answers ``{results, photos}``: 201 when anything was stored, 400 when
    nothing was.
    """
    if request.is_json:
        return _add_item_photos_json(ja_id)
    # The route is exempt for its JSON callers; the browser's multipart upload
    # carries the token and must still be checked (outside the try below,
    # which would turn the CSRF refusal into a 500).
    if current_app.config.get('WTF_CSRF_ENABLED', True):
        csrf.protect()
    try:
        from app.photo_service import PhotoService
        
        # Check if file was uploaded (accept both 'file' and 'photo' field names)
        file = request.files.get('file') or request.files.get('photo')
        if file is None:
            return jsonify({
                'success': False,
                'error': 'No file provided'
            }), 400
        if file.filename == '':
            return jsonify({
                'success': False,
                'error': 'No file selected'
            }), 400
        
        # Get file data
        file_data = file.read()
        filename = file.filename
        content_type = file.content_type
        
        # Validate content type
        with PhotoService(_get_storage_backend()) as photo_service:
            photo = photo_service.upload_photo(ja_id, file_data, filename, content_type)
            
            return jsonify({
                'success': True,
                'photo': photo.to_dict(),
                'message': f'Photo {filename} uploaded successfully'
            })
            
    except ValueError as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400
    except RuntimeError as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
        
    except Exception as e:
        current_app.logger.error(f'Photo upload error: {e}')
        return jsonify({
            'success': False,
            'error': f'Photo upload failed: {str(e)}'
        }), 500

def _add_item_photos_json(ja_id: str):
    """The JSON half of ``POST /api/items/<ja_id>/photos`` (072 US3).

    Item photos have no content dedupe, so each entry is stored or refused.
    """
    from functools import partial

    from app.photo_service import PhotoService
    from app.services.listing_images import add_files
    from app.utils.file_intake import entries_from_json, first_refusal, intake_status, outcome_json

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValidationError('Request body must be a JSON object', field='body')
    entries = entries_from_json(body)

    with PhotoService(_get_storage_backend()) as photo_service:
        outcomes = add_files(entries, partial(photo_service.upload_photo, ja_id))
        answer = {
            'results': [outcome_json(o, lambda photo: photo.to_dict(), 'photo') for o in outcomes],
            'photos': [photo.to_dict() for photo in photo_service.get_photos(ja_id)],
        }

    status = intake_status(outcomes)
    answer['success'] = status != 400
    if status == 400:
        answer['error'] = first_refusal(outcomes)
    return jsonify(answer), status


@bp.route('/api/items/<ja_id>/photos', methods=['GET'])
def get_item_photos(ja_id):
    """Get all photos for an inventory item"""
    try:
        from app.photo_service import PhotoService
        
        with PhotoService(_get_storage_backend()) as photo_service:
            photos = photo_service.get_photos(ja_id)
            
            return jsonify({
                'success': True,
                'photos': [photo.to_dict() for photo in photos],
                'count': len(photos)
            })
        
    except Exception as e:
        current_app.logger.error(f'Get photos error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve photos: {str(e)}'
        }), 500

@bp.route('/api/photos/<int:photo_id>', methods=['GET'])
def get_photo_data(photo_id):
    """Get photo data with specified size"""
    try:
        from app.photo_service import PhotoService
        import io
        
        size = request.args.get('size', 'original')  # thumbnail, medium, original
        if size not in ['thumbnail', 'medium', 'original']:
            return jsonify({
                'success': False,
                'error': 'Invalid size parameter. Use: thumbnail, medium, or original'
            }), 400
        
        with PhotoService(_get_storage_backend()) as photo_service:
            result = photo_service.get_photo_data(photo_id, size)
            
            if not result:
                return jsonify({
                    'success': False,
                    'error': 'Photo not found'
                }), 404
            
            data, content_type = result
        
        # Return the image data
        return send_file(
            io.BytesIO(data),
            mimetype=content_type,
            as_attachment=False
        )
        
    except Exception as e:
        current_app.logger.error(f'Get photo data error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve photo data: {str(e)}'
        }), 500

# Takes the Photo id (photos.id), the same id as GET /api/photos/<id> above.
# The third route on this path, DELETE /api/photos/<id>, takes the *association*
# id (item_photo_associations.id) instead, and the two are equal only on a
# database where every Photo has exactly one association -- product and purchase
# attachments create Photo rows with none, so on any real database they drift.
# Issue #131 was this handler resolving one id as both: PhotoService.get_photo()
# takes an association, while get_photo_file() and get_photo_data() take a Photo.
@bp.route('/api/photos/<int:photo_id>/download', methods=['GET'])
def download_photo(photo_id):
    """Download photo as attachment"""
    try:
        from app.photo_service import PhotoService
        import io

        with PhotoService(_get_storage_backend()) as photo_service:
            result = photo_service.get_photo_file(photo_id)

            if not result:
                return jsonify({
                    'success': False,
                    'error': 'Photo not found'
                }), 404

            data, content_type, filename = result

        # Return the original file as an attachment
        return send_file(
            io.BytesIO(data),
            mimetype=content_type,
            as_attachment=True,
            download_name=filename
        )

    except Exception as e:
        current_app.logger.error(f'Download photo error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to download photo: {str(e)}'
        }), 500

@bp.route('/api/photos/<int:photo_id>', methods=['DELETE'])
@csrf.exempt
def delete_photo(photo_id):
    """Delete a photo"""
    try:
        from app.photo_service import PhotoService
        
        with PhotoService(_get_storage_backend()) as photo_service:
            success = photo_service.delete_photo(photo_id)
            
            if success:
                return jsonify({
                    'success': True,
                    'message': 'Photo deleted successfully'
                })
            else:
                return jsonify({
                    'success': False,
                    'error': 'Photo not found'
                }), 404
        
    except Exception as e:
        current_app.logger.error(f'Delete photo error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to delete photo: {str(e)}'
        }), 500

@bp.route('/api/admin/photos/cleanup', methods=['POST'])
@csrf.exempt
def cleanup_orphaned_photos():
    """Cleanup photos for items that no longer exist"""
    try:
        from app.photo_service import PhotoService
        
        with PhotoService(_get_storage_backend()) as photo_service:
            cleaned_count = photo_service.cleanup_orphaned_photos()
            
            return jsonify({
                'success': True,
                'message': f'Cleaned up {cleaned_count} orphaned photos',
                'photos_removed': cleaned_count
            })
        
    except Exception as e:
        current_app.logger.error(f'Photo cleanup error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to cleanup photos: {str(e)}'
        }), 500

@bp.route('/api/admin/photos/regenerate-pdf-thumbnails', methods=['POST'])
@csrf.exempt
def regenerate_pdf_thumbnails():
    """Regenerate thumbnails for existing PDF photos"""
    try:
        from app.photo_service import PhotoService
        
        with PhotoService(_get_storage_backend()) as photo_service:
            updated_count = photo_service.regenerate_pdf_thumbnails()
            
            return jsonify({
                'success': True,
                'message': f'Regenerated thumbnails for {updated_count} PDF photos',
                'photos_updated': updated_count
            })
        
    except Exception as e:
        current_app.logger.error(f'PDF thumbnail regeneration error: {e}')
        return jsonify({
            'success': False,
            'error': f'Failed to regenerate PDF thumbnails: {str(e)}'
        }), 500


@bp.route('/api/photos/copy', methods=['POST'])
@csrf.exempt
def copy_photos():
    """
    Copy photos from one item to one or more target items.

    Request JSON:
        {
            "source_ja_id": "JA000123",
            "target_ja_ids": ["JA000456", "JA000789"]
        }

    Response JSON:
        {
            "success": true,
            "photos_copied": 3,
            "items_updated": 2,
            "details": [
                {"ja_id": "JA000456", "photos_copied": 3, "success": true},
                {"ja_id": "JA000789", "photos_copied": 3, "success": true}
            ]
        }
    """
    try:
        data = request.get_json()

        # Validate request data
        if not data:
            return jsonify({
                'success': False,
                'error': 'No JSON data provided'
            }), 400

        source_ja_id = data.get('source_ja_id')
        target_ja_ids = data.get('target_ja_ids', [])

        if not source_ja_id:
            return jsonify({
                'success': False,
                'error': 'source_ja_id is required'
            }), 400

        if not target_ja_ids or not isinstance(target_ja_ids, list):
            return jsonify({
                'success': False,
                'error': 'target_ja_ids must be a non-empty list'
            }), 400

        if len(target_ja_ids) == 0:
            return jsonify({
                'success': False,
                'error': 'At least one target JA ID is required'
            }), 400

        # Copy photos to each target item
        from app.photo_service import PhotoService

        with PhotoService(_get_storage_backend()) as photo_service:
            # Check if source item exists and has photos
            source_photos = photo_service.get_photos(source_ja_id)

            if not source_photos:
                return jsonify({
                    'success': False,
                    'error': f'Source item {source_ja_id} has no photos to copy'
                }), 400

            photos_per_item = len(source_photos)
            details = []
            successful_count = 0

            for target_ja_id in target_ja_ids:
                try:
                    copied_count = photo_service.copy_photos(source_ja_id, target_ja_id)
                    details.append({
                        'ja_id': target_ja_id,
                        'photos_copied': copied_count,
                        'success': True
                    })
                    successful_count += 1

                    # Log audit operation
                    log_audit_operation('copy_photos', 'success',
                                      item_id=target_ja_id,
                                      form_data={
                                          'source_ja_id': source_ja_id,
                                          'photos_copied': copied_count
                                      })

                except ValueError as e:
                    # Item not found or other validation error
                    current_app.logger.warning(f'Failed to copy photos to {target_ja_id}: {e}')
                    details.append({
                        'ja_id': target_ja_id,
                        'photos_copied': 0,
                        'success': False,
                        'error': str(e)
                    })
                except Exception as e:
                    # Unexpected error
                    current_app.logger.error(f'Error copying photos to {target_ja_id}: {e}')
                    details.append({
                        'ja_id': target_ja_id,
                        'photos_copied': 0,
                        'success': False,
                        'error': f'Unexpected error: {str(e)}'
                    })

            # Determine overall success
            all_succeeded = successful_count == len(target_ja_ids)

            response = {
                'success': all_succeeded,
                'photos_copied': photos_per_item,
                'items_updated': successful_count,
                'details': details
            }

            # If partial success, return 207 Multi-Status
            # If all failed, return 500
            # If all succeeded, return 200
            if successful_count == 0:
                response['error'] = 'Failed to copy photos to any target items'
                return jsonify(response), 500
            elif not all_succeeded:
                response['warning'] = f'Copied photos to {successful_count} of {len(target_ja_ids)} items'
                return jsonify(response), 207
            else:
                return jsonify(response), 200

    except Exception as e:
        current_app.logger.error(f'Photo copy API error: {e}')
        log_audit_operation('copy_photos', 'error',
                          error_details=str(e))
        return jsonify({
            'success': False,
            'error': f'Failed to copy photos: {str(e)}'
        }), 500


# Error handlers for the blueprint.
#
# Flask consults a blueprint's handler before the app's, so these shadow the
# ones create_error_handlers() installs -- and this blueprint serves 30 /api/
# routes alongside its pages. Without the wants_json() branch an /api/ failure
# here is answered with an HTML error page (#132).
#
# The 404 branch is unreachable today: nothing in app/ calls abort(), and an
# unrouted path has no blueprint, so it reaches the app-level handler. It is
# written for consistency with the 500 beside it, not for a caller that hits it.
@bp.errorhandler(404)
def not_found_error(error):
    if wants_json():
        return jsonify({
            'success': False,
            'error': 'Resource not found',
            'message': 'The requested resource was not found'
        }), 404
    return render_template('errors/404.html'), 404

@bp.errorhandler(500)
def internal_error(error):
    if wants_json():
        # handle_error() logs it -- with the error_id that goes back in the
        # response body, plus the traceback and request context. Logging the
        # bare line as well would be the same failure twice, and the quieter
        # copy is the one that cannot be traced back to what the caller saw.
        return jsonify(ErrorHandler.handle_error(error, 'Internal Server Error')), 500

    current_app.logger.error(f'Server Error: {error}')
    return render_template('errors/500.html'), 500

