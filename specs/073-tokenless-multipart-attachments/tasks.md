# Tasks: Token-less Multipart Attachment Upload

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[contracts/rest-api.md](contracts/rest-api.md), [quickstart.md](quickstart.md)

**Tests**: required (issue #231 acceptance criteria; Constitution IV). Run through nox
only. There is no setup or foundational phase: nothing is shared ahead of the stories.

## Phase 1: US1 Upload a local file from a script (P1)

**Independent test**: with CSRF enabled, a token-less multipart post to a product's and
a purchase's attachments answers 201 and the file is listed.

- [ ] T001 [US1] In `tests/unit/test_api_csrf_072.py`, extend `TestJsonWritesNeedNoToken.test_attachment_routes` (parametrised over `products` and `purchases`) with a token-less `multipart/form-data` post of one `file` part: assert 201, `attachment` in the body, and the file in `GET` of the same route; and a second token-less multipart post of the same bytes answering 200 with outcome `duplicate`. Remove `test_attachment_upload` from `TestMultipartUploadsStillNeedAToken`
- [ ] T002 [US1] Run `nox -s tests -- tests/unit/test_api_csrf_072.py` and confirm T001's test fails with 400 "CSRF token is missing" on both parameters (FR-007)
- [ ] T003 [US1] In `app/product/routes.py` `_upload_attachments`, delete the `csrf.protect()` call, its `WTF_CSRF_ENABLED` guard and its comment; update the docstring to say both forms need no token. Leave `csrf` and `current_app` imports if still used elsewhere in the file
- [ ] T004 [US1] Run `nox -s tests -- tests/unit/test_api_csrf_072.py`; T001's test passes

## Phase 2: US2 Everything that worked still works (P2)

**Independent test**: token-carrying multipart still stored; item photo multipart still
refused without a token; HTML forms still refuse.

- [ ] T005 [US2] In `tests/unit/test_api_csrf_072.py`, add to the attachment test (or beside it) a multipart post carrying `X-CSRFToken` from the `token` fixture, asserting 201; rename `TestMultipartUploadsStillNeedAToken` to name the item photo upload only and correct its docstring and the module docstring
- [ ] T006 [US2] Run `nox -s tests` (whole unit suite) and fix any other test that asserted the old refusal

## Phase 3: US3 The manual shows how (P3)

- [ ] T007 [US3] In `docs/user-manual.md`, "Orders, purchases and attachments" common rules: replace the sentence saying a multipart attachment upload needs the CSRF token with the rule that attachment uploads are the one non-JSON body and need no token. In "Attachments": add a "Multipart uploads" bullet with a `curl -F "file=@..."` example for a product, state the purchase equivalent, and note that an item photo multipart upload still needs the token

## Phase 4: Polish

- [ ] T008 Check `grep -ric "catalogue" README.md docs/ app/ tests/` returns nothing new and flake8 is clean on the two touched Python files
- [ ] T009 Run `nox -s e2e` detached (about 20 minutes) and confirm it passes with a clean working tree

## Dependencies

T001 → T002 → T003 → T004 → T005 → T006. T007 is independent of the code tasks. T008
and T009 come last. MVP is Phase 1.
