# Tasks: JSON API and MCP Tools for Orders, Attachments and Receiving

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/)

**Tests**: required (issue #229 acceptance criteria; Constitution IV). Unit tests use the
`tests/conftest.py` fixtures; MCP tests use `tests/unit/mcp_helpers.py`. Run through nox
only.

## Phase 1: Setup

- [X] T001 Add `OrderDetails`, `OrderBundle` and `Purchase.bundle_label` (plus `bundle_label` in `Purchase.to_dict`) to `app/database.py` per data-model.md
- [X] T002 Add Alembic revision `b1a0c0d10012` (down `b1a0c0d10011`) in `migrations/versions/b1a0c0d10012_add_order_details_and_bundles.py`, columns identical to T001, downgrade drops `order_bundles` before `order_details`, then the column

## Phase 2: Foundational (shared service refactors)

- [X] T003 Extract `_purchase_columns(...)` from `record_purchase` / `record_purchase_with_pack` in `app/catalog_service.py` (R3); existing callers unchanged in behaviour
- [X] T004 Split `create_product` into validation and `_insert_product(session, ...)` in `app/catalog_service.py` (R4)
- [X] T005 Extract `_validated_destination(location, sub_location)` from `move_product` in `app/catalog_service.py`
- [X] T006 Add order details helpers in `app/catalog_service.py`: `_validate_order_details(details)` (money via `_validate_price` with the field named, bundle labels unique and non-blank), `_write_order_details(session, vendor, number, details, replace)`, `_drop_orphaned_order_details(session, vendor, number)`, `_check_bundle_label(session, vendor, number, label)`
- [X] T007 Run `nox -s tests`; existing purchase/product tests pass unchanged

## Phase 3: US1 Record a whole order (P1)

**Independent test**: 12-line order with details and a bundle is written; retry refused; bad line 7 writes nothing.

- [X] T008 [US1] Implement `CatalogService.record_order(vendor, order_number, order_date, order_reference, lines, details)` and `add_order_lines(vendor, order_number, lines, details)` in `app/catalog_service.py`: validate all lines first with `Line N:` prefixes (R5), product by code/id or inline `new_product`, line numbers default/unique, bundle labels exist, duplicate order refused naming it; one session for products, purchases, details
- [X] T009 [US1] Implement `get_order(vendor, number)` and `list_orders(status, vendor)` in `app/catalog_service.py` (details, bundles, lines with product loaded and attachment counts)
- [X] T010 [US1] Unit tests in `tests/unit/test_order_api_service.py`: create, pack line, defaults, every refusal named and nothing written (including inline products), retry refused, add-lines numbering and collision, details/bundles stored, list/get filters

## Phase 4: US2 Receive with counts and locations (P1)

**Independent test**: receive 5 lines with count+location, 7 later without; counts/ages/locations/flags as specified.

- [X] T011 [US2] Generalize `_receive_lines` to per-line options and add `receive_order(vendor, number, lines, received_date)` / `receive_purchase_lines(lines, received_date)` in `app/catalog_service.py` (R6); `receive_order_lines` / `receive_purchases` keep their signatures and results
- [X] T012 [US2] Unit tests in `tests/unit/test_order_receive_options.py`: count starts tracking and dates now; no count keeps increment-and-age; location move; amended quantity; flag cleared; refusal on any line writes nothing; already-received line; two counts refused; count wins over another line's increment
- [X] T013 [US2] Run existing receive tests (`test_order_receive.py`, `test_bulk_receive.py`, `test_order_bulk_receive.py`, 041 tests) unchanged

## Phase 5: US3 Attachments (P1)

**Independent test**: URL + base64 to a product, one to a purchase, reorder, list.

- [X] T014 [P] [US3] `app/photo_service.py`: `max + 1` display order, `(display_order, id)` reads, `upload_purchase_attachment_if_new`, `reorder_attachments(owner, owner_id, ids)`; `Purchase.attachments` order tie-break in `app/database.py`
- [X] T015 [P] [US3] `app/services/listing_images.py`: extract `fetch_file`, add `add_files(entries, store, timeout)` returning EntryOutcomes (R7); `store_listing_images` behaviour unchanged
- [X] T016 [US3] Unit tests in `tests/unit/test_attachment_intake.py` (HTTP mocked): per-entry outcomes, 404/type/size/bad base64 refusals, dedupe for product and purchase, cap, reorder valid/invalid, gap-safe display order

## Phase 6: US4/US5 Purchases and orders correct (P1/P2)

- [X] T017 [US5] `update_order` carries the details row and accepts `details`; `update_purchase` accepts `bundle_label` and checks it, drops orphaned details when a purchase moves away; `delete_purchase` drops orphaned details — `app/catalog_service.py`
- [X] T018 [US5] Unit tests in `tests/unit/test_order_details_lifecycle.py`: rename carries, last purchase deleted/moved removes row, bundle removal while referenced refused, bundle label checks

## Phase 7: JSON routes (all stories)

- [X] T019 [US1] Order routes in `app/product/routes.py`: `GET/POST /api/orders`, `GET/PATCH /api/orders/<path:vendor>/<order_number>`, `POST .../lines`, `POST .../receive`; all `@csrf.exempt`
- [X] T020 [US4] Purchase routes in `app/product/routes.py`: `GET/POST /api/products/<id>/purchases`, `GET/PATCH/DELETE /api/purchases/<id>`, `GET /api/purchases/outstanding`, `POST /api/purchases/receive`
- [X] T021 [US3] Attachment routes in `app/product/routes.py`: GET lists, POST multipart-or-JSON for product and purchase, PUT order; exempt existing upload/delete
- [X] T022 [US6] Exempt identifiers and `/api/scan`; add `GET /api/tags/counts`, `POST /api/tags/rename`, `POST /api/categories/rename`; fix the `/api/capture` docstring — `app/product/routes.py`
- [X] T023 [US6] `app/main/routes.py`: JSON `{urls, files}` on `POST /api/items/<ja_id>/photos`; status route through new `set_item_active` in the inventory service
- [X] T024 Route tests in `tests/unit/test_order_api_routes.py` and `tests/unit/test_attachment_api_routes.py`; CSRF-enabled test in `tests/unit/test_api_csrf_072.py` covering every new/extended JSON write route and that HTML forms (`/products/<id>/purchases/new`, order edit, order receive) still refuse token-less posts

## Phase 8: MCP tools

- [X] T025 [P] `app/mcp/order_tools.py`: record_order, add_order_lines, list_orders, get_order, edit_order, receive_order, receive_purchases, list_outstanding_purchases, list_purchases, record_purchase, edit_purchase, delete_purchase; shapes in `app/mcp/tools.py`
- [X] T026 [P] `app/mcp/attachment_tools.py`: add_attachments, list_attachments, delete_attachment, reorder_attachments, add_item_photos, list_item_photos, delete_item_photo, copy_item_photos
- [X] T027 `app/mcp/product_tools.py` (add/remove identifier, capture_listing, resolve_scan, list_tags, rename_tag, rename_category) and `app/mcp/item_tools.py` (set_item_active); import new modules in `app/mcp/routes.py`
- [X] T028 Tool tests in `tests/unit/test_mcp_order_tools.py`, `tests/unit/test_mcp_attachment_tools.py`, additions to `tests/unit/test_mcp_product_tools.py` / `test_mcp_item_tools.py`, and the SC-001 end-to-end MCP workflow in `tests/unit/test_mcp_order_workflow.py`; update any tool-count assertion in `test_mcp_protocol.py`

## Phase 9: UI, docs, polish

- [X] T029 Show order-level data and bundles on `app/templates/product/order.html` (details card; bundle column), data from `get_order` in `order_detail` route
- [X] T030 e2e `tests/e2e/test_order_details_072.py`: order with details and bundle shows them; product page shows attachments in reordered order (seeded via API)
- [X] T031 Regenerate screenshots (`nox -s screenshots_headless`), keep only those affected, `nox -s screenshots_verify`
- [X] T032 Docs: `docs/user-manual.md` REST API endpoints, MCP tools tables, "Not offered" list (DigiKey capture stays UI-only), README REST/MCP bullets; American spelling check
- [ ] T033 `nox -s tests` and `nox -s e2e` (detached) pass

## Dependencies

T001–T002 → T003–T007 → US phases (3–6, sequential: same file) → routes (7) and MCP (8) in parallel → 9.

## Parallel opportunities

T014/T015 (different files); Phase 7 and Phase 8 (routes vs `app/mcp/`); T029–T030 with T032.

## MVP

Phases 1–5 plus the order and attachment MCP tools: the triggering workflow.
