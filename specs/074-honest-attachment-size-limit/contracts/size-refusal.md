# Contract: size refusals

No route, tool or response shape is added or changed. What changes is when a size
refusal happens and what its text says. Sizes are in the application's MB
(1,048,576 bytes), one decimal place; the limit is rounded down and the file's size
rounded up, so a refused file never appears equal to the limit.

## Messages

| Case | Text |
|------|------|
| Over the application limit (server allows 20 MB) | `File is 21.3 MB; the largest file allowed is 20.0 MB.` |
| Over a limit lowered by the server | `File is 18.0 MB; the largest file this server can store is 14.5 MB. The database server's max_allowed_packet (16M) is what limits it: set it to 64M and restart the application to allow 20.0 MB.` |
| Under the limit but too large for one statement | `File cannot be stored: it needs 17.2 MB in one database statement and the database server's max_allowed_packet is 16M. Set it to 64M and restart the application.` (`Raise it and restart the application.` when the setting is already 64M or more) |

## Where they appear

| Way in | Result |
|--------|--------|
| `POST /api/products/<id>/attachments`, `POST /api/purchases/<id>/attachments` (JSON or multipart) | That file's entry in `results` is `refused` with the text as `reason`; status and `error` follow the existing intake rules (400 when nothing was stored). |
| `POST /api/items/<ja_id>/photos` (JSON or multipart) | As today for a size refusal: 400 with the text. |
| MCP `add_attachments`, `add_item_photos` | The file's outcome is `refused` with the text as the reason. |
| Web upload controls | The server's text is shown. `PhotoManager` (photos) also states the limit and pre-checks against it before sending; the attachment control states no limit and does not pre-check. |
| Capture (fetched listing images and PDFs) | Counted as skipped, as an over-size file is today. |

## Startup log

One `WARNING` per process when the server's value lowers the limit:

`Database max_allowed_packet is 16M: files larger than 14.5 MB will be refused. Set max_allowed_packet=64M on the database server and restart to allow 20.0 MB.`

Nothing is logged at warning level when the full limit is available or the value
cannot be read (the latter is logged at info).

## Page contract

`base.html`, and so every page including the handheld ones, carries `<meta name="max-upload-bytes" content="<effective limit in bytes>">`.
