# Feature Specification: Honest Attachment Size Limit

**Feature Branch**: `robot-army/issue-232-attachments-between-16-mb-and-the-20-mb`

**Created**: 2026-12-13

**Status**: Draft

**Input**: GitHub issue #232, "Attachments between ~16 MB and the 20 MB limit fail with
"MySQL server has gone away" (max_allowed_packet)", plus the owner's choice among the
issue's three options. The issue body and that choice are the feature description.

## Background

The application says a photo or attachment may be up to 20 MB. In release 2.10.0 an
18.0 MB PDF sent to a product's attachments was refused with a raw database driver
error ("MySQL server has gone away"). Files of 5.2, 6.7, 6.8 and 11.4 MB to the same
product were stored.

The issue names one cause: the database server refuses any single statement larger
than its `max_allowed_packet` setting (16 MiB by default) by dropping the connection.
Research for this feature, measured on the same database version the application
uses, found a second cause the issue does not mention:

| File size | Server at the default (16 MiB) | Server raised to 64M |
|-----------|--------------------------------|----------------------|
| 11.4 MB   | stored                         | stored               |
| 15.9 MB   | refused, connection lost       | stored               |
| 16.5 MB   | refused, connection lost       | refused, "Data too long for column" |
| 18.0 MB   | refused, "server has gone away" | refused, "Data too long for column" |

- **The stored-file column is too narrow.** The column that holds the original bytes
  cannot hold more than 16 MiB less one byte. Raising the server setting alone does
  not make 20 MB work; it only changes which raw error the owner sees.
- **The usable size under a given server setting is less than the setting, and depends
  on the file.** One statement carries the original, a medium rendition and a
  thumbnail together, and the bytes grow when they are encoded for sending. That is
  why 15.9 MB fails under a 16 MiB setting.

The issue also asked whether the dropped connection is left broken in the connection
pool for the next request. It is not: after each failure in the table above, the next
request on a pool of one connection succeeded. Nothing changes there.

The owner chose: make the limit honest (derive it from the server's setting and refuse
oversize files with a normal validation message), warn at startup when the server
cannot take the full 20 MB, widen the column so that 20 MB is reachable, and document
64M as the server setting the default limit needs. Chunked or on-disk storage was
rejected.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A file too large for this server is refused clearly (Priority: P1)

The owner sends a file that is under 20 MB but larger than the database server, as it
is configured, can take. Instead of a driver error they get a validation message that
gives the file's size, the largest size this server can store, and what to change to
raise it. Nothing is stored and the next request works normally.

**Why this priority**: It is the defect in the issue. It is also the only part that
works without any change to the database server.

**Independent Test**: Against a database server with a small packet setting, send a
file whose size is between what that setting allows and 20 MB, through each of the
three ways in. Each one refuses it with the validation message, and none shows a
database error.

**Acceptance Scenarios**:

1. **Given** a server whose setting allows less than 20 MB, **When** a file between
   that size and 20 MB is sent to a product's attachments through the JSON API,
   **Then** it is refused with a message naming the file's size and the largest size
   this server can store, and nothing is stored.
2. **Given** the same server, **When** the same file is sent through the MCP
   `add_attachments` tool, **Then** the tool result reports the same refusal.
3. **Given** the same server, **When** the same file is uploaded from the web page,
   **Then** the page shows the same refusal.
4. **Given** the same server, **When** a file over the limit is uploaded as an item
   photo, **Then** it is refused the same way: photos and attachments share one limit.
5. **Given** a refusal for size, **When** the next request is made, **Then** it
   succeeds; a refused file never reaches the database.
6. **Given** a server at the default setting, **When** a file that was stored
   successfully before this change (for example 11.4 MB) is sent, **Then** it is still
   stored.

---

### User Story 2 - 20 MB works on a correctly configured server (Priority: P2)

The owner sets the database server to the documented packet size and upgrades. Files
up to the full 20 MB are then stored and can be downloaded back unchanged.

**Why this priority**: It makes the stated 20 MB true. It needs the server setting and
a schema upgrade, so it follows the refusal that works everywhere.

**Independent Test**: On a server set to the documented packet size, with the schema
upgraded, send a file larger than 16 MiB and no larger than 20 MB. It is stored, and
downloading it returns the same bytes.

**Acceptance Scenarios**:

1. **Given** a server at the documented setting and an upgraded schema, **When** an
   18 MB file is attached to a product, **Then** it is stored and its download is
   byte-for-byte the file that was sent.
2. **Given** the same server, **When** a file over 20 MB is sent, **Then** it is
   refused with the validation message, with 20 MB as the limit.
3. **Given** an existing database with photos and attachments, **When** the schema
   upgrade runs, **Then** every existing file is still present and unchanged.
4. **Given** an upgraded database holding no file larger than the old column allowed,
   **When** the schema change is reversed, **Then** it reverses cleanly with every
   file unchanged.
5. **Given** an upgraded database holding a file larger than the old column allowed,
   **When** the schema change is reversed, **Then** the reversal stops with a message
   saying why, and no file is truncated.

---

### User Story 3 - The owner can see the limit and how to raise it (Priority: P3)

The owner starts the application against a server that cannot take 20 MB and sees a
warning in the log naming the server's setting, the resulting limit, and the setting
that would allow the full 20 MB. The web upload control and the documentation state
the limit that applies. The deployment guide states the server setting to use.

**Why this priority**: The refusal already tells the owner at the moment it matters.
This lets them find out before a file is refused.

**Independent Test**: Start the application against a server with a small packet
setting and read the log; open an upload page and read the stated limit; read the
deployment guide's database section.

**Acceptance Scenarios**:

1. **Given** a server whose setting allows less than 20 MB, **When** the application
   starts, **Then** it logs one warning naming the server's setting, the limit that
   results, and the documented setting.
2. **Given** a server at or above the documented setting, **When** the application
   starts, **Then** it logs no such warning.
3. **Given** a server whose setting allows less than 20 MB, **When** the owner opens a
   page with an upload control, **Then** the limit it states and enforces before
   sending is the limit that applies on this server, not 20 MB.
4. **Given** the deployment guide, **When** the owner reads the database setup,
   **Then** it states the packet setting the default limit needs (64M), how to set
   it, and what happens when it is lower.
5. **Given** the user manual, **When** the owner reads about file size limits,
   **Then** it says the limit is 20 MB on a server configured as the deployment guide
   says and lower otherwise, and that a refusal states the limit in force.

### Edge Cases

- A file whose bytes grow unusually when encoded (for example, one that is mostly
  zero bytes) can be under the stated limit and still too large for one statement on
  a server with a low setting. It MUST be refused with a clear message as well, not
  with a driver error.
- The server's setting cannot be read at startup (the database is unreachable, or the
  backend has no such setting, as in the unit test suite). The application starts
  normally and applies the 20 MB limit.
- The server's setting is changed while the application is running. The application
  picks it up when it is restarted; the deployment guide says so.
- A server with a very low setting (a few megabytes or less) gives a correspondingly
  low limit; it is reported the same way and never as zero or a negative number.
- A file exactly at the limit is accepted; one byte over is refused.
- A batch of several files where only some are too large: each file's outcome is
  reported separately, as today.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The application MUST determine an effective file size limit: the lower of
  the 20 MB application limit and the largest file the database server's packet
  setting allows, after allowing for the renditions stored alongside the original and
  for the growth of the bytes when sent.
- **FR-002**: The effective limit MUST apply to every path that stores a photo or an
  attachment: the JSON API, the MCP tools, the web upload, and files fetched during a
  capture.
- **FR-003**: A file larger than the effective limit MUST be refused before it is sent
  to the database, with a validation message (not a server error) that states the
  file's size, the effective limit, and, when the server's setting is what lowered
  the limit, the setting to raise.
- **FR-004**: No file MUST be able to fail at the database for exceeding the server's
  packet setting or the original's column. A file under the effective limit that
  still cannot fit in one statement MUST get the same kind of refusal as FR-003.
- **FR-005**: The effective limit MUST NOT be so cautious that it refuses the files
  the issue reports as stored on a default server (up to 11.4 MB). It is one stated
  number, so on a server below the documented setting it MAY refuse a file a little
  over it that would have fitted; that is the price of a limit the owner can be told
  in advance.
- **FR-006**: The stored-file column MUST be widened by a reversible schema migration
  so that a file of the full 20 MB can be stored. Existing files MUST be unchanged by
  it. Reversing it MUST refuse to proceed, with a stated reason, while any stored
  file is too large for the old column.
- **FR-007**: On a server at the documented setting (64M), every file up to 20 MB MUST
  be storable, whatever its content.
- **FR-008**: At startup the application MUST log one warning when the server's
  setting lowers the limit below 20 MB, naming the setting's value, the effective
  limit and the documented setting. It MUST NOT fail to start for this reason, nor
  when the setting cannot be read.
- **FR-009**: The web upload control that states a limit and pre-checks it (the photo
  control) MUST use the effective limit rather than a fixed 20 MB. The attachment
  control states no limit and shows the server's refusal; it is unchanged.
- **FR-010**: The deployment guide MUST state the packet setting the default limit
  needs, how to set it, and that the application must be restarted to notice a
  change. The user manual MUST describe the limit as in User Story 3.
- **FR-011**: An automated test MUST cover a file between what a small packet setting
  allows and the application limit, and MUST fail against release 2.10.0. An
  automated test MUST store and read back a file larger than the old column allowed.

### Key Entities

- **Effective file size limit**: the largest file this installation will accept. One
  value for photos and attachments, fixed when the application starts.
- **Stored file**: the original bytes of a photo or attachment, with its medium
  rendition and thumbnail. The original is the part this feature widens.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A file too large for the server is refused with a validation message
  through 3 of 3 ways in (JSON API, MCP tool, web upload); none shows a database
  error.
- **SC-002**: On a server at the documented setting, an 18 MB file is stored and reads
  back identical. Before this change it could not be stored at any setting.
- **SC-003**: Every refusal for size states the limit in force, and that number equals
  what the upload page states.
- **SC-004**: The owner can learn the limit and the fix from the startup log alone,
  without a failed upload.
- **SC-005**: No file that stored successfully on a given server before this change is
  refused after it.
- **SC-006**: Following the deployment guide's database setup gives a server on which
  the full 20 MB works.

## Assumptions

- **The 20 MB application limit stays, and stays a constant.** The issue's "configured
  limit" is that constant. No new setting is added to change it.
- **The limit is read once, at startup.** The owner chose that. A server setting
  changed later takes effect at the next restart.
- **Only the original's column is widened.** The medium rendition and thumbnail are
  derived and small; their columns are unchanged.
- **Photos share the limit.** They are stored in the same table by the same
  statement, so the same refusal and message apply, although the issue names only
  attachments.
- **The capture browser extension is unchanged.** It skips documents over 20 MB to
  save a pointless transfer. On a server with a lower limit it will send a file the
  server then refuses clearly, which is correct behaviour and needs no extension
  release.
- **The connection pool is unchanged.** It was checked, as the issue asked, and it
  already recovers; with this feature an oversize file no longer reaches the database
  at all.
- **The schema upgrade rewrites the files table once.** On a large table that takes
  noticeable time during the upgrade; the deployment guide's upgrade steps already
  cover running migrations.
- **Chunked or on-disk storage is out of scope**, by the owner's decision.
- **A PDF that cannot be rendered is a separate defect.** When no preview can be made
  of a PDF, the application stores the PDF itself as its thumbnail, and the thumbnail
  column holds 64 KiB. Such a PDF over 64 KiB fails at the database today and still
  will. It predates this feature, is not what the issue reports, and is recorded in
  research.md R5 and the pull request rather than fixed here.
