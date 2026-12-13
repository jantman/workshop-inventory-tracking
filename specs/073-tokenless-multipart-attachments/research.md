# Research: Token-less Multipart Attachment Upload

## R1. Why multipart is refused today

**Finding**: Not a missed exemption and not an ordering problem in Flask-WTF. Both
routes carry `@csrf.exempt`, so Flask-WTF's `before_request` check skips them.
`_upload_attachments` (`app/product/routes.py`) then calls `csrf.protect()` itself when
`request.files` is non-empty. Commit `0383774` ("address adversarial review of PR #230")
added that, with `TestMultipartUploadsStillNeedAToken` in
`tests/unit/test_api_csrf_072.py` and the sentence in `docs/user-manual.md`.

The issue's guess that the 072 CSRF test "doesn't cover the multipart variant" is half
right: it covers it, asserting the opposite of what the issue wants.

## R2. How to accept token-less multipart

**Decision**: Delete the `csrf.protect()` call and its `WTF_CSRF_ENABLED` guard from
`_upload_attachments`.

**Rationale**: It is the whole cause. With it gone, the existing `@csrf.exempt`
decorators cover both request forms, and the multipart branch runs the same intake
(`add_files`) as before, so validation, dedupe and response shape are unchanged
(FR-003). The product page's `csrfFetch` keeps sending `X-CSRFToken`; an exempt route
ignores it.

**Alternatives considered**:

- *Check the token only when a session cookie is present.* Keeps the cross-site
  defence for browsers. Rejected: the constitution's threat model excludes that
  attacker, it is a second code path to explain, and a script that happens to hold a
  cookie would be refused again.
- *A separate token-less multipart route.* Rejected: a second route for one behaviour,
  and the issue asks for this route.
- *A config switch.* Rejected by Principle I: no knob for a choice with one answer.

**What this gives up**: with the check, a page on another site open in a browser on the
LAN could not post a file to these routes. Without it, such a page can add an
attachment to a product or purchase whose id it guesses. It cannot read anything, and
attachments are additive and deletable. The constitution places this attacker out of
scope; the JSON routes' content-type guard (`_json_body`) is unaffected.

## R3. Item photo upload

**Decision**: Leave `POST /api/items/<ja_id>/photos` alone (`app/main/routes.py`, the
same hand-called `csrf.protect()`).

**Rationale**: The issue names the product and purchase attachment routes. Changing a
third route nobody asked about is scope the owner did not request. The test for it
stays, and the manual keeps saying a multipart photo upload needs the token.

## R4. The test

**Decision**: In `tests/unit/test_api_csrf_072.py`, move the attachment case out of
`TestMultipartUploadsStillNeedAToken` into `TestJsonWritesNeedNoToken`'s
`test_attachment_routes`, which already posts JSON to both routes with CSRF enabled:
add a token-less multipart post there, asserting 201 and that the file is listed. Keep
a case showing a multipart post that does carry the token still works (the page's
path). The remaining class holds only the item photo case and is renamed to say so.

**Rationale**: The file already builds the app with `WTF_CSRF_ENABLED = True` and is
parametrised over both owners, so FR-007's four combinations fall out of one test. On
the current code the multipart assertion fails with 400, which is FR-007's "fails on
the current code".

## R5. Documentation

**Decision**: In `docs/user-manual.md`, replace "A multipart attachment upload is the
web page's, and needs its CSRF token" with the rule as it now is, and add a multipart
`curl` example under "Attachments", using `-F "file=@..."`. Say in the photo section's
cross-reference nothing new; it is already accurate.

`app/api_client.py`'s docstring speaks only of the item photo upload and stays true.
`specs/072-orders-api-mcp/` is a frozen record and is not edited.
