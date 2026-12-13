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
