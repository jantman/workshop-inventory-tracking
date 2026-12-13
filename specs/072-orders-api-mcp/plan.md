# Implementation Plan: JSON API and MCP Tools for Orders, Attachments and Receiving

**Branch**: `robot-army/issue-229-json-api-and-mcp-tools-for-orders` | **Date**: 2026-12-13 |
**Spec**: [spec.md](spec.md)

## Summary

Add the purchasing, receiving and attachment halves of the app to the JSON API and the
MCP server. New service operations on `CatalogService` create a whole order (optionally
with inline products) in one transaction, add lines, store optional order-level data and
bundles, and receive lines with an optional shelf count and location in one transaction.
`PhotoService` gains reorder and purchase dedupe; the existing listing fetcher gains a
per-entry intake for URLs, base64 and uploads. Thin CSRF-exempt JSON routes and MCP
tools sit over those services. The order page shows order-level data. Details:
[research.md](research.md), [data-model.md](data-model.md), [contracts/](contracts/).

## Technical Context

**Language/Version**: Python 3.13

**Primary Dependencies**: Flask 3.1, SQLAlchemy 2.0 (legacy `Query` style), Alembic,
Flask-WTF (CSRF), `requests` (existing fetcher). No new dependency.

**Storage**: MariaDB; one Alembic revision (`b1a0c0d10012`) adding `order_details`,
`order_bundles` and `purchases.bundle_label`.

**Testing**: `nox -s tests` (pytest, SQLite via `create_all`, network blocked; HTTP
mocked), `nox -s e2e` (Playwright, MariaDB container), screenshots via
`nox -s screenshots_headless`.

**Target Platform**: Linux server on a home LAN.

**Project Type**: Server-rendered Flask web app with JSON API and MCP endpoint.

**Performance Goals**: None beyond the existing app; an order is tens of lines.

**Constraints**: All-or-nothing writes for create, add-lines and receive; Decimal money;
web and API share one service method per operation.

**Scale/Scope**: ~28 MCP tools, ~20 JSON routes, 2 tables, 1 column, 1 template change.

## Constitution Check

| Principle | How this plan complies |
|---|---|
| I. Simplicity | No new service class, no new dependency, no abstraction for one caller. Order stays derived; the new table holds only facts that have nowhere else to live. DigiKey capture and api_client methods deferred rather than built speculatively. |
| II. Layers | Routes and MCP tools stay thin over `CatalogService` / `PhotoService` / inventory service; no ORM queries in routes or tools. The item status route's inline logic moves into the service (R12). |
| III. Exact numerics | All money is `Numeric(10,2)` and `Decimal` via `_validate_price` (which refuses floats); MCP converts JSON numbers with `str()`. |
| IV. Tests through nox | Unit tests per service method, route and tool, including refusals; CSRF test with CSRF enabled; e2e for the order page change follows CLAUDE.md waiting rules; screenshots regenerated. |
| V. MariaDB + Alembic | One reversible revision matching the ORM; downgrade drops FK/index-bearing table before its parent. |
| VI. Item history | Item writes touched: only active status, moved into the service unchanged in behaviour; photos do not touch item rows. |
| Threat model | No auth added. CSRF exemptions follow the existing JSON API pattern, which the threat model allows; HTML forms stay protected. URL fetching keeps the existing fetcher's bounds (timeout, size, type), no SSRF layer. |

Result: pass, no violations. Re-checked after design: pass.

## Project Structure

### Documentation (this feature)

`specs/072-orders-api-mcp/`: spec, plan, research, data-model, quickstart, contracts/,
tasks.

### Source Code

Files changed:

- `app/database.py`: `OrderDetails`, `OrderBundle`, `Purchase.bundle_label`.
- `migrations/versions/b1a0c0d10012_add_order_details_and_bundles.py`.
- `app/catalog_service.py`: `_purchase_columns`, product validate/insert split,
  `record_order`, `add_order_lines`, order details helpers, `get_order`, `list_orders`,
  generalized `_receive_lines`, `receive_order`, `receive_purchase_lines`, bundle checks
  in `update_purchase`, details carry in `update_order`, orphan cleanup in
  `delete_purchase` / `update_purchase`.
- `app/photo_service.py`: `reorder_attachments`, `upload_purchase_attachment_if_new`,
  `max + 1` display order, `(display_order, id)` reads.
- `app/services/listing_images.py`: `fetch_file`, `add_files`.
- `app/mariadb_inventory_service.py` (or the service the status route uses):
  `set_item_active`.
- `app/product/routes.py`, `app/main/routes.py`: new and extended JSON routes.
- `app/mcp/order_tools.py`, `app/mcp/attachment_tools.py` (new); `product_tools.py`,
  `item_tools.py`, `tools.py` (shapes), `routes.py` (import new modules).
- `app/templates/product/order.html`: order-level data and bundle column.
- Tests under `tests/unit/` and `tests/e2e/`; `docs/user-manual.md`, `README.md`,
  screenshots.

**Structure Decision**: existing single Flask app layout; no new packages.

## Delivery order

1. Storage: ORM + migration.
2. Services and their unit tests (orders, receive, attachments, item status).
3. JSON routes + CSRF test; MCP tools + workflow test (independent of each other).
4. Order page UI + e2e + screenshots; docs.

## Complexity Tracking

None.
