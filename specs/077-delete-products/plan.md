# Implementation Plan: Delete a Product

**Spec**: [spec.md](spec.md)

## Summary

`CatalogService.delete_product` does the work for all three entry points, as
`delete_purchase` does for a purchase. No schema change.

- **Service**: lock the product row, refuse when it has a purchase, take a snapshot, delete
  it, then delete the photos nothing else uses. The lock stops a purchase being added
  between the check and the delete, which the cascade would silently remove. The photo
  rule is moved out of `delete_purchase` into a helper both call.
- **Refusal**: `ValidationError`, so the API answers 400 and the MCP tool a tool error
  through the existing handlers.
- **UI**: `GET`/`POST /products/<id>/delete`, following `/purchases/<id>/delete`, and a
  Delete button on the product page.
- **API**: `DELETE /api/products/<id>`.
- **MCP**: `delete_product`, marked destructive.
- **Scan**: an internal code no product carries resolves to `search` instead of `create`.
  The product list looks the code up and says so above the table, whatever else matches.

## Constitution check

Simplest thing that meets the request: no archive state, no merge, no migration. Deleting
purchase history is never a side effect.

## Tests

- `tests/unit/test_product_delete.py`: service, page and API.
- `tests/unit/test_mcp_product_tools.py`: the tool and its guard.
- `tests/unit/test_scan_resolution.py`, `test_scan_routes.py`: the unknown code.
- `tests/e2e/test_product_delete.py`: the page, on MariaDB, where the cascades and the
  foreign keys are real.

## Release

Version 2.12.0 → 2.13.0 in the same places as feature 076.
