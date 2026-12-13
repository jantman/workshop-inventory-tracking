# Implementation Plan: Token-less Multipart Attachment Upload

**Branch**: `robot-army/issue-231-multipart-attachment-upload-refused` | **Date**: 2026-12-13 |
**Spec**: [spec.md](spec.md)

## Summary

The product and purchase attachment upload routes are `@csrf.exempt`, but their shared
handler, `_upload_attachments` in `app/product/routes.py`, calls `csrf.protect()` by
hand when the request is multipart. Remove that call, so the exemption covers both
request forms. Turn the test that asserts the refusal into one that asserts acceptance,
and correct the user manual, adding a multipart `curl` example. Details:
[research.md](research.md), [contracts/rest-api.md](contracts/rest-api.md).

## Technical Context

**Language/Version**: Python 3.13

**Primary Dependencies**: Flask 3.1, Flask-WTF (CSRF). No new dependency.

**Storage**: N/A. No schema change, no migration.

**Testing**: `nox -s tests` (pytest, SQLite, network blocked), `nox -s e2e` (Playwright,
MariaDB container).

**Target Platform**: Linux server on a home LAN.

**Project Type**: Server-rendered Flask web app with a JSON API.

**Performance Goals**: None.

**Constraints**: Only the two attachment upload routes change. The item photo route's
multipart check and every HTML form route stay as they are.

**Scale/Scope**: One handler (three lines removed and a docstring), one test file, one
manual section.

## Constitution Check

| Principle | How this plan complies |
|---|---|
| I. Simplicity | Removes code. No knob to choose between the two behaviours, no new helper. |
| II. Layers | The change is in a route handler's request handling; no service, storage or model is touched. |
| III. Exact numerics | Not touched. |
| IV. Tests through nox | The behaviour change lands with a test that runs with CSRF enabled and fails on the current code. Unit and e2e suites run through nox. No e2e test is added: nothing in the browser changes, and the existing `tests/e2e/test_product_attachments.py` covers the page's upload. |
| V. MariaDB + Alembic | No schema change. |
| VI. Item history | Not touched. |
| Threat model | "CSRF protection stays enabled" holds: `CSRFProtect` stays initialised and every HTML form stays protected. The check removed is one the 072 review added against a cross-site page, which the threat model lists as out of scope. No template, CSS or JS changes, so no screenshots. |

Result: pass, no violations. Re-checked after design: pass.

## Project Structure

### Documentation (this feature)

`specs/073-tokenless-multipart-attachments/`: spec, plan, research, quickstart,
contracts/, tasks. No data-model.md: the feature has no entities.

### Source Code

Files changed:

- `app/product/routes.py`: `_upload_attachments` loses its `csrf.protect()` call; its
  docstring says both forms are token-less.
- `tests/unit/test_api_csrf_072.py`: the attachment case of
  `TestMultipartUploadsStillNeedAToken` becomes a token-less acceptance test covering
  multipart and JSON on both routes; the item photo case stays.
- `docs/user-manual.md`: the "Orders, purchases and attachments" common rules and the
  "Attachments" section.

**Structure Decision**: existing single Flask app layout; no new files outside `specs/`.

## Complexity Tracking

None.
