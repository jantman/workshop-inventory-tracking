# Implementation Plan: Honest Attachment Size Limit

**Branch**: `robot-army/issue-232-attachments-between-16-mb-and-the-20-mb` | **Date**: 2026-12-13 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/074-honest-attachment-size-limit/spec.md`

## Summary

A file under the 20 MB application limit can fail at the database with a raw driver
error, for two reasons: the server's `max_allowed_packet` and the `MEDIUMBLOB` column
that holds the original. `PhotoService` learns the server's packet size, derives an
effective limit from it, and refuses an oversize file with a `ValueError` (which every
caller already turns into a 400 or a tool refusal) before anything is sent. A second,
exact check on the statement about to be sent catches the content-dependent cases the
advertised number cannot. An Alembic revision widens `photos.original_data` to
`LONGBLOB`. The upload control reads the effective limit from the page; the deployment
guide documents `max_allowed_packet=64M`.

## Technical Context

**Language/Version**: Python 3.13; a little browser JavaScript (no build step)

**Primary Dependencies**: Flask 3.1, SQLAlchemy 2.0, PyMySQL, Alembic. No new packages.

**Storage**: MariaDB 11.8. One schema change: `photos.original_data` `MEDIUMBLOB` → `LONGBLOB`.

**Testing**: `nox -s tests` (SQLite, network blocked) and `nox -s e2e` (MariaDB
testcontainer locally, service container in CI)

**Target Platform**: Linux, gunicorn in Docker, on a home LAN

**Project Type**: Server-rendered web application with a JSON API and an MCP server

**Performance Goals**: None. The exact check counts seven byte values over at most
20 MB per upload, which is milliseconds beside the upload itself.

**Constraints**: No file the server can store today may be refused (FR-005). No new
configuration setting. Reading the server's setting must never stop the application
starting (FR-008).

**Scale/Scope**: One service class, one migration, one context processor, one script,
three documents, two test files plus edits to existing ones.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Assessment |
|-----------|------------|
| I. Simplicity First | Pass. The limit is two class attributes and three small functions in the module that already owns the limit. No setting, no new module, no abstraction. The two-step check (advertised limit, then exact statement size) is justified in research R3: one number cannot be both honest and not refuse files that fit. |
| II. Layered Architecture | Pass. The logic lives in `PhotoService`; routes are untouched apart from a context processor that exposes one number to templates. |
| III. Exact Numerics | Not applicable: byte counts are integers. Sizes are formatted for display with integer arithmetic, no `float`. |
| IV. Test Discipline | Pass. Unit tests cover the three ways in with a mocked packet size; an e2e-marked test against real MariaDB covers the boundary and an 18 MB round trip. No browser waits are added. |
| V. MariaDB Is the Source of Truth | Pass. The column change is an Alembic revision with a downgrade that refuses rather than truncates, exercised against a real server (quickstart). |
| VI. Item Lifecycle | Not touched. |
| Operating context | Pass. The refusal is validation for correctness, not hardening. |

Post-design re-check: unchanged. No violations, so Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

`specs/074-honest-attachment-size-limit/`: `spec.md`, `plan.md`, `research.md`,
`data-model.md`, `quickstart.md`, `contracts/size-refusal.md`, `tasks.md` (from
`/speckit-tasks`).

### Source Code

Files a contributor edits for this feature:

- `app/photo_service.py`: packet reading, effective limit, both checks, messages
- `app/database.py`: `original_data` column type
- `migrations/versions/`: one new revision
- `app/__init__.py`: read the setting at startup; context processor for the limit
- `app/services/listing_images.py`: use the effective limit when skipping fetched files
- `app/templates/base.html`, `app/static/js/photo-manager.js`: the upload control's limit (the handheld base template extends `base.html`)
- `tests/test_database.py`: test server at the documented packet size
- `tests/unit/test_file_size_limit.py`, `tests/e2e/test_file_size_limit.py`: new
- `docs/deployment-guide.md`, `docs/user-manual.md`, `docs/troubleshooting-guide.md`

**Structure Decision**: The existing layout. Nothing new but the two test files and the
migration.

## Complexity Tracking

No violations.
