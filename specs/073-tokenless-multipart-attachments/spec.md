# Feature Specification: Token-less Multipart Attachment Upload

**Feature Branch**: `robot-army/issue-231-multipart-attachment-upload-refused`

**Created**: 2026-12-13

**Status**: Draft

**Input**: GitHub issue #231, "Multipart attachment upload refused with "CSRF token is
missing" (JSON/base64 works)". The issue body is the feature description.

## Background

Feature 072 (release 2.10.0) added a JSON API for attachments. A script can attach a
file to a product or a purchase by URL or as base64 content in a JSON body, with no
CSRF token. The same routes also accept a multipart upload, but only with the web
page's CSRF token: a script with no browser session is refused with 400 "CSRF token is
missing".

The issue reads that as a missed exemption. It is not: 072's adversarial review
deliberately kept the token check on the multipart form of these routes, because a
cross-site page can send a multipart body without a preflight. A test asserts the
refusal and the user manual states it.

That decision is reversed here, for these two routes. The reasons:

- The constitution's threat model puts cross-site and anonymous attackers out of scope.
  The application is single-user and LAN-only. The check defends against a threat the
  project has chosen not to defend against, and it costs the owner a real workflow.
- Feature 072's own requirement was that the JSON API accept multipart uploads. With
  the check in place only the web page can use them, so the requirement is not met for
  the callers it was written for.
- The workaround, base64 in JSON, inflates a file by about a third. It was used to
  attach files to 12 products, so it works, but a script uploading a local PDF should
  be able to send the file as it is.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Upload a local file from a script (Priority: P1)

The owner has a datasheet PDF on disk and a script (or a one-line `curl`) with no
browser session. They post the file as a multipart upload to a product's or a
purchase's attachments and it is stored, exactly as it would be from the product page.

**Why this priority**: It is the whole of the issue. Everything else here protects
behaviour that already works.

**Independent Test**: With CSRF protection enabled, as in production, post a file as
multipart to a product's attachments with no token and no session. The response reports
it stored, and listing the product's attachments shows it.

**Acceptance Scenarios**:

1. **Given** a product and CSRF protection enabled, **When** a client with no session
   and no token posts one file as multipart to the product's attachments, **Then** the
   file is stored and the response is the same as a web-page upload's.
2. **Given** a purchase and CSRF protection enabled, **When** the same request is sent
   to the purchase's attachments, **Then** the file is stored.
3. **Given** a product, **When** a token-less multipart upload carries a file the
   attachment rules refuse (wrong type, too large, empty), **Then** it is refused with
   the same message the JSON form gives for that file, and nothing is stored.
4. **Given** a product that already holds a file, **When** the same bytes are uploaded
   again by token-less multipart, **Then** it is reported as a duplicate and no second
   copy is stored.

---

### User Story 2 - Everything that worked still works (Priority: P2)

The product page keeps uploading attachments as it does today, the JSON forms of the
routes keep working without a token, and the HTML form routes keep refusing a
token-less post.

**Why this priority**: The change removes a check. The value is in removing only that
one.

**Independent Test**: With CSRF protection enabled, the JSON form of both routes
succeeds without a token, a multipart upload that does carry the page's token succeeds,
and a token-less post to an HTML form route is refused.

**Acceptance Scenarios**:

1. **Given** CSRF protection enabled, **When** a JSON body (base64 files or URLs) is
   posted to either attachment route with no token, **Then** it succeeds, as before.
2. **Given** the product page, **When** the owner uploads an attachment from it,
   **Then** it is stored, as before.
3. **Given** CSRF protection enabled, **When** an HTML form route (record a purchase,
   edit an order, receive an order) is posted without a token, **Then** it is refused,
   as before.

---

### User Story 3 - The manual shows how (Priority: P3)

The owner reads the attachment section of the user manual's REST API chapter and finds
a multipart `curl` example they can paste, and no statement that multipart needs a
token for these routes.

**Why this priority**: The route is only useful to a script author who knows it
exists and how to call it.

**Independent Test**: Run the manual's example against a running instance with a real
file; it stores the file.

**Acceptance Scenarios**:

1. **Given** the user manual, **When** the owner reads the attachment routes,
   **Then** there is a multipart `curl` example for a product and the purchase
   equivalent is stated.
2. **Given** the user manual, **When** the owner reads what it says about CSRF and
   multipart, **Then** it says attachment uploads need no token in either form, and
   that an item photo upload by multipart still does.

### Edge Cases

- A multipart request with no `file` part, or only empty ones, is refused with "A file
  is required", as today, with or without a token.
- A multipart request with several `file` parts stores each one and reports each
  outcome, as today.
- A multipart upload that carries the page's token (the product page) is accepted; the
  token is simply not required.
- A multipart upload to a product or purchase that does not exist answers 404, not a
  CSRF refusal.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The product attachment upload route MUST accept a multipart upload that
  carries no CSRF token and no session, with CSRF protection enabled.
- **FR-002**: The purchase attachment upload route MUST do the same.
- **FR-003**: A token-less multipart upload MUST get the same validation, duplicate
  handling, response shape and status codes as a multipart upload from the web page
  gets today.
- **FR-004**: The JSON forms of both routes MUST keep accepting token-less requests.
- **FR-005**: HTML form routes MUST keep refusing token-less posts.
- **FR-006**: The item photo upload route is unchanged: its multipart form MUST keep
  requiring the token.
- **FR-007**: An automated test that runs with CSRF protection enabled MUST cover the
  multipart and the JSON form of both attachment routes with no token, and MUST fail
  against release 2.10.0.
- **FR-008**: The user manual's REST API chapter MUST show a working multipart `curl`
  example for attachment upload, and MUST NOT say that a multipart attachment upload
  needs a token.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A local file is attached to a product or a purchase with one command
  from a shell, with no browser session and no encoding step.
- **SC-002**: Both attachment routes accept both request forms without a token: 4 of 4
  combinations, proven by a test that runs with CSRF protection on.
- **SC-003**: That test fails on release 2.10.0 and passes after this change.
- **SC-004**: Every HTML form route that refused a token-less post before still does.
- **SC-005**: The manual's multipart example, run as written against a running
  instance, stores the file.

## Assumptions

- **The reversal is intended.** The issue describes the refusal as a defect and its
  acceptance criteria require token-less multipart to work. That is taken as the
  owner's decision to drop the check the 072 review added, and it agrees with the
  constitution's threat model.
- **Scope is the two attachment routes the issue names.** The item photo upload has
  the same token check on its multipart form. The issue does not ask for it to change,
  so it does not; the manual keeps saying so. It is the obvious follow-up if the owner
  wants the same for photos.
- **No new upload capability.** Limits, accepted types, duplicate handling and
  response shapes are those of 072.
- **The MCP tools are unchanged.** They take URLs and base64 content; multipart stays
  a JSON API matter, as 072 specified.
- **The product page is unchanged.** It keeps sending its token; nothing requires it.
