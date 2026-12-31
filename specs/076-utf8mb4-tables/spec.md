# Feature Specification: Store Emoji in Every Text Column

**Feature Branch**: `fix/utf8mb4-tables`

**Created**: 2026-12-30

**Status**: Implemented

**Input**: Capturing an Amazon order or listing whose "About this item" text contains an
emoji fails with a server error.

## Background

A database whose tables use MariaDB's `utf8mb3` character set cannot store any character
outside the Basic Multilingual Plane, emoji included. MariaDB refuses the whole statement:

```
DataError (1366, "Incorrect string value: '\xF0\x9F\x8E\xAF ...' for column
`product_specifications`.`value` at row 1")
```

The deployment guide creates the database as `utf8mb4`, and the e2e suite runs on
`utf8mb4_uca1400_ai_ci`, so
nothing in the repository showed the failure. A database created with other defaults has
`utf8mb3` tables, because the migrations name no character set and take the database's.

An order capture commits the order first and applies each line's listing afterwards, so
the operator is left with an order and its products, a generic error page, and no listing
details or pictures for that line or any line after it.

## User Scenarios & Testing

### User Story 1 - Capture a listing that contains emoji (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a database whose tables are `utf8mb3`, **When** it is upgraded to this
   release, **Then** a product specification containing an emoji is stored and read back
   unchanged.
2. **Given** an order whose capture failed this way, **When** the order page is captured
   again after the upgrade, **Then** the existing lines are kept and the missing details
   and pictures are filled in (existing behavior, 044 FR-030).

### User Story 2 - Existing data survives the upgrade (Priority: P1)

1. **Given** rows with accented text in `utf8mb3` tables, **When** the upgrade runs,
   **Then** they read back unchanged.
2. **Given** a database already on `utf8mb4_uca1400_ai_ci`, **When** the upgrade runs,
   **Then** its tables are left alone.
3. **Given** a database on another `utf8mb4` collation, **When** it is upgraded, **Then**
   two tags that are different emoji stay two tags.

## Requirements

- **FR-001**: The upgrade converts every table to `utf8mb4_uca1400_ai_ci`, the collation
  the e2e suite runs on and MariaDB's default for `utf8mb4`. One collation throughout,
  because MariaDB refuses to compare text across two.
- **FR-002**: The upgrade sets the database's own default to the same, so that a table
  created by a later migration is `utf8mb4` too.
- **FR-003**: Running the upgrade again after a failure part-way continues from where it
  stopped.
- **FR-004**: The downgrade changes nothing. Every earlier revision works on `utf8mb4`,
  and converting back would destroy or refuse the text this change allows.
- **FR-005**: If two rows of a unique key would become equal, the upgrade names them and
  converts no table.
- **FR-006**: Version 2.12.0 (MINOR: the release adds a database migration).

## Trade-offs

- `utf8mb4_uca1400_ai_ci` treats some spellings as equal that `utf8mb3_general_ci` does not
  (`strasse` and `straße`). The upgrade refuses, before converting any table, if two rows of
  a unique key would now match, and names them.
- `utf8mb4_unicode_ci` was rejected: it treats any two emoji as equal, so renaming a tag to
  one emoji could merge it into another. A database already on it is rebuilt once.
- The collation needs MariaDB 10.10 or newer.
- `CONVERT TO` widens `TEXT` columns one step (`TEXT` to `MEDIUMTEXT`), so that no value
  can stop fitting. Nothing reads the narrower size.
- Every converted table is rebuilt, `photos` included, so the application must be stopped.
