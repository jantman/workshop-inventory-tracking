# MCP tools contract: 072

Conventions are 070's (`app/mcp/tools.py`): input schemas with
`additionalProperties: false`, `ToolError` refusals carrying the service's message,
products by `code` or `product_id`, money as decimal strings out and strings or numbers
in. Shapes are [data-model.md](../data-model.md)'s.

`RO` = `read_only`, `ID` = `idempotent`, `DS` = `destructive`.

`POST /mcp` refuses a request that is not `application/json` (415) or whose `Origin`
header is present and is not the server's own host (403); a request with no `Origin`
(a CLI MCP client) is allowed.

## Attachments and photos (`app/mcp/attachment_tools.py`)

| Tool | Marks | Input | Result |
|---|---|---|---|
| `add_attachments` | | `product` (code/id) **or** `purchase_id`; `urls?`, `files?: [{filename, content_base64, content_type?}]` (at least one entry) | `{results: [EntryOutcome], attachments}`; refused when nothing stored and something refused |
| `list_attachments` | RO | `product` or `purchase_id` | `{attachments}` |
| `delete_attachment` | DS | `attachment_id` | `{deleted: attachment_id}` |
| `reorder_attachments` | ID | `product` or `purchase_id`; `attachment_ids` (full order, first = primary) | `{attachments}` |
| `add_item_photos` | | `ja_id`; `urls?`, `files?` | `{results, photos}`; each photo `{item_photo_id, photo_id, filename, content_type, size, display_order, url, download_url}` |
| `list_item_photos` | RO | `ja_id` | `{photos}` |
| `delete_item_photo` | DS | `item_photo_id` | `{deleted}` |
| `copy_item_photos` | | `source_ja_id`, `target_ja_ids` | the copy report |

## Orders, purchases, receiving (`app/mcp/order_tools.py`)

| Tool | Marks | Input | Result |
|---|---|---|---|
| `record_order` | | `vendor`, `order_number`, `order_date?`, `order_reference?`, `details?`, `lines` | `{order}` |
| `add_order_lines` | | `vendor`, `order_number`, `lines`, `details?` (merges: fields given written, bundles given added or re-priced by label) | `{order}` |
| `list_orders` | RO | `status?` (`open`/`complete`), `vendor?`, paging | paged `{orders}` |
| `get_order` | RO | `vendor`, `order_number` | `{order}` |
| `edit_order` | ID | `vendor`, `order_number`, `new_order_number?`, `order_date?`, `order_reference?`, `details?` (`bundles` replaces the set) | `{order}` |
| `receive_order` | | `vendor`, `order_number`, `received_date?`, `lines?` (omitted = all outstanding) | ReceiveResult |
| `receive_purchases` | | `received_date?`, `lines` | ReceiveResult |
| `list_outstanding_purchases` | RO | `vendor?`, paging | paged `{purchases}` |
| `list_purchases` | RO | product `code` or `product_id` | `{purchases}` |
| `record_purchase` | | product, `vendor`, purchase fields (`order_number`, `line_number`, ...), pack fields | `{purchase}` |
| `edit_purchase` | ID | `purchase_id`, fields incl. `order_number`, `line_number`, `bundle_label` (absent = leave, `""`/null = clear; clearing `received_date` does not undo the count, so receiving again counts twice) | `{purchase}` |
| `delete_purchase` | DS | `purchase_id` | `{deleted, attachments_deleted}` |

Line, details and ReceiveLine objects are the REST contract's.

## Products, items, lookups (existing modules)

| Tool | Module | Marks | Input |
|---|---|---|---|
| `add_product_identifier` | product_tools | | product, `type`, `value`, `vendor?` |
| `remove_product_identifier` | product_tools | DS | product, `identifier_id` (refused for `INTERNAL`) |
| `capture_listing` | product_tools | | `url`, `description?`, `unit_price?`, `quantity?`, `order_date?`, `vendor?`, `vendor_item_id?`, `listing_title?`, `manufacturer?`, `manufacturer_part_number?`, `acknowledged_duplicate_of?`, `attach_to?` |
| `resolve_scan` | product_tools | RO | `scan` |
| `list_tags` | product_tools | RO | |
| `rename_tag` | product_tools | ID | `old_name`, `new_name` → the report fields at the top level |
| `rename_category` | product_tools | ID | `old_path`, `new_path` → the report fields at the top level |
| `set_item_active` | item_tools | ID | `ja_id`, `active` |

`capture_listing` raises `ToolError` with `details: {assessment}` when the capture needs a
decision (the JSON route's 409).

`get_product` identifiers now carry `identifier_id`; `list_purchases` is the full history.

`record_purchase` and `edit_purchase` take `order_number` and `line_number` (OrderLine's
names); the REST purchase routes take `supplier_order_reference` and `order_line_number`.
