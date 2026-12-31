# Feature Specification: Delete a Product

**Feature Branch**: `077-delete-products`

**Created**: 2026-12-31

**Status**: Implemented

**Input**: Add support for deleting products through the web UI, the API and the MCP
tools. First asked for in issue #56, item 6: "There needs to be a way to delete products
that were accidentally added and shouldn't have been."

## Background

A product created by mistake, or twice under two listings, is permanent. Features 007, 032
and 070 each put product deletion out of scope without a reason against it. The schema
already cascades from a product to everything it owns, except the photo files.

## Clarifications

### Session 2026-12-31

- Q: Hard delete, or an archived state? → A: Hard delete.
- Q: A product with purchases? → A: Refused, with no override. Delete the purchases first.
- Q: A product with attachments, a count or a stock flag? → A: Deleted, after the
  confirmation lists them.
- Q: The UI confirmation? → A: A page, as for purchases.
- Q: What guards the MCP tool? → A: It requires both the product ID and the internal
  code, and they must name the same product.
- Q: A label or link of a deleted product? → A: "No product carries this code"; deleted
  codes are not remembered.

## User Scenarios & Testing

### User Story 1 - Delete a duplicate from its page (Priority: P1)

1. **Given** a product with no purchases, **When** the operator chooses Delete on its page,
   **Then** a confirmation page names it and lists what goes with it: identifiers,
   attached files, specifications, tags, the count and the stock flag.
2. **Given** that page, **When** the operator confirms, **Then** the product is gone and
   the product list says what was deleted, identifiers included.
3. **Given** that page, **When** the operator cancels, **Then** nothing has changed.
4. **Given** a product with purchases, received or not, **When** the operator chooses
   Delete, **Then** the page says why it cannot be deleted and offers no button to do it.
5. **Given** a product already deleted in another tab, **When** its deletion is confirmed,
   **Then** the operator is told it no longer exists.

### User Story 2 - Delete through the API and MCP (Priority: P1)

1. **Given** a product with no purchases, **When** `DELETE /api/products/<id>` or the
   `delete_product` tool is called, **Then** it is deleted and the answer describes the
   deleted product, so an identifier can be added to another product afterwards.
2. **Given** a product with purchases, **Then** both refuse and change nothing.
3. **Given** a product ID and an internal code of two different products, **When**
   `delete_product` is called, **Then** it is refused and neither product changes.

### User Story 3 - Scan the label of a deleted product (Priority: P2)

1. **Given** a label whose internal code no product carries, **When** it is scanned,
   **Then** the operator is told that no product carries that code. The Add Product form
   does not open: it cannot store an internal code, and would file it as a part number.

## Requirements

- **FR-001**: Deleting a product removes its identifiers, specifications, tag links and
  attachments, in one transaction. Tags themselves stay.
- **FR-002**: A photo goes only when no other product, purchase or item uses it.
- **FR-003**: A product with any purchase is not deleted, by any route. The rule is
  enforced in the service, in the same transaction as the delete.
- **FR-004**: The confirmation page and the answers of the API and the tool state what goes.
- **FR-005**: `delete_product` requires `product_id` and `code`, and a mismatch does not
  reveal the right code.
- **FR-006**: The identifiers of a deleted product are free to be added to another product.
- **FR-007**: A scan of an internal code no product carries resolves to a search, and the
  search page says that no product carries the code.
- **FR-008**: Version 2.13.0 (MINOR: a new feature, no migration).

## Out of Scope

- Merging duplicates, and moving identifiers as part of a delete.
- Undo. The only way back is a database backup.
- Deleting several products at once, and deleting from the handheld screens.
