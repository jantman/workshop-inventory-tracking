# Data Model: Honest Attachment Size Limit

## Schema change

| Table | Column | Before | After |
|-------|--------|--------|-------|
| `photos` | `original_data` | `MEDIUMBLOB NOT NULL` (max 16,777,215 bytes) | `LONGBLOB NOT NULL` |

No other column, index or constraint changes. Existing rows are unchanged in content.
The downgrade refuses while any row's `original_data` is longer than 16,777,215 bytes.

## Values held in the process (not stored)

| Name | Where | Meaning |
|------|-------|---------|
| `MAX_FILE_SIZE` | `PhotoService` class constant | The application limit, 20 × 1024 × 1024. Unchanged. |
| `max_allowed_packet` | `PhotoService` class attribute, `None` until read | The server's value in bytes, read once per process. `None` means unknown or not MariaDB. |
| effective limit | derived on demand | `MAX_FILE_SIZE` when the packet is unknown; otherwise `min(MAX_FILE_SIZE, max((packet − 1 MiB) × 100 // 103, packet // 4))`. |

## Validation rules

1. A file longer than the effective limit is refused (`ValueError`) before processing.
2. After the renditions are made, the statement size (each blob's length plus its
   escaped bytes, plus 64 KiB) must not exceed the packet; otherwise refused
   (`ValueError`). Skipped when the packet is unknown.
3. A refusal stores nothing and leaves the session usable.
