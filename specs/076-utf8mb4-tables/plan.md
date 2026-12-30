# Implementation Plan: Store Emoji in Every Text Column

**Spec**: [spec.md](spec.md)

## Summary

One Alembic revision, `b1a0c0d10014`: `ALTER DATABASE` for the default, then
`ALTER TABLE ... CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci` for each base
table whose collation is not already `utf8mb4_*`. The table list comes from
`information_schema`, so no table can be forgotten. Rows of a unique key that would become
equal are looked for first, because MariaDB's own refusal does not name them.

No application code changes.

## Constitution check

Fixes the cause in the schema through Alembic. No sanitizing of captured text, no new
error handling, no configuration.

## Tests

`tests/e2e/test_utf8mb4_migration.py`. It needs MariaDB (SQLite has no such limit), and it
needs a database of its own: the suite's is created `utf8mb4` by `create_all`, which is
why the bug was invisible. The test creates a `utf8mb3` database, migrates it to the
previous revision, shows the emoji refused, upgrades to head and shows it stored.

## Release

Version 2.11.1 → 2.11.2 in the same places as feature 075.
