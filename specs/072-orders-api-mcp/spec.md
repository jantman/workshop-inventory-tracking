# Feature Specification: JSON API and MCP Tools for Orders, Attachments and Receiving

**Feature Branch**: `robot-army/issue-229-json-api-and-mcp-tools-for-orders`

**Created**: 2026-12-13

**Status**: Draft

**Input**: GitHub issue #229, "JSON API and MCP tools for orders, attachments, receiving,
and the other UI-only workflows". The issue body is the feature description; this spec
settles the decisions it asked the spec to settle.

## Background

Feature 070 gave AI assistants an MCP endpoint that covers items and products. An
assistant using it cataloged a 12-line order from a vendor that has no order importer:
it created the 12 products with `add_product` and then got stuck. It could not attach
product images or spec-sheet PDFs, could not record the order (there is no way to write
several purchases as one order outside the vendor-specific capture screens), and could
not receive the order later with a shelf count and a location in one step.

The purchasing, receiving, attachment and photo halves of the app are reachable only
through the web pages. This feature adds a JSON API, and MCP tools over it, for those
workflows, so a script or an assistant can do end to end what the triggering workflow
needed, plus the neighbouring workflows the UI already supports.

The security model is unchanged: no authentication (the constitution forbids adding any
without an amendment). The new JSON routes, and the existing product-blueprint JSON
routes this feature extends, are exempt from CSRF like the JSON APIs in the main
blueprint and the MCP endpoint. HTML form routes stay CSRF-protected.

## Decisions

These are the three decisions the issue asked the spec to settle. Each takes the issue's
recommendation.

**D1. Order-level data is stored in a small table keyed by vendor and order number.**
It holds only order-level facts: total, shipping, tax/duty, other fees, notes. The lines
stay derived from purchases, exactly as today. An order with no order-level row behaves
exactly as today. Renumbering an order carries its row with it; removing the last
purchase of an order (by deletion or by moving it to another order) removes the row, so
there are no orphans. A row is created only when order-level data is given.

**D2. Bundles are a nullable bundle label on each purchase, with each bundle's price
stored with the order's order-level data.** A bundle is a named group of lines bought
for one price (a kit). Lines in a bundle may have a blank unit price. The alternative,
the whole price on one line and zero on the others, corrupts per-unit cost history and
is rejected. A bundle label on a line must name a bundle of that line's order.

**D3. Receiving with a count and a location is one new service operation** that does
the receipt, the count and the move for every line in one transaction. The existing
bulk-receive screens (order page, Outstanding Products) use it too, since what they do
is the same operation with no per-line options.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Record a whole order in one call (Priority: P1)

The owner has an order from a vendor with no importer. They (or their assistant) send
the vendor, order number, order date, optional customer reference, order-level totals
and the lines, each naming a product, a quantity and a price (or pack fields). The
whole order is written, or nothing is. Lines may create their product in the same call.

**Why this priority**: Recording the order is the step the triggering workflow could not
do at all, and receiving depends on it.

**Independent Test**: Against a seeded catalog, create a 12-line order with a total,
shipping and one bundle; the order page and order list show it with 12 outstanding
lines and the order-level data. Repeat the same call: it is refused and no line is
duplicated. Send an order whose line 7 has a bad price: nothing is written and the
refusal names line 7 and the price field.

**Acceptance Scenarios**:

1. **Given** existing products, **When** an order is created with vendor, number, date
   and 12 lines, **Then** 12 outstanding purchases exist carrying that vendor and
   number, numbered 1..12 in the order given, and the order appears in the order list.
2. **Given** a line with packs, pack size and pack price and no quantity or unit price,
   **When** the order is created, **Then** that line's quantity and unit price are
   worked out exactly as recording a single purchase with a pack does, and the pack is
   stored.
3. **Given** any line that fails validation (unknown product, bad quantity, bad price,
   duplicate line number, unknown bundle), **When** the order is created, **Then**
   nothing is written and the refusal names the line and the field, in the words the
   web form uses.
4. **Given** an order whose vendor and number already have lines, **When** an order is
   created with the same vendor and number, **Then** it is refused, naming the existing
   order, and no line is written.
5. **Given** an existing order, **When** lines are added to it, **Then** they join that
   order with the same validation; a line number already used on the order is refused
   and nothing is written; omitted line numbers continue after the highest existing one.
6. **Given** order-level total, shipping, tax/duty, fees, notes and a bundle with a
   price, **When** the order is created, **Then** they are stored and returned when the
   order is read, and lines in the bundle carry its label.
7. **Given** lines that describe a new product inline instead of naming one, **When**
   the order is created, **Then** those products are created in the same transaction;
   if anything in the order is refused, no product is created either.

---

### User Story 2 - Receive an order with counts and locations (Priority: P1)

When the box arrives the owner receives the whole order, or chosen lines, in one call:
a received date (default now) and per line, optionally, the quantity actually received,
the shelf count after receipt, the product's location and sub-location, and notes.

**Why this priority**: Receiving today takes three separate steps per product, and a
newly cataloged (untracked) product cannot have its count started by receiving.

**Independent Test**: Receive 5 of the 12 lines with a count and location on each, then
the remaining 7 later without counts; the order shows complete, the 5 products have the
given counts stamped as counted now and the given locations, and the tracked products
among the other 7 went up by the received quantity with their count ages unchanged.

**Acceptance Scenarios**:

1. **Given** an untracked product on an outstanding line, **When** the line is received
   with `count` 25, **Then** the product is tracked at 25 and its count is dated now.
2. **Given** a tracked product with count 10 dated last month, **When** its line (qty 5)
   is received without `count`, **Then** the count is 15 and its date is still last
   month (the existing rule).
3. **Given** a line received with a location and sub-location, **When** receiving
   completes, **Then** the product is at that location and sub-location.
4. **Given** a received quantity that differs from the ordered quantity, **When** the
   line is received with it, **Then** the purchase records the received quantity.
5. **Given** a product flagged low, **When** its line is received, **Then** the flag is
   cleared, as receiving does today.
6. **Given** a batch where one line's received date is before its order date, or one
   line names a purchase not on the order, **When** it is received, **Then** nothing is
   received, counted or moved, and the refusal names the line.
7. **Given** an already-received line in the batch, **When** it is received again,
   **Then** its receipt is unchanged and the count is not incremented a second time.
8. **Given** outstanding purchases from several orders and none, **When** they are
   received together, **Then** each is received with the same per-line options.

---

### User Story 3 - Attach images and documents (Priority: P1)

The owner attaches product photos and spec-sheet PDFs to products, and receipts or
saved listings to purchases, by URL (the server fetches it), by base64 content with a
filename, or by multipart upload. They list a product's or purchase's attachments,
delete one, and set the display order, the first being the primary attachment.

**Why this priority**: The second thing the triggering workflow could not do at all.

**Independent Test**: Attach an image by URL and a PDF by base64 to a product, and one
file to a purchase; list them with download URLs; reorder so the PDF is first; the
product page shows the PDF first.

**Acceptance Scenarios**:

1. **Given** a product, **When** two URLs and one base64 file are attached, **Then**
   each is reported separately as stored, duplicate or refused (with the reason), and
   the stored ones are listed with id, filename, content type, size, display order and
   download URL.
2. **Given** a URL that returns 404, a content type outside the allow-list, or a file
   over 20 MB, **When** it is attached, **Then** it is reported refused with the
   reason, and the other entries in the same call are still processed.
3. **Given** the same bytes already on the product, **When** they are attached again,
   **Then** they are reported duplicate and not stored again.
4. **Given** a product with three attachments, **When** the full order is set with the
   third first, **Then** listing returns them in that order and the product's page and
   handheld page show them in that order.
5. **Given** an order that omits one of the owner's attachments or names one that is
   not the owner's, **When** reorder is called, **Then** it is refused and nothing
   changes.
6. **Given** an attachment, **When** it is deleted, **Then** it is gone and its bytes
   are removed if nothing else references them.

---

### User Story 4 - Read orders, purchases and outstanding lines (Priority: P1)

The owner or assistant lists orders (filter by open or complete, and by vendor), reads
one order with its order-level data and every line, lists outstanding purchases, and
reads a product's full purchase history.

**Why this priority**: Needed to check an order after creating it and to choose what to
receive; `get_product` today shows only the latest purchase.

**Independent Test**: After creating and partly receiving an order, list orders filtered
to open and to the vendor; get the order; list outstanding purchases; list one
product's purchases; each matches what the web pages show.

**Acceptance Scenarios**:

1. **Given** orders from two vendors, one complete, **When** orders are listed with
   status open and a vendor, **Then** only that vendor's open orders are returned, each
   with vendor, number, date, line count and outstanding count.
2. **Given** an order, **When** it is read, **Then** the result has the order-level data
   (or none) and every line with product code and description, quantity, unit price,
   pack fields, line number, bundle label, received date and attachment count.
3. **Given** a vendor and number no purchase carries, **When** the order is read,
   **Then** a "not found" error is returned.
4. **Given** a product with several purchases, **When** its purchases are listed,
   **Then** every purchase is returned, oldest order first.

---

### User Story 5 - Correct purchases and orders (Priority: P2)

The owner records a single purchase with no order, edits a purchase (including moving it
to another order or line number, or setting its bundle), deletes a purchase recorded in
error, and edits an order's number, date, reference and order-level data.

**Why this priority**: Parity with the web pages; mistakes made over the API should be
fixable over the API.

**Independent Test**: Record a purchase, edit its price and move it into an order as
line 13, delete another purchase and see its attachment count reported, renumber the
order and see its order-level data follow it.

**Acceptance Scenarios**:

1. **Given** a product, **When** a single purchase is recorded with pack fields,
   **Then** it is stored exactly as the web form would store it.
2. **Given** a purchase, **When** its order number is changed to another order's and a
   free line number given, **Then** it joins that order; a taken line number is refused.
3. **Given** a purchase with two attachments, **When** it is deleted, **Then** the
   result reports two attachments removed and the product's count is unchanged.
4. **Given** an order with order-level data, **When** its number is changed, **Then**
   the data is found under the new number; a number another order of that vendor uses
   is refused (never a merge).
5. **Given** the only purchase of an order with order-level data, **When** the purchase
   is deleted or moved to another order, **Then** the order-level data is removed too.

---

### User Story 6 - The rest of the UI-only workflows (Priority: P3)

The owner adds and removes identifiers on an existing product; adds item photos by URL
or base64, lists, deletes and copies them between items; catalogs a product from a
listing URL; sets an item active or inactive; resolves a scanned code; lists tags with
counts and renames a tag or category.

**Why this priority**: Each is small, each is something an assistant will predictably be
asked, and each already has a service behind it.

**Independent Test**: Each operation through its MCP tool gives the same result as the
web page or existing JSON route.

**Acceptance Scenarios**:

1. **Given** a product, **When** a vendor identifier another product already carries is
   added, **Then** it is refused naming the owning product.
2. **Given** an item, **When** a photo is added by URL, **Then** it is stored and listed
   with the item's photos.
3. **Given** a listing URL the capture would need a decision for, **When** the product
   is captured from it, **Then** the refusal carries the assessment so the caller can
   resend with a decision.
4. **Given** a scanned internal code, JA ID or order-line label, **When** it is
   resolved, **Then** the result names the product, item or order line it points to.

### Edge Cases

- An order with no order-level data: reads show none, nothing else changes.
- Two lines of one order naming the same product: allowed (an order can carry a part
  twice); the line numbers distinguish them.
- One receive call with `count` on two lines of the same product: refused, because the
  shelf can only have one count. A `count` on one line makes it the product's final
  quantity for the call; another line of the same product without `count` does not add
  to it.
- `count` or a location on an already-received line: the receipt is a no-op, but the
  count and move still apply (the operator is stating what is on the shelf now, as the
  `counted` assertion does today on a repeated receipt).
- A bundle with no lines referencing it, or a line referencing a bundle the order does
  not have: refused.
- Removing a bundle from an order while lines still carry its label: refused.
- Order-level money values: decimals, not negative, rounded to cents as prices are; a
  float in a JSON body is accepted as its decimal text (as measurements are over MCP),
  never computed in binary floating point.
- An attachment URL that is unreachable or slow: reported refused per URL with the
  per-request timeout the listing fetcher already uses; the other URLs proceed.
- The attachment cap is reached partway through a call: the remaining entries are
  reported refused with the cap as the reason.
- Base64 that does not decode: that entry is refused.

## Requirements *(mandatory)*

### Functional Requirements

**Attachments (products and purchases)**

- **FR-001**: The system MUST let a caller add one or more attachments to a product or a
  purchase in one call, each given as a URL the server fetches, or base64 content with a
  filename. The JSON API MUST also accept multipart file uploads.
- **FR-002**: Each entry MUST be reported with its own outcome: stored (with the new
  attachment), duplicate, or refused with the reason. One entry's failure MUST NOT stop
  the others.
- **FR-003**: Attachments MUST be validated exactly as uploads are today: type
  allow-list, 20 MB limit, per-owner cap, and content dedupe (the same bytes are not
  stored twice on one owner). Purchases MUST get the same content dedupe products have.
- **FR-004**: URL fetching MUST reuse the existing listing-image fetcher, not a second
  implementation.
- **FR-005**: The system MUST list a product's or a purchase's attachments with id,
  filename, content type, size, display order and a download URL.
- **FR-006**: The system MUST delete an attachment, removing its bytes when nothing else
  references them (existing behaviour).
- **FR-007**: The system MUST set the full display order of a product's or a purchase's
  attachments in one call. The list MUST name each of the owner's attachments exactly
  once; otherwise it is refused and nothing changes. Position 0 is the primary.
- **FR-008**: Every page that shows a product's or a purchase's attachments MUST show
  them in display order. A newly added attachment MUST go after the existing ones even
  after earlier deletions have left gaps.

**Orders: create**

- **FR-010**: The system MUST create a multi-line order in one transaction from vendor,
  order number, order date, optional customer reference, optional order-level data and
  lines.
- **FR-011**: Each line MUST name a product by internal code or product ID, or describe a
  new product inline with the same fields `add_product` takes. It takes a quantity and
  unit price, or packs, pack size and pack price, with the same rules as recording a
  single purchase with a pack; and optionally vendor item ID, listing title, listing
  URL, notes, line number and bundle label.
- **FR-012**: Line numbers default to 1..N in the order given (for add-lines, continuing
  after the order's highest existing number) and MUST be unique within the order.
- **FR-013**: Every line MUST be validated before any is written. A refusal MUST name
  the line (by its position in the request) and the field, with the message the web
  form gives, and MUST write nothing, including inline products.
- **FR-014**: Creating an order whose vendor and order number already have lines MUST
  be refused with a message naming the existing order.
- **FR-015**: The system MUST add lines to an existing order as a separate operation,
  with the same rules. Adding to an order that has no lines MUST be refused.
- **FR-016**: Order-level data MUST be optional: total, shipping, tax/duty, other fees
  (each a non-negative money amount), notes, and bundles (each a label unique within the
  order and a price). Storage follows D1 and D2.

**Receive**

- **FR-020**: The system MUST receive a whole order, or chosen lines of it, in one call
  and one transaction, with a received date that defaults to now.
- **FR-021**: Per line, the caller MAY give: the quantity actually received (amends the
  purchase); `count`, the shelf count after receipt; location and sub-location for the
  product; notes (replace the purchase's notes).
- **FR-022**: `count` MUST set the product's quantity absolutely, start tracking an
  untracked product, and date the count now. Without `count`, a tracked count MUST go up
  by the received quantity with its age unchanged, and an untracked product MUST stay
  untracked.
- **FR-023**: Location MUST be set as moving a product does (the sub-location is
  replaced: given, or cleared when a location is given without one).
- **FR-024**: Receiving MUST keep every existing effect: it clears a manual low/out flag,
  an already-received line's receipt is a no-op, and a received date before the line's
  order date is refused.
- **FR-025**: The system MUST receive individual purchases from any orders, or none, with
  the same per-line options (the Outstanding Products workflow).
- **FR-026**: All of a receive call MUST happen or none of it: any refused line leaves
  every line, count and location as it was.
- **FR-027**: The order page and Outstanding Products bulk-receive MUST use the same
  operation, with no per-line options, and behave as they do today.

**Read**

- **FR-030**: The system MUST list orders with vendor, number, date, line count and
  outstanding count, filterable by status (open, complete) and by vendor.
- **FR-031**: The system MUST return one order: its order-level data (or none) and every
  line with purchase ID, product (ID, code, description), quantity, unit price, pack
  size and price, line number, bundle label, vendor item ID, listing title and URL,
  notes, order and received dates, and attachment count.
- **FR-032**: The system MUST list outstanding purchases, as the Outstanding Products
  page does.
- **FR-033**: The system MUST return a product's full purchase history, oldest first.

**Purchases and orders: correct**

- **FR-040**: The system MUST record a single purchase for a product, with the same
  fields and rules as the web form.
- **FR-041**: The system MUST edit a purchase with the existing rules (absent leaves a
  field alone, blank clears it), including moving it to another order or line number and
  setting or clearing its bundle label.
- **FR-042**: The system MUST delete a purchase and report how many attachments went with
  it, leaving the product's count alone.
- **FR-043**: The system MUST edit an order's number, date and reference (never a merge)
  and its order-level data. The web order edit page MUST use the same operation.
- **FR-044**: Order-level data MUST follow its order when renumbered and MUST be removed
  when the order's last purchase is deleted or moved away.

**Other workflows**

- **FR-050**: Identifiers on an existing product: add and remove, with the existing
  validation and duplicate refusal.
- **FR-051**: Item photos: add by URL (new, on the existing JSON API) or base64, list,
  delete, and copy between items, with the existing photo validation.
- **FR-052**: Catalog a product from a listing URL through the existing JSON capture,
  surfacing its "decision required" answer as a refusal carrying the assessment.
- **FR-053**: Set an item active or inactive (existing behaviour).
- **FR-054**: Resolve a scanned code to an item, product or order line (existing
  behaviour).
- **FR-055**: List tags with their product counts; rename a tag; rename a category
  (existing behaviour).

**Cross-cutting**

- **FR-060**: Every operation above MUST be available both as a JSON API route and as an
  MCP tool, except multipart upload (JSON API only).
- **FR-061**: Every JSON write route this feature adds or extends MUST accept a request
  with no CSRF token. HTML form routes MUST still refuse one.
- **FR-062**: A refusal over the API or MCP MUST give the same message the web form
  would, and MUST write nothing (070 rule). MCP write tools MUST refuse rather than
  partially succeed, except where per-entry outcomes are the contract (FR-002).
- **FR-063**: Money values MUST be exact decimals. MCP MUST return them as decimal
  strings and accept strings or numbers.
- **FR-064**: Where the web UI and the API do the same thing, both MUST call the same
  service operation.
- **FR-065**: The order page MUST show the order's order-level data and bundles when
  there are any.
- **FR-066**: The user manual's REST API and MCP sections and the README feature bullets
  MUST document every new route and tool, and the MCP "Not offered" list MUST be updated.

### Deferred

- **DigiKey order capture by sales order number** (could): its review produces
  per-line decisions the operator makes against a rendered review, including product
  matches and pack conversions; that does not map cleanly onto one call. Left out, and
  the manual says so.
- **`app/api_client.py` methods** (could): nothing calls the new routes from the client
  today, and the client is additive-only, so methods can be added when a script needs
  them.
- **UI for reordering attachments**: not required by the issue; API and MCP only.

### Key Entities

- **Order**: still derived: the purchases sharing vendor and supplier order number.
- **Order details** (new): optional order-level facts for one vendor + order number:
  total, shipping, tax/duty, other fees, notes. At most one per order. Exists only while
  the order has lines.
- **Order bundle** (new): a named group of lines with one price, belonging to an order's
  details. Label unique within the order.
- **Purchase**: gains an optional bundle label naming one of its order's bundles.
- **Attachment**: unchanged; its display order becomes settable.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: The triggering workflow runs end to end over MCP alone: create products →
  record a 12-line order with total, shipping and one bundle → attach an image by URL and
  a PDF by base64 to products and one file to a purchase → set a primary attachment →
  list and get the order → receive some lines with count and location → receive the rest
  later → the order shows complete, with counts, count ages, locations and flags as
  specified. Verified by one automated test.
- **SC-002**: A bad line N in order create, add-lines or receive leaves zero lines,
  products, counts or locations changed (tested for each).
- **SC-003**: A retried order create writes zero duplicate lines.
- **SC-004**: Every existing receiving test (features 008, 041, 060, 062) passes
  unchanged.
- **SC-005**: With CSRF enabled, every new or extended JSON write route accepts a
  token-less request and the HTML form routes refuse one.
- **SC-006**: After a reorder, the product page shows attachments in the new order.
- **SC-007**: The schema change upgrades and downgrades cleanly and matches the ORM.

## Assumptions

- The issue's recommendations for D1–D3 are the owner's preference; the issue says to ask
  only if unsure.
- A bundle's price is the price of the whole bundle as invoiced; the lines in it may also
  carry their own unit prices (some invoices give both) and nothing reconciles them.
- Order-level totals are recorded as stated and are not checked against the lines (a
  vendor's invoice total includes things the lines do not).
- Lines created by order create are outstanding; an already-arrived order is received
  afterwards with the receive operation.
- Notes given on a receipt replace the purchase's notes, as on the receive screen.
- The base64 attachment form needs a filename and a content type; the content type is
  inferred from the filename extension when not given.
