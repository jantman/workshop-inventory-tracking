# Data Model: 072

One Alembic revision, `b1a0c0d10012` (down revision `b1a0c0d10011`), adds everything
below. The ORM in `app/database.py` must match it column for column: the unit suite
builds its schema with `create_all`.

## New table `order_details`

Order-level facts for one order. An order is still the purchases sharing `vendor` and
`supplier_order_reference`; this row is optional.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | Integer PK | no | autoincrement |
| `vendor` | String(200) | no | as stored on the purchases |
| `order_number` | String(200) | no | the purchases' `supplier_order_reference` |
| `total` | Numeric(10,2) | yes | invoice total as stated |
| `shipping` | Numeric(10,2) | yes | |
| `tax` | Numeric(10,2) | yes | tax or duty |
| `fees` | Numeric(10,2) | yes | other fees |
| `notes` | Text | yes | |
| `date_added` | DateTime | no | `utc_now` |
| `last_modified` | DateTime | no | `utc_now`, onupdate |

Constraints: unique (`vendor`, `order_number`) as `uq_order_details_vendor_number`; check
each money column `IS NULL OR >= 0`.

Relationship: `bundles` → `OrderBundle`, cascade all, delete-orphan, ordered by `id`.

Lifecycle:
- Created when order create, add-lines or edit-order is given any order-level data or
  bundle, and none exists.
- Renamed with the order by `update_order`.
- Deleted in the same session when the order's last purchase is deleted or moved away.
- Cleared values: setting every field to null and bundles to `[]` deletes the row.

## New table `order_bundles`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | Integer PK | no | |
| `order_details_id` | Integer FK `order_details.id` ON DELETE CASCADE | no | indexed |
| `label` | String(100) | no | unique within the order |
| `price` | Numeric(10,2) | yes | price of the whole bundle, `>= 0` |

Constraint: unique (`order_details_id`, `label`) as `uq_order_bundles_label`.

## Changed table `purchases`

| Column | Type | Null | Notes |
|---|---|---|---|
| `bundle_label` | String(100) | yes | names an `order_bundles.label` of this purchase's order |

Rule (service-enforced): a non-null `bundle_label` requires the purchase to be on an
order (`supplier_order_reference` set) whose details carry a bundle with that label.
`Purchase.to_dict()` gains `bundle_label` and `pack_size`/`pack_price` as strings where
decimal.

## Changed behaviour `product_attachments.display_order`

No schema change. New rows take `max + 1`; reads order by `(display_order, id)`; reorder
rewrites `0..n-1`.

## Shapes returned by the API and MCP

All money is a decimal string or null. Dates are ISO 8601.

**OrderSummary**: `vendor`, `order_number`, `order_date`, `line_count`,
`outstanding_count`, `status` (`open` | `complete`).

**OrderDetail**: OrderSummary plus `order_reference`, `details` (null, or `{total,
shipping, tax, fees, notes, bundles: [{label, price}]}`), `lines: [OrderLine]`.

**OrderLine** (also used for a purchase): `purchase_id`, `line_number`, `product`
(`{product_id, code, description}`), `quantity`, `unit_price`, `pack_size`, `pack_price`,
`bundle_label`, `vendor`, `order_number`, `order_reference`, `vendor_item_id`,
`listing_title`, `listing_url`, `notes`, `order_date`, `received_date`,
`attachment_count`.

**Attachment**: `attachment_id`, `filename`, `content_type`, `size`, `display_order`,
`photo_id`, `url` (`/api/photos/<photo_id>`), `download_url`
(`/api/photos/<photo_id>/download`).

**EntryOutcome** (add attachments / item photos): `index`, `source` (the URL, or the
filename), `outcome` (`stored` | `duplicate` | `refused`), `reason` (refused only),
`attachment` or `photo` (stored only).

**ReceiveResult**: `received` (count newly received), `skipped` (already received),
`lines: [{purchase_id, received: bool, count_set: int|null, moved_to: {location,
sub_location}|null}]`, and `products` touched (`product_summary` shapes).
