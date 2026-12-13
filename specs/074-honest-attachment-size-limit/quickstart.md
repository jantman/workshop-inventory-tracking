# Quickstart: validating the honest size limit

## Automated

```bash
nox -s tests          # unit: formula, messages, three ways in with a mocked packet size
nox -s e2e            # includes tests/e2e/test_file_size_limit.py against real MariaDB
```

Expected: both pass. `tests/unit/test_file_size_limit.py` and
`tests/e2e/test_file_size_limit.py` fail when run against release 2.10.0.

## Migration round trip (real server)

Against a scratch MariaDB 11.8 with the schema at the previous head:

1. `python manage.py db upgrade` — `SHOW COLUMNS FROM photos` reports `longblob` for
   `original_data`; existing rows' `SHA2(original_data, 256)` are unchanged.
2. `python manage.py db downgrade -1` with no row over 16,777,215 bytes — reports
   `mediumblob` again, rows unchanged.
3. Upgrade again, insert a row with a 17 MB original, downgrade — it stops with a
   message giving the number of oversize rows; the column is still `longblob`.

## By hand, on a running instance

1. Server at the default packet size: start the application; the log has the warning
   in [contracts/size-refusal.md](contracts/size-refusal.md). Send an 18 MB PDF to
   `POST /api/products/<id>/attachments`; the reply refuses it with the second
   message in that table. An item's photo control says "Up to 14.5MB each".
2. Set `max_allowed_packet=64M` as the deployment guide describes, restart MariaDB
   and the application: no warning; the same 18 MB PDF is stored and its download
   matches (`sha256sum`).

## Observed (2026-12-13)

Migration round trip on a scratch `mariadb:11.8` started with
`--max-allowed-packet=64M`, schema built by `python manage.py db upgrade`:

| Step | Result |
|------|--------|
| upgrade to `b1a0c0d10013` | `original_data` is `longblob`; a 1,000,000-byte row's SHA-256 recorded |
| downgrade to `b1a0c0d10012` | exit 0; `mediumblob`; the row's SHA-256 unchanged |
| upgrade again, insert a 17,000,000-byte original, downgrade | exit 1: `RuntimeError: Cannot narrow photos.original_data to MEDIUMBLOB: 1 stored file(s) are larger than 16777215 bytes and would be truncated. Delete or export those files first.` Still at `b1a0c0d10013`, `longblob`, both rows' lengths and the first row's SHA-256 unchanged |

`tests/e2e/test_file_size_limit.py`: 4 passed against the MariaDB testcontainer,
including the file placed exactly at a 4M packet size (stored) and the one just past
it (refused by the check; refused by the server with the check removed; next request
fine).
