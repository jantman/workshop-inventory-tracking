# REST contract: attachment upload

Changes to `specs/072-orders-api-mcp/contracts/rest-api.md`. Everything not stated here
is as 072 left it.

| Method | Path | Body | CSRF token |
|---|---|---|---|
| POST | `/api/products/<id>/attachments` | multipart `file` (one or more) | **not required** (was required) |
| POST | `/api/products/<id>/attachments` | JSON `{urls, files}` | not required (unchanged) |
| POST | `/api/purchases/<id>/attachments` | multipart `file` (one or more) | **not required** (was required) |
| POST | `/api/purchases/<id>/attachments` | JSON `{urls, files}` | not required (unchanged) |
| POST | `/api/items/<ja_id>/photos` | multipart `file` or `photo` | required (unchanged) |

Multipart answers are unchanged: 201 `{success, results, attachments}` when anything was
stored, plus `attachment` when exactly one file was sent and stored; 400 with `error`
when nothing was stored and something was refused, or when no `file` part has a
filename; 200 when every file was a duplicate; 404 for an unknown product or purchase.

A token sent anyway (the product page sends `X-CSRFToken`) is ignored.
