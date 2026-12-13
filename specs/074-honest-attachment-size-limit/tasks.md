# Tasks: Honest Attachment Size Limit

**Input**: Design documents from `/specs/074-honest-attachment-size-limit/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/size-refusal.md, quickstart.md

**Tests**: Included. The spec requires them (FR-011) and the constitution requires
behaviour changes to land with tests.

## Phase 1: Setup

No project setup is needed: no new dependency, directory or tool.

## Phase 2: Foundational (blocks every story)

- [X] T001 In `app/photo_service.py`, add to `PhotoService`: class attribute `max_allowed_packet: Optional[int] = None`; classmethod `read_server_limit(engine) -> None` that returns early unless `engine.dialect.name == 'mysql'`, runs `SELECT @@max_allowed_packet` wrapped in `text(...)`, stores the integer on the class, logs the warning from contracts/size-refusal.md when the effective limit is below `MAX_FILE_SIZE`, and logs at info and leaves the value `None` on any exception; classmethod `effective_max_file_size() -> int` implementing the formula in data-model.md; module helpers `_mb_down(n)`, `_mb_up(n)` (integer arithmetic, one decimal) and `_packet_label(n)` (`16M` style). Type hints on all of them.
- [X] T002 In `app/photo_service.py`, call `read_server_limit(self.engine)` from `PhotoService.__init__` when `PhotoService.max_allowed_packet is None` (research R4).

## Phase 3: User Story 1 - A file too large for this server is refused clearly (P1) 🎯 MVP

**Goal**: An oversize file gets a validation message through every way in, and never reaches the database.

**Independent Test**: `nox -s tests` with `tests/unit/test_file_size_limit.py`: with the packet value patched small, a file between that and 20 MB is refused with the message through the JSON API, MCP `add_attachments`, the multipart web upload and the item photo upload.

- [X] T003 [US1] In `app/photo_service.py`, add `_check_file_size(self, file_data)` raising `ValueError` with the first or second message in contracts/size-refusal.md, and use it in `_validate_upload` and `_validate_attachment_upload` in place of the two `exceeds maximum` checks.
- [X] T004 [US1] In `app/photo_service.py`, add `_check_statement_size(self, *blobs)` (research R2: length plus counts of the seven escaped byte values, plus 64 KiB; no-op when the packet is unknown) raising `ValueError` with the third message; call it in `upload_photo` and `_upload_attachment` after `_process_photo` and before `session.add`, and make both methods re-raise `ValueError` after `rollback()` instead of wrapping it in `RuntimeError`.
- [X] T005 [P] [US1] In `app/services/listing_images.py`, compare fetched files against `PhotoService.effective_max_file_size()` instead of `PhotoService.MAX_FILE_SIZE`, and update the module docstring's "20 MB" wording.
- [X] T006 [US1] Create `tests/unit/test_file_size_limit.py` (author Jason Antman, 2026; fixtures from `tests/conftest.py`): formula cases (unknown packet, 16 MiB, 64 MiB, 1 MiB floor); message text for each of the three cases; exact boundary (at the limit accepted, one byte over refused); with `PhotoService.max_allowed_packet` patched to 1 MiB, a 900 KB PDF/JPEG is refused with the validation message and a 400 through `POST /api/products/<id>/attachments` as JSON base64 and as multipart, through MCP `add_attachments` (helpers in `tests/unit/mcp_helpers.py`), and through `POST /api/items/<ja_id>/photos`; nothing is stored in each case; a zero-filled file under the advertised limit is refused by the statement check; `read_server_limit` on the SQLite engine leaves the value `None`; a `mysql`-dialect engine stub whose query raises leaves `None` and does not raise; the warning is logged for a low value and not for 64 MiB.
- [X] T007 [US1] Update the existing assertions on the old text in `tests/unit/test_photo_service.py` (`match="File size .* exceeds maximum"`) and `tests/unit/test_attachment_intake.py` (`'exceeds maximum'`) to the new message; check `tests/unit/test_listing_images.py` still passes with its `MAX_FILE_SIZE + 1` case.

**Checkpoint**: `nox -s tests` passes.

## Phase 4: User Story 2 - 20 MB works on a correctly configured server (P2)

**Goal**: With the server at 64M and the schema upgraded, files up to 20 MB store and read back identical.

**Independent Test**: `tests/e2e/test_file_size_limit.py` against MariaDB; the migration round trip in quickstart.md.

- [X] T008 [US2] In `app/database.py`, change `Photo.original_data` to `LargeBinary().with_variant(LONGBLOB, 'mysql')` (import `LONGBLOB`) and correct its comment.
- [X] T009 [US2] Add an Alembic revision in `migrations/versions/` on the current head (`alembic heads`): upgrade `ALTER TABLE photos MODIFY COLUMN original_data LONGBLOB NOT NULL`; downgrade counts rows with `LENGTH(original_data) > 16777215` and raises `RuntimeError` naming the count if any, else modifies back to `MEDIUMBLOB NOT NULL` (research R5).
- [X] T010 [US2] In `tests/test_database.py`, make the `mariadb_testcontainer` fixture set `SET GLOBAL max_allowed_packet = 67108864` as root (password `test_root_password`; container host/port locally, `TEST_DB_HOST`/`TEST_DB_PORT` in CI) before yielding, so the e2e server runs at the documented setting (research R6).
- [X] T011 [US2] Create `tests/e2e/test_file_size_limit.py` (marked `e2e`, no browser, author Jason Antman, 2026): (a) post an 18 MB PDF-typed file as multipart to a seeded product's attachments on `live_server`, assert stored, download it and compare SHA-256; (b) set the global packet to 4M as root, build a fresh `MariaDBStorage`, call `PhotoService.read_server_limit`, assert a file over the advertised limit raises `ValueError` with the message and a following query succeeds, and that a file sized so the statement check just passes is stored; restore 64M and re-read in `finally`.
- [X] T012 [US2] Exercise the migration against a scratch `mariadb:11.8` container following quickstart.md "Migration round trip" (upgrade, downgrade clean, downgrade refused with a 17 MB row) and record the observed output in `specs/074-honest-attachment-size-limit/quickstart.md`.

**Checkpoint**: the new e2e file passes on its own (`nox -s e2e -- tests/e2e/test_file_size_limit.py`).

## Phase 5: User Story 3 - The owner can see the limit and how to raise it (P3)

**Goal**: Startup warning, the upload control and the documents all state the limit in force.

**Independent Test**: unit test for the page meta and startup call; read the documents.

- [X] T013 [US3] In `app/__init__.py`, in `create_app`: unless `TESTING` or no `SQLALCHEMY_DATABASE_URI`, build a short-lived engine, call `PhotoService.read_server_limit`, dispose it, never letting an exception escape; add a context processor providing `max_upload_bytes` from `PhotoService.effective_max_file_size()`.
- [X] T014 [P] [US3] Add `<meta name="max-upload-bytes" content="{{ max_upload_bytes }}">` to `app/templates/base.html` (`app/templates/handheld/base.html` extends it, so it needs no edit of its own).
- [X] T015 [US3] In `app/static/js/photo-manager.js`, read the meta into `maxFileSize` at `init` (fallback 20 MB) and derive the hint ("Up to 20MB each") and the error ("max 20MB") from it, rendering whole megabytes without a decimal so the text at the full limit is unchanged.
- [X] T016 [P] [US3] Add to `tests/unit/test_file_size_limit.py`: a page rendered with the packet patched low carries the lowered value in the meta, and 20 MB otherwise.
- [X] T017 [P] [US3] `docs/deployment-guide.md`: in MariaDB Setup, state `max_allowed_packet=64M`, the config snippet, that both MariaDB and the application need a restart, and what happens when it is lower; mention the schema upgrade rewrites the photos table once.
- [X] T018 [P] [US3] `docs/user-manual.md` (the two "up to 20 MB" statements) and `docs/troubleshooting-guide.md` (an entry for the refusal message and the startup warning): describe the limit per spec US3 scenario 5. Current state only, no history.

## Phase 6: Polish

- [X] T019 Run `nox -s tests`, then `nox -s e2e` detached with a 25-minute budget; both must pass and leave the tree clean.
- [X] T020 Run `grep -ric "catalogue" README.md docs/ app/ tests/` (must be nothing) and flake8 on the touched files only.

## Dependencies

- T001 → T002 → US1, US2, US3.
- US1 (T003–T007) is the MVP and stands alone.
- US2 needs T001–T004 for test (b); T008–T009 are independent of US1.
- US3 needs T001 only.
- T019–T020 last.

## Parallel opportunities

T005 beside T003/T004 (different file). T014, T017, T018 beside each other and beside
T013/T015. Most of the work is in one file (`app/photo_service.py`), so it is done in
order by one implementer.

## Implementation strategy

US1 first: it fixes the reported defect with no server or schema change. US2 makes
20 MB reachable. US3 makes the limit visible. One pull request carries all three.
