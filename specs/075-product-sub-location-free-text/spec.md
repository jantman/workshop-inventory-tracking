# Feature Specification: Item-shaped Product Sub-locations

**Feature Branch**: `fix/issue-235-product-sub-location`

**Created**: 2026-12-20

**Status**: Implemented

**Input**: GitHub issue #235, "Product Move: sub-locations like "M8" are rejected as "two
locations in a row"". The issue body is the feature description.

## Background

On the product Move page (desktop and handheld, both driven by `ProductMoveManager`),
scanning a product code, then a location (`FastenerBins`), then a sub-location `M8`
shows "Received two locations in a row. Did you forget to scan a Product Code?" and the
sub-location is lost.

`ProductMoveManager.isLocation()` accepts anything as a location while one is expected,
but in every other state defers to the inventory-item rule (`^M[0-9]`, `^T-?[0-9]`,
exactly `Other`). In the `id_or_sub_location` state that rule classifies `M8` as a
location. Product locations and sub-locations are free text, so the item rule does not
describe them, and metric fastener bins (`M3` … `M10`) cannot be scanned as
sub-locations at all.

## User Scenarios & Testing

### User Story 1 - Scan an item-shaped sub-location for a product (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a product code and then a location have been scanned, **When** `M8` is
   scanned, **Then** it becomes that move's sub-location and no warning is shown.
2. The same holds for `T-3`, `Other`, and any other text that is not a product code or
   a JA ID.
3. **Given** the move above is executed, **Then** the product's sub-location is `M8`.

### User Story 2 - The item Move page is unchanged (Priority: P1)

1. **Given** a JA ID and a location on Move Items, **When** an item-shaped location is
   scanned, **Then** "two locations in a row" is still shown and it is not taken as the
   sub-location.

## Requirements

- **FR-001**: On the product Move page, in state `id_or_sub_location`, any input that is
  neither a product code nor a JA ID is classified as a sub-location.
- **FR-002**: Product codes and JA IDs keep their current handling in that state (next
  product; refusal pointing at Move Items).
- **FR-003**: The inventory item Move page's classification is unchanged.
- **FR-004**: Other product-page states are unchanged.
- **FR-005**: The user manual's Move Products section describes the new behavior.
- **FR-006**: Version 2.11.1 (PATCH: bug fix), so merging cuts a release.

## Trade-off (accepted in the issue)

An accidental second location scan on the product page is now taken as the sub-location
instead of warning. Product locations have no recognizable format, so the warning cannot
be kept without also refusing legitimate sub-locations. The queue shows the
sub-location before anything is executed.
