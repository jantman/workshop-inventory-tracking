# Tasks: Item-shaped Product Sub-locations

**Input**: [plan.md](plan.md), [spec.md](spec.md)

**Tests**: required (issue #235). Run through nox only.

## Phase 1: US1 Item-shaped sub-location on the product page (P1)

- [X] T001 [US1] In `tests/e2e/test_product_move.py`, drop the "two locations in a row" step from `test_out_of_order_scans_are_refused` and add `test_item_shaped_text_after_a_location_is_the_sub_location`
- [X] T002a [US1] Add `test_an_item_shaped_sub_location_applies_to_a_group` (review finding: group path)
- [X] T002 [US2] In `tests/e2e/test_move_items_sub_location.py`, add `test_two_locations_in_a_row_is_still_refused`
- [X] T003 Run the three tests with `nox -s e2e -- ...`; the new product test fails (the warning is shown), the other two pass
- [X] T004 [US1] In `app/static/js/product-move.js`, `isLocation()` returns `false` in state `id_or_sub_location`; update its comment
- [X] T005 Re-run T003's tests; all pass

## Phase 2: Docs and release

- [X] T006 `docs/user-manual.md` Moving Products step 3: an item-shaped value after a location is the sub-location
- [X] T007 Version 2.11.1 in `pyproject.toml`, `extension/manifest.json` and the example strings in `app/version.py`, `Dockerfile`, `.github/workflows/release.yml`, `docs/deployment-guide.md`

## Phase 3: Polish

- [X] T008 `grep -ric "catalogue" README.md docs/ app/ tests/` returns nothing
- [X] T009 `nox -s tests` passes
- [X] T010 Full `nox -s e2e` passes (detached) with a clean working tree
- [X] T011 Blind review of the diff by a fresh subagent; real findings fixed
