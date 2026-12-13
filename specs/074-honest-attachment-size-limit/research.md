# Research: Honest Attachment Size Limit

Measurements were taken on 2026-12-13 against a throwaway `mariadb:11.8` container
with PyMySQL and SQLAlchemy at the application's versions, inserting a thumbnail, a
medium rendition and an original in one statement as `PhotoService` does.

## R1. What actually limits a stored file

| Original | `max_allowed_packet` 16 MiB (default) | 64M |
|----------|----------------------------------------|-----|
| 11.4 MB  | stored | stored |
| 15.9 MB  | `2013 Lost connection` | stored |
| 16.5 MB  | `2013 Lost connection` | `1406 Data too long for column` |
| 18.0 MB  | `2006 server has gone away` | `1406 Data too long for column` |

- **Decision**: treat two caps, not the one the issue names. The packet size is
  handled by a derived limit (R2, R3); the column is handled by widening it (R5).
- **Rationale**: `photos.original_data` is `MEDIUMBLOB`, at most 16,777,215 bytes, so
  with the packet raised a file over 16 MiB still fails, with a different raw error.
- PyMySQL's own `max_allowed_packet` connect argument only bounds `LOAD LOCAL INFILE`
  and is not involved: 15.9 MB stored at 64M with the driver's default.

## R2. Why the usable size is below the packet size

One `INSERT INTO photos` carries all three renditions, and PyMySQL sends parameters
inline, escaping seven byte values (`\0`, `\n`, `\r`, `\x1a`, `"`, `'`, `\`) with a
backslash each. Compressed data (JPEG, most PDFs) hits those about 7/256 of the time,
so it grows about 2.7%; a file of zero bytes doubles.

- **Decision**: compute the statement's size exactly: for each blob, its length plus
  the count of those seven byte values, plus a fixed 64 KiB allowance for the SQL
  text and the other columns.
- **Alternatives considered**: calling `pymysql.converters.escape_bytes` and taking
  its length. Rejected: it builds a second 20 MB string per blob, and it ties the
  service to the driver in a unit suite that runs on SQLite. Seven `bytes.count` calls are cheap
  and the e2e boundary test (R6) fails if the driver's escaping ever changes.

## R3. One number or two checks

A single advertised limit cannot be both things the spec asks for. Sized for the
worst case (every byte doubled) it would be under 8 MB on a default server and refuse
the 11.4 MB PDF that stores today (FR-005). Sized for the typical case it lets a
pathological file through to a driver error (FR-004).

- **Decision**: both.
  1. **Advertised limit**, shown in the UI and used for the first refusal:
     `min(20 MB, (packet − 1 MiB) × 100 / 103)`. The 1 MiB covers the medium
     rendition, the thumbnail and the statement; 3% covers typical growth. On a
     default server that is 14.5 MB; at 64M it is the full 20 MB.
  2. **Exact check** on the three blobs just before the insert (R2). It refuses only
     what would truly fail, with the same kind of message.
- **Floor**: for a very small packet the formula would go to zero or below, so the
  advertised limit is never less than a quarter of the packet. The exact check still
  decides.
- **At 64M** the worst case fits: 2 × 20 MB for the original plus the renditions is
  under 64 MiB, so FR-007 holds for any content whose renditions are generated.

## R4. Reading the setting, and when

Production builds a `MariaDBStorage` per request, so there is no long-lived engine to
ask at startup.

- **Decision**: a classmethod on `PhotoService` reads `SELECT @@max_allowed_packet`
  from an engine and caches it on the class. `create_app` calls it once with a
  short-lived engine (skipped under `TESTING` and when no database URI is set);
  `PhotoService.__init__` calls it if it has not succeeded yet. The warning is logged
  by that classmethod, once per process.
- **Rationale**: "at startup" is the owner's choice and gives the log line early. The
  fallback in `__init__` covers a database that was down when the application
  started; without it the limit would silently stay at 20 MB until a restart.
- A non-MySQL dialect (SQLite in the unit suite) has no such setting: the value stays
  unknown and the 20 MB limit applies.
- The session value of `max_allowed_packet` is fixed when a connection opens and a
  changed global reaches only new connections, so "restart to notice" is accurate.

## R5. Widening the column

- **Decision**: one Alembic revision, `ALTER TABLE photos MODIFY COLUMN original_data
  LONGBLOB NOT NULL`; the model's MySQL variant changes to match. The downgrade counts
  rows whose original is over 16,777,215 bytes and raises with that count if there
  are any; otherwise it modifies the column back.
- **Rationale**: under strict mode MariaDB would itself refuse a narrowing that
  truncates, but with a message about a column rather than about what to do. Counting
  first costs one query and makes the refusal explicit (Principle V, FR-006).
- `medium_data` and `thumbnail_data` are not widened; they are derived renditions.
- **Found, not fixed**: when PDF rendering is unavailable or fails, `_process_pdf`
  returns the original bytes for all three renditions, and `thumbnail_data` is a
  64 KiB `BLOB`. Such a PDF over 64 KiB fails with a raw 1406 today and will after
  this change (the exact check does catch the packet side of it). It is a separate
  defect from the issue and is reported in the pull request rather than folded in.

## R6. Tests

- **Unit** (`tests/unit/test_file_size_limit.py`, SQLite): the limit formula; the
  messages; with the class's packet value patched small, a file between that and
  20 MB is refused with the validation message through the JSON API, the MCP
  `add_attachments` tool, the multipart web upload and the item photo upload; the
  exact check refuses a zero-filled file that is under the advertised limit; an
  unreadable setting leaves 20 MB. These fail on 2.10.0, where the file is accepted
  (SQLite stores it) and no such message exists.
- **Real MariaDB** (`tests/e2e/test_file_size_limit.py`, marked `e2e`, no browser):
  - an 18 MB attachment posted to the live server is stored and downloads identical
    (fails on 2.10.0 with 1406);
  - with the global packet set to 4M and a fresh engine, the largest file the exact
    check accepts is stored, and one over the advertised limit is refused with the
    message and the next query works. This is the test that pins the arithmetic in
    R2 to the real server.
- **Test database**: the session fixture in `tests/test_database.py` sets
  `max_allowed_packet` to 64M as root, locally and in CI, so the e2e server runs as
  the deployment guide says to run it. The 4M test restores 64M when it finishes.
- **Alternatives considered**: starting the testcontainer with
  `--max-allowed-packet`. Rejected: a GitHub Actions service container takes no
  command arguments, and one mechanism for both is simpler than two.

## R7. Connection pool

Checked, as the issue asked: after each failed insert in R1 the next query on a pool
of one connection succeeded. SQLAlchemy classifies 2006 and 2013 as disconnects and
replaces the connection, and `pool_pre_ping` is already on. No change.

## R8. Where the limit is shown

- `photo-manager.js` hard-codes 20 MB in its pre-check, its hint and its error.
  **Decision**: a context processor provides the effective limit; `base.html` (which the
  handheld base extends) puts it in a `<meta name="max-upload-bytes">`; the script reads it, falling back to
  20 MB. At the full limit the rendered text is unchanged, so documentation
  screenshots do not change.
- `product-attachments.js` has no client-side size check; the server's refusal is
  already shown on the page. Unchanged.
- The capture extension's 20 MB skip is unchanged (spec, Assumptions).
