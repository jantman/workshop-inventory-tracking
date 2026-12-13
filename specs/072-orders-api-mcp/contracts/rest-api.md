# REST API contract: 072

Every route below is JSON, under `/api/`, and `@csrf.exempt`. Shapes are
[data-model.md](../data-model.md)'s. Errors come from the central handlers: 400 for a
`ValidationError` (`message`, `details.field`), 404 for `ItemNotFoundError`. Successful
writes answer `{"success": true, ...}`; creates answer 201.

Being exempt, a JSON write refuses any request that is not `application/json`, an
empty body included (400), since a cross-site page can send a form or `text/plain`
body without a preflight. The attachment and item-photo uploads' multipart branch is
the web pages' and is still CSRF-checked. Whole-number inputs refuse JSON booleans and
numbers with a fraction rather than truncating them. A date-time with an offset is
converted to local time. An order number cannot contain `/` (it could never be
addressed again).

Orders are addressed by vendor and order number the way the order page is:
`/api/orders/<path:vendor>/<order_number>`.

## Attachments

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/products/<id>/attachments` | | `{attachments: [Attachment]}` in display order; 404 unknown product |
| GET | `/api/purchases/<id>/attachments` | | same, for a purchase |
| POST | `/api/products/<id>/attachments` | multipart `file` (one or more), **or** JSON `{urls: [str], files: [{filename, content_base64, content_type?}]}` | 201 `{results: [EntryOutcome], attachments: [Attachment]}` when anything stored; 400 when nothing stored and something refused, with `results`; 200 when every entry was a duplicate |
| POST | `/api/purchases/<id>/attachments` | same | same |
| PUT | `/api/products/<id>/attachments/order` | `{attachment_ids: [int]}` | `{attachments: [Attachment]}` |
| PUT | `/api/purchases/<id>/attachments/order` | same | same |
| DELETE | `/api/attachments/<attachment_id>` | | 204 (existing) |

Multipart with a single file keeps today's answer fields (`attachment`) alongside the new
ones, so the product page's upload script is unaffected.

## Orders

| Method | Path | Body / query | Answer |
|---|---|---|---|
| GET | `/api/orders` | `?status=open\|complete&vendor=` | `{orders: [OrderSummary]}` |
| POST | `/api/orders` | `{vendor, order_number, order_date?, order_reference?, details?, lines: [Line]}` | 201 `{order: OrderDetail}` |
| GET | `/api/orders/<vendor>/<number>` | | `{order: OrderDetail}`; 404 no lines |
| PATCH | `/api/orders/<vendor>/<number>` | `{order_number?, order_date?, order_reference?, details?}` | `{order: OrderDetail}` |
| POST | `/api/orders/<vendor>/<number>/lines` | `{lines: [Line], details?}` | 201 `{order: OrderDetail}` |
| POST | `/api/orders/<vendor>/<number>/receive` | `{received_date?, lines?: [ReceiveLine]}` (omitted = every outstanding line) | `ReceiveResult` |

**Line**: exactly one of `product` (internal code string or product id int) or
`new_product` (the `add_product` fields); `quantity?`, `unit_price?`, `packs?`,
`pack_size?`, `pack_price?`, `line_number?`, `bundle_label?`, `vendor_item_id?`,
`listing_title?`, `listing_url?`, `notes?`. `packs` above one, or `pack_price`,
needs `pack_size` 2 or more.

**details**: `{total?, shipping?, tax?, fees?, notes?, bundles?: [{label, price?}]}`. On
PATCH, a given key replaces that field; `bundles`, when given, replaces the set
(removing one still referenced by a line is refused). On add-lines, details merge:
fields given are written, and each bundle given is added, or updates the price of the
bundle with that label.

**ReceiveLine**: `{purchase_id, quantity?, count?, location?, sub_location?, notes?}`.
`quantity` and `notes` on a line already received are refused, addressed to the line.

PATCH order `order_number`, `order_date`, `order_reference`: as the web order edit page
(`update_order`); `order_number` defaults to the current one. Omitting `order_date` /
`order_reference` leaves them; null clears.

## Purchases

| Method | Path | Body / query | Answer |
|---|---|---|---|
| GET | `/api/products/<id>/purchases` | | `{purchases: [OrderLine]}` oldest first |
| POST | `/api/products/<id>/purchases` | the `/products/<id>/purchases/new` form fields as JSON, plus `order_line_number?` | 201 `{purchase: OrderLine}` |
| GET | `/api/purchases/<id>` | | `{purchase: OrderLine}` |
| PATCH | `/api/purchases/<id>` | any `update_purchase` field, plus `bundle_label` | `{purchase: OrderLine}` |
| DELETE | `/api/purchases/<id>` | | `{success, attachments_deleted, product_id}` |
| GET | `/api/purchases/outstanding` | | `{purchases: [OrderLine]}` in the Outstanding Products order |
| POST | `/api/purchases/receive` | `{received_date?, lines: [ReceiveLine]}` | `ReceiveResult` |

## Other

| Method | Path | Notes |
|---|---|---|
| POST | `/api/products/<id>/identifiers` | existing; now exempt |
| DELETE | `/api/products/<id>/identifiers/<identifier_id>` | existing; now exempt; 400 for an `INTERNAL` identifier |
| POST | `/api/items/<ja_id>/photos` | existing multipart; now also JSON `{urls, files}` answering `{results, photos}` (201 when anything stored, 400 when nothing; no dedupe) |
| POST | `/api/scan` | existing; now exempt |
| GET | `/api/tags/counts` | `{tags: [{name, count}]}` |
| POST | `/api/tags/rename` | `{old_name, new_name}` → `rename_tag` report fields (`from, to, merged, products`) at the top level |
| POST | `/api/categories/rename` | `{old_path, new_path}` → `rename_category` report fields (`from, to, products, categories`) at the top level |
| PATCH | `/api/inventory/<ja_id>/status` | existing; now through `set_item_active` |
| POST | `/api/capture` | existing JSON path, unchanged |
