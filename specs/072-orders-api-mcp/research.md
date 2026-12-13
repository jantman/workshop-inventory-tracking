# Research: 072 Orders, Attachments and Receiving over JSON and MCP

Every decision below was taken by reading the code it changes. File references are to
the state of `main` at 78bb483.

## R1. Where the new service operations live

**Decision**: New order, receive and purchase operations are methods on
`CatalogService` (`app/catalog_service.py`). Attachment and photo intake (URL, base64,
multipart) lives beside the existing fetcher in `app/services/listing_images.py`;
reorder and purchase dedupe are `PhotoService` methods.

**Rationale**: The validators the issue says to reuse (`_validate_price`,
`_validate_purchase_quantity`, `_validate_order_line_number`, `_validate_receipt_order`,
`_apply_pack`, `_validate_stated_pack`) and the `_session()` scope are `CatalogService`
members. A second service class would either subclass it (an abstraction for one
implementation) or copy them (forbidden by the issue). `listing_images.py` already
imports `PhotoService`, so putting the fetch-and-store loop there avoids a cycle.

**Alternatives**: a new `app/order_service.py` (rejected: needs every validator above);
putting URL fetching in `PhotoService` (rejected: `listing_images` imports `PhotoService`,
the reverse import would be circular, and the issue says not to write a second fetcher).

## R2. Order-level data and bundles storage (spec D1, D2)

**Decision**: Two tables and one column.

- `order_details`: `vendor` + `order_number` (unique together), `total`, `shipping`,
  `tax`, `fees` (`Numeric(10,2)`, nullable, non-negative), `notes` (`Text`), timestamps.
- `order_bundles`: `order_details_id` (FK, `ON DELETE CASCADE`), `label`
  (`String(100)`, unique within the order), `price` (`Numeric(10,2)`, nullable).
- `purchases.bundle_label` (`String(100)`, nullable).

The line-to-bundle link is the label string, not a foreign key, because the order is
itself derived (no order row to point at when there are no details) and the label is
checked against the order's bundles by the service on every write that sets it.

**Rationale**: The issue's recommendation. Lines stay derived; an order with no
`order_details` row reads exactly as today. A separate bundles table, rather than JSON in
`order_details`, keeps prices as exact `Numeric` and the label uniqueness enforced by the
database.

**Lifecycle**: `update_order` renames the `order_details` row in the same session.
`delete_purchase` and `update_purchase` (when it moves a purchase off an order) delete the
`order_details` row in the same session when no purchase carries the old vendor + number
any more. Both are one helper, `_drop_orphaned_order_details(session, vendor, number)`.

## R3. One implementation of "a purchase from typed fields"

**Decision**: Extract the validation and pack arithmetic in `record_purchase` and
`record_purchase_with_pack` into `_purchase_columns(**fields) -> dict` (pure: validates,
returns column values, raises `ValidationError`). `record_purchase` becomes
`_purchase_columns` + insert; `record_order` and `add_order_lines` call it per line before
opening the write session.

**Rationale**: FR-064 and the issue's "do not copy validators". The existing web form
path keeps calling `record_purchase_with_pack`, unchanged in behaviour.

## R4. Inline product creation inside the order transaction

**Decision**: Split `create_product` into validation (before any session) and
`_insert_product(session, validated)` (inside one). `create_product` calls both;
`record_order` validates every inline product up front with the same validation, then
inserts them in its own session before the purchases.

**Rationale**: `create_product` opens its own session; calling it from inside
`record_order` would commit products even when a later line is refused (FR-013).

## R5. Line-addressed refusals

**Decision**: A refused line raises `ValidationError(f"Line {n}: {message}",
field=f"lines[{i}].{field}")`, where `n` is the 1-based position in the request (also the
default line number) and `i` the 0-based index. The message after the prefix is the
service's own, so it is the web form's wording (FR-062).

## R6. Atomic receive with count and location (spec D3)

**Decision**: Generalize `_receive_lines(purchase_ids, received_date, order=None)` to
`_receive_lines(lines, received_date, order=None)`, where each line is a purchase id with
optional `quantity`, `count`, `location`, `sub_location`, `notes`. The public
`receive_order_lines` and `receive_purchases` keep their signatures (plain ids) and their
`(received, skipped)` return; new `receive_order(...)` and `receive_purchase_lines(...)`
take line options and return the per-line result. All four share `_receive_lines`.

Order inside the session:

1. Load every purchase; refuse unknown / not-on-order ids (existing messages).
2. Validate every option before writing anything: quantity via
   `_validate_purchase_quantity`, count via `_validate_quantity`, location via the same
   checks `move_product` makes (extracted to `_validated_destination(location,
   sub_location)`), receipt date via `_validate_receipt_order` for outstanding lines;
   refuse two `count`s for one product.
3. Apply per line: amend quantity and notes; `_apply_receipt` (unchanged); then, if the
   line had `count`, set `product.quantity = count` and `quantity_updated_at =
   utc_now()` **after** the receipt so the increment does not stack on it; then the move.

A `count` therefore wins over any increment from any line of the same product in the
call, because counts are applied after all receipts. `count` and moves apply even on an
already-received line (spec edge case).

**Rationale**: One session gives all-or-nothing (FR-026). Keeping `_apply_receipt`
untouched keeps 008/041/060/062 behaviour and tests unchanged (SC-004).

## R7. Attachment intake

**Decision**: In `listing_images.py`, extract the per-URL fetch into
`fetch_file(url, timeout) -> (bytes, content_type)` raising `FetchRefused(reason)`.
`store_listing_images` keeps its counters and calls it. A new
`add_files(entries, store, timeout)` takes entries (`{'url': ...}` or `{'filename',
'content_base64', 'content_type'?}` or an already-read multipart `(filename, bytes,
mimetype)`) and a `store(data, filename, content_type)` callable, and returns one outcome
per entry: `stored` (with the stored row's dict), `duplicate`, or `refused` with reason.
The caller supplies `store`: product and purchase attachments use
`upload_*_attachment_if_new`; item photos use `PhotoService.upload_photo`.

Content type for base64 entries: given, else guessed from the filename with
`mimetypes.guess_type`. For URLs: the response's `Content-Type`, as today.

A URL filename is the last path segment if it has a known extension, else
`attachment-NN.<ext>`, matching today's naming scheme.

## R8. Display order

**Decision**: New attachments get `max(display_order) + 1` (currently `count`, which
collides after a delete). Reads order by `(display_order, id)`.
`PhotoService.reorder_attachments(owner, owner_id, attachment_ids)` requires the list to
be exactly the owner's attachment ids, then writes `display_order = index`.
`Purchase.attachments` relationship order gains the `id` tie-break.

UI places that show attachments: product detail (product and per-purchase), handheld
product page. Both read `get_product_attachments` / `get_purchase_attachments`, so fixing
the query fixes them. No other page renders product attachment thumbnails.

## R9. CSRF

**Decision**: Each new JSON write route carries `@csrf.exempt`, as `app/main/routes.py`
does, and so do the existing product-blueprint JSON write routes this feature extends
(attachments upload and delete, identifiers add and delete, `/api/scan`). Other existing
product JSON routes (quantity, stock status, label, category, batch move, create) are
not extended and stay as they are. The `/api/capture` docstring's "only CSRF exemption"
claim is corrected. A new unit test runs with `WTF_CSRF_ENABLED = True`.

## R10. Errors

**Decision**: New routes raise `ValidationError` / `ItemNotFoundError` and let
`create_error_handlers` answer (400 / 404 JSON, since every new route is under `/api/`).
A duplicate order create is a `ValidationError` (400) naming the existing order. MCP
tools turn the same exceptions into `ToolError` with the service's message.

## R11. MCP shape

**Decision**: New modules `app/mcp/order_tools.py` (orders, purchases, receiving) and
`app/mcp/attachment_tools.py` (product/purchase attachments, item photos). Small
additions to `product_tools.py` (identifiers, capture, tags, categories, scan) and
`item_tools.py` (active status). Tools call services directly, the same services the
routes call. Money leaves as decimal strings; a JSON number is converted with `str()`
(as `measurement()` does) and validated by `_validate_price`.

`add_attachments` and `add_item_photos` are not refused when some entries fail: their
contract is per-entry outcomes (FR-002). They are refused when no entry was stored and
at least one was refused, with the outcomes in the error details, so an assistant cannot
mistake a total failure for success.

## R12. Item active status

**Decision**: The status route currently does its work inline. Move it to
`InventoryService.set_item_active(ja_id, active)` (`app/mariadb_inventory_service.py`
or the inventory service that route uses) and call it from both the route and the MCP
tool (FR-064).

## R13. Deferred items

DigiKey capture by sales order number and `api_client.py` methods, for the reasons in the
spec's Deferred section.
