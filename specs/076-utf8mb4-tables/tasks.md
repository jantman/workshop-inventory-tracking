# Tasks: Store Emoji in Every Text Column

**Input**: [plan.md](plan.md), [spec.md](spec.md)

- [X] T001 [US1] [US2] Add `tests/e2e/test_utf8mb4_migration.py`; it fails without the migration
- [X] T002 [US1] [US2] Add `migrations/versions/b1a0c0d10014_convert_tables_to_utf8mb4.py`; T001 passes
- [X] T003 `docs/deployment-guide.md`: stop the application before migrating
- [X] T004 Version 2.11.2 in the places feature 075 changed
- [ ] T005 `nox -s tests` and the full `nox -s e2e` pass with a clean working tree
- [ ] T006 Blind review of the diff by a fresh subagent; real findings fixed
