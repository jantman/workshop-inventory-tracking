# Implementation Plan: Item-shaped Product Sub-locations

**Spec**: [spec.md](spec.md) | **Issue**: #235

## Summary

`ProductMoveManager.isLocation()` (`app/static/js/product-move.js`) returns `false` in
state `id_or_sub_location`, so `MoveManager.classifyInput()` falls through to
`sub_location` for anything that is not a product code (`isSubjectId`) or a JA ID
(`isForeignId`); those two are tested before `isLocation()` and are unaffected.

`MoveManager` (`move-manager.js`) is not changed, so the item Move page keeps the item
rule and its "two locations in a row" warning. The handheld Move page loads the same
`ProductMoveManager`, so it gets the fix too.

## Constitution check

Single-line behavior change in an existing override; no new abstraction, configuration,
schema or data path. Tests are e2e, which is where this page's scan machine is tested.

## Tests

- `tests/e2e/test_product_move.py`: remove the "two locations in a row" assertion from
  `test_out_of_order_scans_are_refused`; add
  `test_item_shaped_text_after_a_location_is_the_sub_location` (`M8`, `T-3`, `Other`
  after a location, executed, detail page shows `M8`).
- `tests/e2e/test_move_items_sub_location.py`: add
  `test_two_locations_in_a_row_is_still_refused`, pinning the item page's warning (no
  test pinned it before).

## Release

Version 2.11.0 → 2.11.1 in `pyproject.toml`, and the version strings that mirror it
(`extension/manifest.json`, examples in `app/version.py`, `Dockerfile`,
`release.yml`, `docs/deployment-guide.md`), as feature 074 did.
