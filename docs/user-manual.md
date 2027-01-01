# Workshop Inventory Tracking - User Manual

## Table of Contents

**Getting oriented**

1. [Getting Started](#getting-started)
2. [Overview](#overview)

**Inventory — tracking physical stock**

3. [Adding New Inventory](#adding-new-inventory)
4. [Label Printing](#label-printing)
5. [Managing Existing Inventory](#managing-existing-inventory)
   - [Photo Management](#photo-management)
6. [Advanced Search](#advanced-search)
   - [Find Stock for a Part](#find-stock-for-a-part)
7. [Batch Operations](#batch-operations)

**Product Catalog — what you bought, what it cost, where it came from**

8. [The Product Catalog](#the-product-catalog)
9. [Adding a Product](#adding-a-product)
    - [Deleting a Product](#deleting-a-product)
10. [Product Identifiers](#product-identifiers)
11. [Scanning Products](#scanning-products)
    - [Distributor Labels](#distributor-labels)
12. [Recording Purchases](#recording-purchases)
    - [Removing a Purchase Recorded in Error](#removing-a-purchase-recorded-in-error)
13. [Which Vendors Are Supported](#which-vendors-are-supported)
14. [Capturing an Order When You Place It](#capturing-an-order-when-you-place-it)
    - [When a Line Was Already Captured From Its Listing Page](#when-a-line-was-already-captured-from-its-listing-page)
    - [Amazon Orders](#amazon-orders)
    - [DigiKey Orders](#digikey-orders)
    - [McMaster-Carr Orders](#mcmaster-carr-orders)
15. [Backfilling Past Orders](#backfilling-past-orders)
16. [Printing Product Labels](#printing-product-labels)
17. [Stock Levels and Reordering](#stock-levels-and-reordering)
18. [Product Attachments](#product-attachments)
19. [Finding Products](#finding-products)
20. [Categories and Tags](#categories-and-tags)

**Across both halves**

21. [Locations and Vendors: One Shared Vocabulary](#locations-and-vendors-one-shared-vocabulary)
22. [Using a Handheld Scanner](#using-a-handheld-scanner)
23. [Data Export](#data-export)
24. [REST API](#rest-api)
25. [MCP Server](#mcp-server)
26. [Help and Utilities](#help-and-utilities)
27. [Tips and Best Practices](#tips-and-best-practices)
28. [Troubleshooting](#troubleshooting)
29. [Quick Reference Card](#quick-reference-card)

## Getting Started

### System Requirements
- Modern web browser (Chrome, Firefox, Safari, Edge)
- Internet connection for database access
- Barcode scanner (optional, keyboard wedge type recommended)

### First Time Setup
1. Open your web browser and navigate to the application URL
2. The application will automatically connect to the database
3. For data export functionality, ensure Google Sheets credentials are configured (optional)

### Main Navigation
- **Home** - Dashboard with application overview and quick actions
- **Add Item** - Add new inventory items
- **Search** - Advanced search and filtering
- **Inventory List** - View and manage all inventory
- **Move Items** - Batch move operations
- **Shorten Items** - Cut materials to length
- **Products** - The product catalog: what a part is, what it cost, where it came from
- **Products → Move Products** - Scan products into new locations, like Move Items
- **Products → Needs Action** - Products still missing a category or a location
- **Scan box** - In the header on every page; scan or type a product code or a JA ID from wherever you are

## Overview

The Workshop Inventory Tracking system has **two halves**, and knowing which one
you are in answers most questions about where to look.

**Inventory** is your physical stock -- metal, hardware and other workshop
materials. Every piece carries a JA ID, and cutting one in half leaves a history
that says so. It answers *what do I have, how long is it, and where is it?* The
inventory half tracks:

- **Physical Properties**: Length, width, thickness, weight
- **Material Information**: Type, shape, material composition
- **Threading Details**: Series, handedness, size, form
- **Location Tracking**: Current location and sub-location
- **Purchase Information**: Date, price, vendor details
- **Status**: Active/inactive status for each item

**The product catalog** is what you bought. It answers *what is this thing,
what did it cost, and where did it come from?* -- the question a part in a bin
six months later cannot answer for itself. The catalog half tracks
descriptions and specifications, barcodes and part numbers, purchases with their
vendors and prices, how many you have and what needs reordering, categories and
tags, and attachments such as datasheets and receipts.

The two are separate, and the distinction is the one worth holding onto: a
product is a *kind* of thing you buy; an inventory item is a specific piece of
stock with a JA ID and a cutting history. Buying a second reel of the same wire
adds a purchase to one product; cutting a bar in two makes a new inventory item.

They meet in exactly one place -- the vocabulary of locations and vendors, which
is shared across both halves. See
[Locations and Vendors: One Shared Vocabulary](#locations-and-vendors-one-shared-vocabulary).

## Adding New Inventory

### Using the Add Item Form

![Add Item Form](images/screenshots/user-manual/add_item_form.png)
*Add item interface showing all available fields for tracking materials*

1. **Navigate**: Click "Add Item"
2. **Required Fields** (marked with *):
   - **JA ID**: Unique identifier (e.g., "JA12345")
   - **Type**: Rod, Tube, Sheet, Hardware, etc.
   - **Shape**: Round, Square, Rectangular, etc.
   - **Material**: Steel, Aluminum, Brass, etc.

3. **Dimensions**: Enter measurements in inches
   - Length, width, thickness (as applicable)
   - Use fractions (e.g., "1 1/8") or decimals (e.g., "1.125")
   - Wall thickness for tubes

4. **Threading** (if applicable):
   - Series: UNC, UNF, M (metric), NPT, etc.
   - Handedness: Right or Left
   - Size: e.g., "1/4-20", "M10x1.5", "3/4-16"
   - Form: UN, ISO Metric, Acme, Trapezoidal, etc.

5. **Location Information**:
   - Location: Main storage area
   - Sub-Location: Specific bin, shelf, or section

6. **Purchase Details** (optional):
   - Purchase date, price, location
   - Vendor and part number

7. **Notes**: Additional information or special handling requirements

### Barcode Scanning
- **JA ID Field**: Scan barcode to automatically fill
- **Location Field**: Scan location barcode for consistency
- **Submit Code**: Scan ">>DONE<<" barcode to submit form

### Form Features
- **Auto-complete**: Previous entries suggest values as you type. The
  Thread Size, Purchase Location, Vendor, Location, and Sub-Location
  fields show database-backed suggestions in a dropdown when focused
  or typed into. Sub-Location suggestions are scoped to the currently
  entered Location. Material has its own taxonomy-backed selector.
  Programmatic clients can pull the same lists via the
  [`/api/inventory/field-suggestions/<field>`](#get-apiinventoryfield-suggestionsfield)
  endpoint.
- **Auto-save**: Form data is preserved if page refreshes
- **Validation**: Real-time feedback on field formats

### Streamlined Data Entry

#### Bulk Creation ("Quantity to Create")

![Bulk Creation Preview](images/screenshots/user-manual/bulk_creation_preview.png)
*Bulk creation preview showing sequential JA IDs that will be created*

The **Quantity to Create** field allows you to create multiple identical items with sequential JA IDs in a single form submission. This is ideal when you have multiple pieces of the same material that need individual tracking.

**How to use:**
1. Fill out the add item form completely with all item details
2. Set **Quantity to Create** to the number of items you want (1-100)
   - Default is 1 (single item)
   - For multiple items, a preview shows the JA ID range that will be created
3. Submit the form
4. For bulk creation (quantity > 1):
   - A modal appears showing all created JA IDs
   - You can print labels for all items from the modal
   - All items are identical except for their unique JA IDs

**What gets copied:**
- ALL fields: type, shape, material, dimensions, location, notes, vendor info, etc.
- Sequential JA IDs are automatically assigned starting from the next available number

**What doesn't get copied:**
- History (each item is a fresh record)

**Note:** Photos are not automatically copied during bulk creation. However, you can manually copy photos after creation using the photo copying feature (see [Photo Management](#photo-management)).

**Example use case:**
You receive 10 identical steel bars from a supplier. Instead of creating 10 separate entries, fill out the form once with all details and set "Quantity to Create" to 10. The system creates JA000001 through JA000010 (or whatever the next available numbers are) with identical specifications.

#### Carry Forward Button
The **Carry Forward** button (located in the top-right header) allows you to copy common field values from the previously added item into the current form. This is useful when adding multiple similar items.

**Fields copied forward:**
- Type, Shape, Material
- Location and Sub-Location
- Dimensions (length, width, thickness, wall thickness, weight)
- Thread Size, Series, and Handedness
- Vendor, Vendor Part Number, Purchase Location, and Purchase Date
- Notes

**Fields NOT copied (remain blank):**
- JA ID (you'll need to enter unique ID)
- Purchase Price
- Photos

**How to use:**
1. Add your first item normally
2. On the next add form, click **Carry Forward** to populate common fields
3. Enter the unique JA ID (and modify any fields as needed for the new item)
4. Submit as normal

#### Add & Continue Button
The **Add & Continue** button (green button next to "Add Item") submits the current item and immediately returns to a fresh add form, streamlining bulk entry workflows.

**How to use:**
1. Fill out the add item form completely
2. Click **Add & Continue** instead of **Add Item**
3. The item is saved and you're returned to a blank add form
4. Repeat for additional items
5. Use **Add Item** (blue button) for your final item to return to the inventory list

**When to use each:**
- **Carry Forward**: Adding multiple similar items (same material, location, etc.)
- **Add & Continue**: Adding multiple different items in sequence
- **Combined approach**: Use Add & Continue, then Carry Forward for maximum efficiency

## Label Printing

The system can print barcode labels for any JA ID using connected label printers. Labels can be printed from the Add Item form, Edit Item form, in bulk from the Inventory List, or in bulk immediately after creating a batch of items with the Add Item form's "Quantity to Create".

These are inventory labels, carrying a JA ID. Catalog products get their own
labels, carrying the product's internal code -- see
[Printing Product Labels](#printing-product-labels), which can also be printed
in bulk from the products list in the same way.

### Accessing Label Printing

#### From Add Item Form
1. Enter a valid JA ID (format: JA######)
2. The printer button (📄) will become enabled next to the JA ID field
3. Click the printer button to open the label printing dialog

#### From Edit Item Form
1. The printer button is always enabled since the JA ID already exists
2. Click the printer button next to the JA ID field
3. The label printing dialog will open

#### From Inventory List (Bulk Printing)
1. Navigate to the Inventory List page
2. Select one or more items using the checkboxes in the leftmost column
   - You can select items individually by clicking their checkboxes
   - Or use the "Select All" option from the Options dropdown to select all visible items
3. Click the "Options" dropdown button in the top-right corner
4. Select "Print Labels" from the dropdown menu
5. The bulk label printing dialog will open showing all selected items

#### After Creating a Batch of Items
1. On the Add Item form, set "Quantity to Create" to more than 1 and submit
2. A print dialog opens over the form listing every JA ID that was just created
3. Choose a label type and print, or dismiss the dialog — the items are already
   created either way, and dismissing changes nothing about them

### Using the Label Printing Dialog

1. **Select Label Type**: Choose from available label types:
   - **Sato 1x2**: Standard 1" × 2" labels
   - **Sato 1x2 Flag**: 1" × 2" labels with flag mode (rotated barcodes)
   - **Sato 2x4**: Larger 2" × 4" labels
   - **Sato 2x4 Flag**: 2" × 4" labels with flag mode
   - **Sato 4x6**: Large 4" × 6" labels
   - **Sato 4x6 Flag**: 4" × 6" labels with flag mode

2. **Set the Number of Labels**: "Number of labels" controls how many copies of
   this item's label to print. It accepts whole numbers from 1 to 99 and starts
   at 1. All the copies are produced in a single print job.
3. **Print Label**: Click "Print Label" to send the job to the printer
4. **Success Confirmation**: A green success message will appear when printing completes
5. **Auto-close**: The dialog automatically closes after successful printing

If the number of labels is blank, fractional, or outside 1–99, nothing is
printed and the dialog tells you the allowed range. The number is not clamped
for you — correct it and print again.

### Label Type Selection

#### Add Item Form
- Label type selection is **remembered** between uses
- Your last selected label type will be pre-selected the next time you print
- This helps speed up workflows when printing many similar labels

#### Edit Item Form
- Label type selection is **not remembered**
- You must select the label type each time
- This prevents confusion when editing different items

#### Inventory List (Bulk Printing)
- Label type selection is **not remembered** between sessions
- You must select the label type each time you open the bulk printing dialog
- All selected items will be printed with the same label type

#### The Number of Labels Is Never Remembered
Unlike the label type on the Add Item form, the label count is **not**
remembered. Every dialog opens at 1, on every surface. Printing five copies of
one label does not quietly arm the next print for five as well.

### Using the Bulk Label Printing Dialog

When printing labels for multiple items from the Inventory List:

1. **Review Selected Items**: The dialog displays all selected items with their JA IDs
2. **Select Label Type**: Choose the label type to use for all selected items
   - The same label type will be used for all items in the batch
3. **Set Labels per Item**: "Labels per item" is how many labels each selected
   item gets — not how many items there are. Three items at 2 labels per item
   produces six labels. It accepts whole numbers from 1 to 99 and starts at 1.
4. **Print All Labels**: Click "Print All Labels" to start the batch printing process
5. **Monitor Progress**: A progress bar shows the printing status
   - Current item being printed, and its label count when above 1
   - Number of items completed
   - Percentage complete
6. **Review Results**: After completion, the dialog shows:
   - How many labels were printed and how many items they covered, as
     `Complete: 6 labels for 3 items, 0 failed`
   - Number of failures (if any)
   - Detailed error messages for any failed prints
   - An item whose print failed counts as **zero** labels, never a partial
     number — all of one item's copies are a single print job
7. **Close or Retry**: Click "Done" to close the dialog
   - Your item selection remains unchanged for convenience
   - You can retry printing if needed

The dialog offered after a batch creation works the same way, with one thing
worth calling out: its "Labels per item" always starts at 1, whatever quantity
produced the batch. Creating 8 items does not mean 8 labels each — those are
two different numbers and the dialog keeps them apart.

**Tips for Bulk Printing:**
- Print labels in batches of similar sizes to ensure label consistency
- Review the selected items list before printing to avoid mistakes
- If some labels fail to print, the dialog will show which ones need to be retried
- The progress bar helps monitor large batch jobs

### Supported Printers

The system supports Sato label printers with the following configurations:
- **sato2**: 1" × 2" label printer
- **sato3**: 2" × 4" label printer  
- **SatoM48Pro2**: 4" × 6" label printer

### Flag Mode Labels

Flag mode creates labels with rotated barcodes at both ends, making them easier to read when wrapped around cylindrical objects like rods or tubes.

### Troubleshooting Label Printing

#### Printer Not Responding
- Verify the printer is powered on and connected
- Check that the correct printer driver is installed
- Ensure the printer name matches the system configuration

#### Label Format Issues
- Verify you selected the correct label type for your printer
- Check that labels are loaded correctly in the printer
- Ensure label size matches the selected type

#### Barcode Scanning Issues
- Use high contrast settings if barcodes appear faint
- Verify label material is compatible with your scanner
- Clean scanner lens if having reading difficulties

## Managing Existing Inventory

![Edit Item Form](images/screenshots/user-manual/edit_item_form.png)
*Edit interface with complete item details, photo management, and history access*

### Viewing Inventory
1. **Inventory List**: View all items with sorting and filtering
2. **Search Results**: View items matching search criteria
3. **Item Details**: Click any item to view complete information

#### Inventory List Filters
The inventory list page provides several filters to help you find items:

- **Status**: Filter by item status
  - **Active Only** (default): Shows only active/available items
  - **Inactive Only**: Shows only inactive/used items
  - **All Items**: Shows both active and inactive items
- **Type**: Filter by item type (Bar, Sheet, Tube, Channel, etc.)
- **Material**: Search/filter by material name
- **Search**: Search across JA ID, location, and notes fields

All filtering happens instantly as you type or change selections. You can also click column headers to sort the results.

### Updating Items
- Edit items directly through the web interface
- Navigate to any item's edit page from inventory list or search results
- All fields can be updated except JA ID (which identifies the item)

### Duplicating Items
The **Duplicate** button on the edit page allows you to create copies of existing items with new sequential JA IDs. This is useful when you acquire more of the same item.

**How to use:**
1. Navigate to the edit page for the item you want to duplicate
2. Click the **Duplicate Item** button in the page header
3. In the modal that appears:
   - View a summary of the item being duplicated
   - Set the quantity (1-100) of duplicates to create
   - Preview shows the JA ID range that will be created
4. If you have unsaved changes on the edit form:
   - Choose whether to **Save changes** (apply edits to source and duplicates) or **Discard changes** (use original values)
5. Click **Create Duplicates**
6. Success message confirms creation

**What gets duplicated:**
- ALL fields: type, shape, material, dimensions, threading, location, vendor info, notes, etc.
- **Photos**: ALL photos are automatically copied from the source item to each duplicate
- Sequential JA IDs are automatically assigned

**What doesn't get duplicated:**
- History (duplicates have no modification history)
- Timestamps (duplicates get current date/time)

**Photo Copying:** When duplicating items, all photos from the source item are automatically copied to each new duplicate. The system uses efficient storage - photo data is shared between items rather than duplicated, saving storage space.

**Example use case:**
You have an item JA000050 (a 36" steel bar) and acquire 5 more identical bars. Open JA000050's edit page, click Duplicate, set quantity to 5, and create. The system creates JA000051 through JA000055 with identical specifications.

### Photo Management

The system allows you to attach photos to inventory items and copy photos between items. Photos can be automatically copied during item duplication or manually copied between any items.

#### Uploading Photos

![Photo Upload Interface](images/screenshots/user-manual/photo_upload.png)
*Photo upload interface for attaching images to inventory items*

Photos can be uploaded when adding or editing items:
1. Navigate to the Add Item or Edit Item page
2. Scroll to the **Photos** section
3. Click **Choose Files** or drag and drop images
4. Supported formats: JPEG, PNG, WebP, PDF
5. Multiple photos can be uploaded at once
6. Photos are automatically resized to three sizes: thumbnail, medium, and original

#### Viewing Photos

![Photo Gallery](images/screenshots/user-manual/photo_gallery.png)
*Gallery view showing multiple photos attached to an item*

- **Inventory List**: Photo count displayed in the table (e.g., "📷 3" indicates 3 photos)
- **Item Details Modal**: Click any item to view full-size photos in a gallery
- **Edit Page**: View and manage all photos for an item

#### Downloading Photos

Both the gallery card and the full-size viewer offer a download:

- The download button on a photo's card saves that file.
- Opening a photo full size and pressing **Download** saves the same file.

Either way you get the **original** file as it was uploaded -- full size rather
than the preview the gallery shows, and under the name it was uploaded with.
PDFs come back as the PDF, not as the generated preview image.

#### Removing Photos

On the Add Item and Edit Item pages, each photo carries a tick box:

- Tick several and press **Delete Selected** -- one confirmation, naming how
  many photos are going, then they all go.
- **Select all** takes every photo in the gallery; pressing it again clears the
  selection.
- The trash button on a single photo removes just that one and asks about that
  one.

The gallery in the item details modal is read-only, so it offers none of these.

#### Copying Photos Between Items

There are two ways to copy photos between items:

##### 1. Automatic Photo Copying (During Duplication)

When duplicating items, photos are **automatically copied** to all new duplicates:
- Navigate to the edit page for an item with photos
- Click **Duplicate Item**
- Set the quantity of duplicates to create
- Click **Create Duplicates**
- All photos from the source item are copied to each new duplicate
- Success message shows: "Item duplicated as [JA ID]. N photos copied."

**Storage Efficiency:** The system uses smart storage - photo data is shared between items rather than duplicated, saving disk space.

##### 2. Manual Photo Copying (From Inventory List)

For copying photos between existing items, use the photo clipboard workflow from the Inventory List page:

**Step 1: Copy Photos**
1. Navigate to **Inventory List** (`/inventory`)
2. Select **one item** that has photos (the source item)
   - The "Copy Photos From This Item" option is only enabled when:
     - Exactly one item is selected, AND
     - That item has at least one photo
3. Click **Options** dropdown → **Copy Photos From This Item**
4. A banner appears showing: "📋 N photo(s) from [JA ID] ready to paste. Select target items and click 'Paste Photos'."
5. The selection is automatically cleared, ready for you to select target items

**Step 2: Paste Photos**
1. Select **one or more target items** (items that will receive the photos)
2. Click **Options** dropdown → **Paste Photos To Selected**
3. Confirm the paste operation
4. Photos are **appended** to any existing photos on the target items (not replaced)
5. Success message shows: "Copied N photo(s) to M item(s)"
6. Photo clipboard is automatically cleared

**Additional Options:**
- **Clear Photo Clipboard**: Cancel the copy operation without pasting
- The photo clipboard persists across page navigation within the same browser session

**Example Workflow:**
You just created 5 new metal rod items (JA000550-JA000554) and want to copy photos from an existing similar item (JA000123):
1. Go to Inventory List
2. Find and select item JA000123
3. Click Options → "Copy Photos From This Item"
4. Search/filter for items JA000550-JA000554
5. Select all 5 new items
6. Click Options → "Paste Photos To Selected"
7. Confirm the operation
8. All 3 photos from JA000123 are now on each of the 5 new items

**Photo Copying Rules:**
- Photos are **appended** to existing photos (not replaced)
- If a target item already has 2 photos and you paste 3 photos, it will have 5 photos total
- The display order is preserved from the source item
- Source item's photos remain unchanged
- Storage is efficient - photo data is shared, not duplicated

#### Deleting Photos

To delete a photo from an item:
1. Navigate to the Edit Item page
2. Find the photo in the Photos section
3. Click the **Delete** button next to the photo
4. Confirm the deletion
5. If other items share the same photo, only the association is removed (photo data remains for other items)
6. If no other items use the photo, it is completely removed from the system

### Item Status
- **Active**: Available for use
- **Inactive**: Used up, cut down, or removed

### Parent-Child Relationships & Item History
- When items are shortened, complete history is tracked
- Original item becomes inactive while maintaining full record
- New item references parent item for traceability

#### Viewing Item History

![Item History View](images/screenshots/user-manual/history_view.png)
*History modal showing complete modification timeline for an item*

**Multiple Access Points:**
- **📋 Inventory List**: Clock icon (🕒) in the Actions column of any item
- **🔍 Search Results**: Clock icon (🕒) in the Actions column of search results
- **👁️ Item Details Modal**: "View History" button in modal footer (both list and search views)
- **✏️ Edit Form**: "View History" button in the page header

**History Modal Features:**
- **Timeline Display**: 
  - Most recent changes at the top
  - Visual indicators for active (green) vs inactive (gray) entries
  - Complete dimension changes and modification notes
  - Timestamps for when each version was created/modified
- **Summary Information**: Total versions, active items, and inactive items count
- **Easy Navigation**: Seamlessly transitions between details and history views

#### Technical Details
- **Item History API**: Access complete modification history via `/api/items/{JA_ID}/history`
  - Returns chronological list of all versions of an item
  - Shows active/inactive status for each version
  - Includes dimensions, dates, and modification details
- **Multi-Row Support**: System properly handles multiple database entries per JA ID
  - UI always displays current active item data
  - Historical versions remain accessible via API and History UI
  - Search and filtering only return active items by default

## Advanced Search

### Search Interface

![Advanced Search Form](images/screenshots/user-manual/search_form.png)
*Advanced search interface with range queries, filters, and multiple criteria*

Access via "Search" menu

![Search Results](images/screenshots/user-manual/search_results.png)
*Search results displaying matching items with all relevant details*

### Filter Categories

#### 1. Basic Filters
- **Status**: Active/inactive items
- **Type**: Rod, tube, sheet, hardware, etc.
- **Shape**: Round, square, rectangular, etc.
- **Material**: Hierarchical material search with autocomplete (see below)

#### 2. Dimension Ranges
- **Length**: Min and max values
- **Width**: Min and max values  
- **Thickness**: Min and max values
- **Wall Thickness**: Min and max values
- **Weight**: Min and max values

#### 3. Threading
- **Thread Series**: UNC, UNF, M, NPT, etc.
- **Thread Handedness**: Right/left
- **Thread Size**: Specific size patterns
- **Thread Form**: UN, ISO Metric, Acme, etc.

#### 4. Location
- **Location**: Main storage areas
- **Sub-Location**: Specific locations

#### 5. Purchase Information
- **Purchase Date Range**: Date range filters
- **Vendor**: Specific suppliers
- **Price Range**: Cost filters

#### 6. Text Search
- **Notes**: Search within notes field
- **Vendor Part**: Search part numbers

### Hierarchical Material Search

The material search field features intelligent autocomplete and hierarchical matching:

**Autocomplete Features:**
- **Progressive Disclosure**: Shows top-level material categories when empty
- **Smart Filtering**: Type to filter across all taxonomy levels
- **Navigation Mode**: Browse through categories → families → specific materials
- **Keyboard Support**: Navigate suggestions with arrow keys, select with Enter

**Hierarchical Matching:**
When you search for a material, the system automatically includes all sub-materials in the hierarchy:
- Searching for **"Aluminum"** (category) returns items made of:
  - "Aluminum" (exact match)
  - "6000 Series Aluminum" (family)
  - "6061-T6", "6063-T5" (specific alloys)
  - All other aluminum sub-materials
- Searching for **"6000 Series Aluminum"** (family) returns items made of:
  - "6000 Series Aluminum" (exact match)
  - "6061-T6", "6063-T5", etc. (specific alloys in this family)
- Searching for **"6061-T6"** (specific material) returns:
  - Only items made of "6061-T6" (leaf materials have no children)

This hierarchical search makes it easy to find all items of a general material type without needing to remember every specific alloy or variant.

### Search Tips
- **Multiple Filters**: Combine filters for precise results
- **Range Queries**: Use min/max for dimensions
- **Hierarchical Materials**: Search broad categories to find all variants
- **Export Results**: Download search results as CSV
- **Bookmark Searches**: Save frequently used search URLs

### Find Stock for a Part

![Find Stock Form](images/screenshots/user-manual/find_stock_form.png)
*Describing the piece you need: material, shape, dimensions and an optional tolerance on each*

Access via **Inventory → Find Stock for a Part**.

The Advanced Search above answers *which records carry these measurements*. This
one answers a different question: **I need a piece of this material this big —
what on the shelves can give me one?**

That difference matters more than it sounds. Length, Width and Thickness are
three separate labelled fields, and the Advanced Search compares each one against
its own namesake — so a bar recorded as 0.5 × 4 × 3 does not answer a search for
0.5 × 3 × 4, though it is the same bar and would be turned the same way in the
vise. Find Stock ignores the labels. It works out what solid each item's record
describes, and asks whether the piece you need can be cut out of it, in any
orientation and whatever shape the stock happens to be.

#### Describing the piece

- **Material** — matched hierarchically, exactly as it is in the Advanced
  Search: asking for Aluminum finds 6061-T6.
- **Shape** — the shape of the piece **you need**, not of the stock. Rectangular
  takes a length, a width and a thickness; Round takes a diameter and a length.
- **Dimensions** — the smallest block the finished part will fit inside.
- **Tolerance** — beside each dimension, how far *under* the stated size a piece
  of stock may be and still be offered. Leave one blank and that dimension is
  held exactly. Tolerance is per dimension on purpose: a length is usually
  forgiving where a finished thickness is not, and one number for the whole
  request would buy slack on the length at the price of returning stock that is
  too thin.

#### What comes back

Every active item of that material the piece can be made from, **closest fit
first** — measured as the cross-section you would have to machine away, so an
item of exactly the right size is always at the top and a piece of the right
diameter beats a fatter, shorter one whatever its length. Cutting to length is a
bandsaw operation and the remainder goes back on the shelf; what is actually lost
is what becomes chips.

Results use the same table as the inventory list and the Advanced Search, with
the same row actions and the same checkboxes for bulk operations, plus one extra
column:

- **Fit** — the stock's cross-section in the orientation that works, the part's,
  and the exact difference between them. A result that only qualifies because a
  tolerance was allowed is marked *Within tolerance* and names the dimensions
  that used theirs.

Every search reports what it looked at, above the results:

- **considered** — how many active items of that material were examined.
- **skipped for a missing dimension** — records that do not carry a measurement
  the fit test needs, so they could not be judged. A channel that records nothing
  dimensional, or a threaded rod with no diameter, lands here.
- **skipped as hollow** — anything with a wall thickness. A 3" square tube cannot
  yield a 2" solid round: its outside dimensions describe a shell.

Those counts are what make an empty result trustworthy. "Nothing fits" with 40
items considered means your stock is all too small; with 0 considered it means
you have none of that material; and a large "skipped for a missing dimension"
count means the answer is only as good as the records.

#### What it does not do

- **Hollow stock is never offered**, and the piece you ask for is always solid.
  To find a length of tube by its recorded measurements, use the Advanced Search.
- **Inactive items are never offered** — they are not on the shelf.
- **Nothing is reserved.** This finds material; it does not lay claim to it.
- **Kerf and clean-up are yours.** The only allowance applied is the tolerance
  you set.

## Batch Operations

![Batch Operations Menu](images/screenshots/user-manual/batch_operations_menu.png)
*Dropdown menu showing available bulk operations for selected items*

### Moving Items

![Move Items Interface](images/screenshots/user-manual/move_items.png)
*Batch move interface for relocating multiple items efficiently*

The Move Items feature allows you to efficiently relocate multiple inventory items in a single batch operation. The system supports moving items to both primary locations and optional sub-locations.

There are three ways in: scan items on the Move Items page one at a time, scan
several items that are all going to the same place and then their location once,
or pick them from a list first and let the page start with them already loaded.

#### Scanning Several Items to One Location

When the items in your hand are all going to the same place, scan every item's
JA ID first, then the location once:

1. **Scan each JA ID** one after another. From the second one on, the page lists
   them under *Awaiting a Destination* with each item's current location. Nothing
   is queued yet.
2. **Scan the location.** Every item in the list is queued for it.
3. **Sub-location (optional)**: scan or type one next and it applies to **all**
   of them. Scanning another JA ID instead starts the next move.

- **A mistake in the list?** A JA ID already waiting or already queued is refused
  with a message. Use the **×** on a row to take an item out before you scan the
  location.
- **Validate waits for the location.** While items are waiting, Validate &
  Preview is unavailable and `>>DONE<<` does not queue them; scan their location
  or remove them first.
- **Forgot a location?** If you scan the next JA ID without scanning the previous
  item's location, the two simply wait together for the next location. Remove
  one from the list if they belong in different places.

#### Moving a Group of Selected Items

When a batch of items is all going to the same place — a shelf being cleared, a
bin being consolidated — pick them from a list and give the destination once
instead of scanning every item.

1. **Select the items**: On the Inventory List or the Advanced Search results,
   tick the checkbox on each item you want to move. "Select All" in the Options
   dropdown selects everything currently shown, so filtering or searching first
   is usually the quickest way to get the set you want.
2. **Options → Bulk Move Selected**: The Move Items page opens with those items
   already listed, showing each one's current location, and tells you how many
   are waiting for a destination.
3. **Scan the destination once**: Scan or type one location, and every selected
   item is queued for it. Nothing else is asked for.
4. **Sub-location (optional)**: Scan or type a sub-location next and it applies
   to **all** of the items you selected, not just the last one.
5. **Validate and execute**: Exactly as for scanned items — the two are the same
   thing once queued.

A few things worth knowing:

- **You can keep scanning.** After the group is queued the page returns to its
  normal behavior, so you can add more items by hand and move the whole batch
  together.
- **The destination is asked for first.** Until you give one, a JA ID or a
  sub-location is refused with an explanation — there is nothing yet for them to
  attach to.
- **Nothing is dropped silently.** If an item you selected has since been
  deleted, or is no longer the active row for its JA ID, it is named on screen
  with the reason and the rest of the selection proceeds without it.
- **Clearing the queue starts over.** The selection cannot be re-fetched by
  scanning another location, so clearing the queue returns the page to ordinary
  scanning.

An item's own row also has **Move** and **Shorten** actions in its dropdown
menu, which open the matching page with just that item already loaded. A single
item works exactly like a group of one.

#### Move Workflow

1. **Navigate**: Click "Move Items" in the main menu
2. **Scan Pattern**: Follow this sequence for each item:
   - **Scan JA ID**: Scan or enter the item's barcode (e.g., JA000123)
   - **Scan Location**: Scan or enter the new primary location (e.g., M1-A, T-5, Other)
   - **Scan Sub-Location** (optional): Scan or enter the sub-location (e.g., Bin-3, Shelf-B)
     - Sub-locations can be any text format
     - If no sub-location is needed, skip this step
   - **Next Item or Finalize**:
     - Scan the next item's JA ID to finalize the current move and start a new one
     - OR scan ">>DONE<<" to finalize the current move

3. **Review Queue**:
   - All queued moves appear in the table with item details
   - Each row shows: JA ID, current location, new location, and new sub-location (if specified)
   - Items remain in the queue until you execute the batch

4. **Validate Moves**:
   - Click "Validate & Preview" to check all queued moves
   - System verifies that all JA IDs exist in the database
   - Any issues are highlighted for correction

5. **Execute Moves**:
   - Click "Execute Moves" to apply all changes
   - Confirm the operation when prompted
   - All items are updated simultaneously
   - Success message confirms completion

#### Location Patterns

The system recognizes these location patterns:
- **M-locations**: M1, M2-B, M15-ZZ (materials storage)
- **T-locations**: T1, T-5, T10 (tool/temporary storage)
- **Other**: For non-standard locations
- **Sub-locations**: Any text format for specific bin, shelf, or section

#### Moving Without Sub-Location

When moving an item to a new location without specifying a sub-location, the system **clears any existing sub-location** for that item. This ensures location data stays clean and accurate.

**Example:**
- Item JA000100 is currently at "M1-A / Bin-3"
- You move it to "M2-B" (without specifying sub-location)
- Result: Item is now at "M2-B" with no sub-location (Bin-3 is cleared)

#### Workflow Examples

**Example 1: Simple Move (No Sub-Location)**
```
Scan: JA000100
Scan: M2-B
Scan: >>DONE<<
```
Result: JA000100 moved to M2-B (sub-location cleared if it had one)

**Example 2: Move with Sub-Location**
```
Scan: JA000200
Scan: M3-C
Scan: Shelf-A
Scan: >>DONE<<
```
Result: JA000200 moved to M3-C / Shelf-A

**Example 3: Several Items to One Place**
```
Scan: JA000400
Scan: JA000401
Scan: JA000402      (all three now await a destination)
Scan: M6-A
Scan: Bin-4         (applies to all three)
Scan: >>DONE<<
```
Result: JA000400, JA000401 and JA000402 all moved to M6-A/Bin-4

**Example 4: Batch Move Multiple Items**
```
Scan: JA000300
Scan: M4-D
Scan: Bin-1
Scan: JA000301      (this finalizes JA000300's move)
Scan: M4-D
Scan: Bin-2
Scan: JA000302      (this finalizes JA000301's move)
Scan: M5-E
Scan: >>DONE<<      (this finalizes JA000302's move)
```
Result: Three items moved - JA000300 to M4-D/Bin-1, JA000301 to M4-D/Bin-2, JA000302 to M5-E

#### Tips for Efficient Moving

- **Barcode Scanner**: Use a keyboard wedge barcode scanner for fastest data entry
- **Batch Related Items**: Scan every item going to the same location, then the location once
- **Review Before Execute**: Always validate the queue before executing to catch errors
- **Clear Sub-Locations**: When reorganizing, move items without sub-locations first to clear old data
- **Manual Entry Mode**: Check the "Manual Entry Mode" checkbox if you need to type values instead of scanning

### Shortening Items

![Shorten Items Interface](images/screenshots/user-manual/shorten_items.png)
*Interface for cutting materials to length and creating child items*

1. **Navigate**: "Shorten Items" menu
2. **Item Selection**: Enter or scan item JA ID
3. **New Length**: Specify remaining length after cut
4. **New ID**: Assign new JA ID for shortened piece
5. **Automatic**: Original item becomes inactive, new item created

Loading a different JA ID clears the new length and the confirmation, so nothing
typed for one item is applied to the next.

## The Product Catalog

The **inventory** side of this application tracks metal stock by JA ID. The
**product catalog** answers a different question: *what is this thing, what did
it cost, and where did it come from?* It exists because a part in a bin months
after purchase is unidentifiable without it, and reaching for a vendor page to
find out is the work this removes.

The two are separate. A product is a *kind* of thing you buy; an inventory item
is a specific piece of stock with a JA ID and a cutting history. Nothing in this
half touches the inventory tables.

![Product Detail](images/screenshots/user-manual/product_detail.png)
*A product page: what it is, what it cost, where it came from, and how many are on hand*

The **Vendor Pages** row in a product's Details panel links straight to the item
at Amazon, McMaster-Carr or DigiKey, built from the product's identifiers for
those vendors: an ASIN, a McMaster part number, a DigiKey part number. Each
opens in a new tab. DigiKey's link is a search for the part number, which
DigiKey redirects to the part's own page. A product with no identifier for one
of these vendors has no Vendor Pages row.

## Adding a Product

**Products → Add Product**, or scan something the catalog does not recognize
yet.

![Add Product Form](images/screenshots/user-manual/product_add_form.png)
*The Add Product form -- only Description is required*

Only the description is required, and it is the most important field on the form:
it is what prints on the label, and it is what you will read when you pick the
bin up. Write it the way you would say it out loud.

- **Description** -- your own words. This is the product's identity.
- **Manufacturer / Manufacturer Part Number** -- optional.
- **Specifications** -- free-form. Voltage, thread pitch, tolerance; whatever you
  will want to know later. Nothing generates this for you.
- **Category** -- slash-separated: `electronics/dev boards/esp32 & esp8266`. The
  suggestions are the branches of the [category taxonomy](category-taxonomy.md),
  offered whether or not anything is filed in them yet, so you pick a branch
  rather than retyping one from memory. They are suggestions and not a
  whitelist: typing something the taxonomy does not name still works, and still
  creates it.
- **Tags** -- comma-separated, and they cut across categories.
- **Storage Location** -- optional, and free text. As you type, it suggests
  locations already recorded *anywhere* in the application -- on metal stock as
  well as on other products. The suggestions never restrict what you can type.
- **Sub-Location** -- optional. The bin or drawer within the location, the same
  way an inventory item records one. Its suggestions are scoped to whatever you
  put in Storage Location, so filling in `Drawer 3` first offers you the bins
  already used in `Drawer 3`. A product with no sub-location is perfectly
  ordinary -- products that predate this field simply have none.
- **Identifier** -- a manufacturer part number, a retail barcode, or a vendor's
  own item id. See [Product Identifiers](#product-identifiers).

Every product is given an **internal code** the moment it is created -- `WIT`
followed by ten characters. You do not type it and you cannot choose it. It is
what makes a product scannable before any label has been printed.

If the connection drops while you are part-way through writing a description, the
text is kept in the browser. Come back to the form and it offers to restore it.

### Deleting a Product

For a product added by mistake, or a duplicate. **Delete** on the product's page opens a
confirmation page that lists what goes with it: its identifiers, attached files,
specifications, tags, count, stock flag and notes. Deleting is permanent; there is no undo.

- **A product with purchases cannot be deleted**, whether or not they have arrived, because
  its price and order history would go with it. If the purchases were recorded in error
  too, [delete them](#removing-a-purchase-recorded-in-error) first.
- **Its identifiers become free.** The message afterwards lists them. When deleting a
  duplicate, add the ones that belong to the product you kept, so that scanning or
  capturing that listing finds it.
- **Its label stops working.** Scanning it says that no product carries the code.

## Product Identifiers

A product can carry any number of coded names, of five kinds:

| Kind | What it is |
|---|---|
| `INTERNAL` | This system's own code. Generated, never typed. |
| `MPN` | The manufacturer's part number. |
| `GTIN` | A retail barcode -- UPC-A, EAN-13, GTIN-8 or GTIN-14. |
| `VENDOR` | A vendor's own item id, such as an Amazon ASIN. |
| `DISTRIBUTOR` | A distributor's part number, such as a DigiKey number. |

**Barcodes are normalized on the way in.** A UPC-A and its EAN-13 rendering are
the same trade item, so both are stored as the same 14-digit key and both scan
back to the same product. You do not have to know or care which form the scanner
read.

A barcode that fails its check digit is refused, because a mistyped barcode that
silently "works" is worse than one that does not. If you know the value is right
anyway -- some vendors print odd ones -- tick **Store even if the barcode fails
validation** and it is kept, with the override recorded on the row so it is
visible later rather than silent. There is one exception with no override: a
barcode reading as all zeros is what a scanner emits when it fails to read
anything, so it is always refused. Rescan it.

**Vendor and distributor identifiers are scoped to their vendor.** An ASIN only
means anything within Amazon. If a vendor reuses an item id for a completely
different product -- and they do -- the catalog will not merge the two, because
a product's identity is its own record and never one of its names. You can delete
every identifier a product has and the product is still there.

### Adding and removing one

The Add Product form offers a first identifier, but nothing about an identifier
is fixed at creation. The product's **Identifiers** card carries an **Add
identifier** button and a remove control on each row, so a barcode read off a box
later, a manufacturer part number found on a datasheet, or a second vendor's item
number off an invoice all have somewhere to go.

The type list is the same one the Add Product form offers, and so are the rules --
the check digit, the override, the all-zero refusal and the vendor requirement all
behave exactly as they do at creation. What you see listed afterwards is what was
stored, which for a barcode is the 14-digit key rather than the twelve digits you
typed.

Two refusals are worth knowing by sight:

- **A value another product already has.** Nothing is stored and nothing is
  merged; the card names the product that holds it and links you there, and you
  decide which of the two is right.
- **A vendor or distributor identifier with no vendor.** Those only mean anything
  within a vendor, so the vendor is not optional for them.

There is no edit. To correct an identifier, remove it and add the right one --
removal asks first, and removing the last one leaves the product exactly where it
was, still findable by its internal code.

**This is how a product cataloged before mid-August 2026 is made scannable.** A
barcode captured then was recorded as a specification row rather than as a `GTIN`
identifier, so scanning it found nothing. Read the number off the product's
specifications, add it here as a `GTIN`, and the scan lands.

## Scanning Products

There is a scan box in the header on every page, so a scan starts wherever you
already are. It also accepts typing, if you would rather. It takes inventory JA IDs
as well as product codes: scan or type `JA000123` and that item's edit page opens.

A scan always gets an answer, even when nothing matches:

| What you scanned | What happens |
|---|---|
| An inventory JA ID (`JA` and six digits) | That item's edit page opens, or "not found" if there is no such item |
| An internal code, or a barcode you have cataloged | The product opens |
| An internal code no product carries, such as a deleted product's label | A message saying so |
| A manufacturer's own 2D barcode | Exactly as though you had scanned the plain barcode it carries |
| A valid barcode you have not cataloged | A create form, with the barcode already attached |
| A distributor's 2D label | A create form, filled in from the label |
| An ASIN you have recorded | The product opens |
| Anything else | A search, carrying what you scanned |

**A manufacturer's 2D code needs nothing from you.** Many boxes carry the retail
barcode a second time inside a square 2D symbol, wrapped up with a label saying
which number it is. Scan either mark and you land in the same place. If the same
symbol also carries a lot number or a date, those are ignored rather than
getting in the way. A number that fails its check digit is still refused here,
just as it is when printed plainly -- you get a search, not the wrong product.

Scanning a product you already hold offers **add a purchase to this product**, and
offers to receive any order you have outstanding for it -- because at the
receiving bench, the thing in your hand is usually the thing you just ordered.

### Distributor Labels

DigiKey and Mouser print a 2D label carrying the manufacturer part number, the
quantity and your order references. Scanning one produces a filled-in draft, with
**every value editable before you save** -- values are taken exactly as printed
and nothing is reformatted or rejected on your behalf.

If the label is damaged, or carries only fields this catalog has no home for,
you get a search with the raw scan shown rather than a silent failure. You can
always read it yourself and type what you need.

> This depends on the scanner passing through the field separators inside the
> label. If distributor scans suddenly come out as one run-together string, that
> is the setting to check.

## Moving Products

**Products → Move Products** puts products away, or moves them, by scanning:
the same page and the same scanner workflow as [Moving Items](#moving-items),
but for products. It is the quick way to give a box of newly labelled products
their locations without opening each one's edit form.

For each product:

1. **Scan the product's label** -- the `WIT…` code printed on it. A code typed
   in lower case is fine.
2. **Scan the location.** A product's location is any text -- `WoodshopShelf`,
   `eShop Shelf3`, or an item location such as `M1-A`.
3. **Scan a sub-location** (optional), e.g. `Drawer 3` or `M8`. Anything
   scanned straight after a location, other than a product or item label, is
   taken as its sub-location, even text that looks like an item location. So
   to fix a wrong location, remove the row from the queue and scan the product
   again.
4. Scan the next product's label, or `>>DONE<<` when you have finished.

Then **Validate & Preview** and **Execute Moves**, exactly as for items.

**Several products going to the same place** -- ten labelled bags for one shelf
-- need the location only once: scan every product's label, then the location,
then (optionally) a sub-location, which applies to all of them. The waiting
products are listed under *Awaiting a Destination* until the location is
scanned, and the **×** on a row takes one out. See
[Scanning Several Items to One Location](#scanning-several-items-to-one-location);
it works the same way here, except that, as above, anything that is not a
product or item label is taken as the location.

- **A product with no location yet** is fine: its current location shows as
  *None* in the queue, and the move gives it one.
- **Moving replaces the sub-location.** If you do not scan one, any existing
  sub-location is cleared; the queue shows *Cleared* in red before you execute.
- **Only location and sub-location change.** Nothing else about the product is
  touched.
- **Inventory item labels are refused.** A `JA…` label scanned here is not taken
  as a sub-location; the page tells you to use Move Items instead.
- **A code that matches no product** is queued, then marked *not_found* when
  you validate. Remove it from the queue before executing.

A product's own page has a **Move** button that opens Move Products with that
product already loaded, waiting for you to scan where it is going.

## Recording Purchases

**Add Purchase** on a product records one acquisition: vendor, item id, listing
title, order date, quantity, unit price and order reference.

If it came as packs, fill in **Packs Bought**, **Paid for the Pack** and **Units in
the Pack** instead of working out Quantity and Unit Price yourself. They behave
exactly as they do when capturing an order -- see
[When it is sold as a pack](#when-it-is-sold-as-a-pack).

Leave **Received Date** blank while the order is still on its way. That blank is
the entire representation of "outstanding" -- there is no separate status to keep
in step with it.

Buying the same thing again adds a second purchase to the same product. It does
not create a duplicate. The product page shows the whole history oldest-first
with the most recent price called out. A purchase that carries an order number
links to that order's screen from its **Vendor** cell.

### Removing a Purchase Recorded in Error

Sometimes a purchase gets written that should not have been -- a duplicate, a
line captured twice by two different routes, an order you captured from the
wrong page. The **trash button** on the row removes it.

You can reach it from two places, and they behave identically:

- the **Purchase History** table on the product page, on every row; and
- the **order screen** (Products -> Captured Orders -> the order), on every
  line, whether it has arrived or not.

Either one opens a confirmation page that names the purchase -- vendor, order
date, quantity, price and order number -- so you can tell two near-identical
rows apart before committing. It also tells you two things the row itself does
not show:

**Attached files go with it.** Anything attached to that *purchase*, such as a
saved listing or a receipt, is deleted too, and the page says how many. Files
attached to the *product*, such as a datasheet, are untouched.

**The counted quantity does not change.** Deleting a purchase you had marked
received does not put the count back down, and it does not clear a Low flag you
set by hand or change the date the product was last counted. This is deliberate:
receiving history and what is in the drawer are two separate claims, and nothing
records whether a given receipt ever moved a count in the first place. If the
count does need correcting, use the **+** and **-** controls on the product page
-- that way the "counted" date reflects a real look in the drawer.

Deleting is permanent. There is no undo and no trash to recover from, which is
why there is a confirmation.

Two more things worth knowing:

- **The product survives.** Deleting every purchase of a product leaves the
  product, its identifiers, specifications, photos and datasheets exactly as
  they were. To remove the product as well, see
  [Deleting a Product](#deleting-a-product).
- **The order survives too, or stops existing.** An order is only ever worked
  out from the purchases carrying its number, so a deleted line simply leaves
  it. Delete every line and that order number reads "nothing captured under this
  order" again -- and if you capture it afresh, the deleted line is offered
  again, because there is no record of your having refused it.

### Correcting a Purchase or an Order

If a purchase was recorded with something wrong -- the quantity, the price, the
pack, a date, the order number -- correct it in place rather than deleting it.
The **pencil button** beside the trash button opens its edit screen, from the
product page's **Purchase History** or from any line on the order screen. Every
field is filled in with what is stored; change what is wrong and **Save
Changes**. Opened from the order screen, it brings you back to the order.

![Editing a purchase](images/screenshots/user-manual/purchase_edit.png)

- **Units in the Pack** and **Paid for the Pack** are what the vendor charged.
  Fill in both, or leave both blank. They are not used to work out Quantity and
  Unit Price here -- set those yourself.
- **Received Date** is only offered once a purchase has been received; until
  then the screen links to **Receive** instead, because receiving is what adds
  to the counted quantity. You can change the date, or clear it to put the
  purchase back on order.
- **The counted quantity does not change**, whatever you edit -- for the same
  reason given above for deleting. Use the **+** and **-** controls on the
  product page if the count needs correcting.
- **Supplier Order Number** decides which order a purchase is a line of. To put
  a purchase you recorded by hand onto its order, enter that order's number (the
  vendor must match) and, if you know it, the **Order Line**. Two purchases on
  one order cannot share a line number.

To correct something about the whole order, use **Edit Order** at the top of the
order screen. It changes the **order number**, **order date** and **order
reference** on every line at once and takes you to the order at its new number.
A number another order from the same vendor already uses is refused -- orders are
never merged -- and an order date later than a line's received date is refused
too.

![Editing an order](images/screenshots/user-manual/order_edit.png)

## Which Vendors Are Supported

Three vendors have capture written for them -- Amazon, DigiKey and McMaster-Carr
-- and anything else can still be cataloged from its address. The four things
below are genuinely different capabilities, and which ones you get depends on
where you are buying from:

| | **Amazon** | **DigiKey** | **McMaster-Carr** | **Anywhere else** |
|---|---|---|---|---|
| **A whole order at once** | Browser extension, on the order's own page in *Your Orders* | *Products → Capture a DigiKey Order* — pick from your recent orders, or type a sales order number | Browser extension, on the order page | — |
| **One item, page read** | Yes — price, brand, description, *About this item*, every *Product information* row, every image the page names, and the manuals and guides it links as PDFs | No reader of its own; use the part lookup below, which brings back more | Yes — title, price, pack size, specifications, images, the 2-D PDF drawing | No reader of its own; the general reader runs and usually finds little |
| **One item, from the address** | Yes; the item id comes out of the `/dp/` path | Yes | Yes; the part number comes out of the path | Yes — the address and a vendor name; you fill in the rest |
| **Catalog detail filled in for you** | — | Yes — manufacturer, category, datasheet, photograph, parametric specifications | — | — |
| **Needs configuring first** | No | Yes — see below | No | No |

**A whole order at once** records every line of one order as an outstanding
purchase, in one action. See [Amazon Orders](#amazon-orders),
[DigiKey Orders](#digikey-orders) and
[McMaster-Carr Orders](#mcmaster-carr-orders). For orders you placed *before*
you had this catalog, see [Backfilling Past Orders](#backfilling-past-orders) --
the same capture, plus a way to find the orders and a way to say they have
already arrived.

**One item with the page read** is the [browser extension](capture-extension.md)
on a listing: it reads what the page states, so you get price and specifications
rather than just a title.

**One item from the address** is the paste-a-URL form below, and it works for
anything at all. Nothing on the page is read on this path — only the address —
and the vendor name is worked out from the site: Amazon, DigiKey, Mouser, eBay,
McMaster-Carr and AliExpress are spelled properly, and every other site becomes
its own hostname.

**A proper name is all being on that list buys you.** Mouser, eBay and AliExpress
have no reader written for their pages, so they get exactly what an unlisted site
gets, and they are not supported vendors in the sense the other three are.

What runs on their pages, and on any page nobody wrote a reader for, is the
general reader — the one written against Amazon's markup. It tries the same
generic places for a title, a price and images, and on an unfamiliar site it
usually comes back with the title and address and little else. That is not a
failure; it is the honest result, and the confirmation page tells you what it
found before anything is recorded.

**Catalog detail filled in for you** is DigiKey's alone, and it happens in two
places: [cataloging a single part](#cataloging-a-single-part), where a part
number gets you a filled-in product; and on an order line that matched a product
you already hold, where the same detail fills that product's blanks. It only ever
fills blanks — anything you have set yourself is left as you set it.

**DigiKey is the only vendor that needs configuring.** Without credentials, its
two screens still open and say they are not configured, and nothing else changes:
Amazon and McMaster-Carr capture need nothing but the
[browser extension](capture-extension.md), because your own browser does the
reading. See
[DigiKey order capture and part lookup](deployment-guide.md#digikey-order-capture-and-part-lookup-optional)
in the deployment guide.

## Capturing an Order When You Place It

**Products → Capture an Order.** The point is to catch vendor, item id, title and
price while the listing is still on screen, so that nothing has to be
reconstructed at unboxing.

![Capture an Order](images/screenshots/user-manual/order_capture.png)
*Capturing an order: paste the listing URL, or use the browser extension*

Two ways in:

1. **Paste the URL** into the form. The vendor comes from the address, and for
   Amazon the item id comes out of the `/dp/` path. Fill in anything the URL did
   not yield. This path cannot break when a vendor changes their site.
2. **The browser extension.** Install it once and point it at this
   application's address — see
   [The Browser Capture Extension](capture-extension.md). On a listing, click
   its toolbar button (or right-click the page and choose *Capture to
   Workshop*): a new tab opens on this application's confirmation page, already
   filled in, and the vendor's tab stays where it was. It reads the listing
   itself, not just the address -- for an Amazon page that means the price, the
   brand, the description, the *About this item* bullets, every *Product
   information* row, and every image the page's own data names, which is usually
   more than the thumbnail strip shows. Any manual, user guide or warranty the
   listing links as a PDF comes too, and is attached beside the images.

   **The *About this item* bullets arrive as one specification row** of that
   name, one bullet to a line. Read them: on some listings that section is the
   only place the dimensions appear at all, and before this the capture skipped
   it entirely. The row is yours like any other -- edit it, delete it -- and
   capturing the same listing again neither adds a second copy nor writes over
   what you changed.

   **Manufacturer Part Number is filled from those rows too.** A row named
   *Manufacturer Part Number*, *Mfr Part Number*, *Part Number*, *Model Number*
   or *Item model number* fills the field, in that order of preference — the more
   specific name wins when a listing publishes several. It is a suggestion, not a
   finding: the last two are often a marketing model rather than an orderable
   part, so read it before you press Capture. Type over it or empty it and your
   version is what gets recorded, including if the capture comes back asking you
   a question first. The row itself stays in the specification list either way.

   What it reads is a page's markup, and a vendor's markup is not a contract. So
   the confirmation page tells you **what it found before anything is written** --
   a count of files (images, and any PDFs), a count of information rows, and
   whether it found a description. A capture that comes back thinner than the listing looks is the
   signal that the vendor has changed something. The capture still works; it just
   brings less. Nothing is ever refused for this.

   The image count can also be a **guess**. When an Amazon listing's own gallery
   data cannot be read, the images are found by searching the page for picture
   addresses instead, and the count is marked *"the listing's own gallery data
   could not be read, so this count is a guess"* — on the order review, as *"a
   guess"* beside that line's picture count. Compare it with the listing before
   you press **Capture** if the number matters to you. The same images are
   captured either way.

   Whatever it read is written when you press **Capture**, and not before. A full
   gallery takes eight to fifteen seconds to fetch at that point, which is
   expected -- the page is downloading a dozen full-resolution images. The message
   afterwards says how many landed, and names PDFs separately -- *Stored 6 images
   and 1 PDF* -- so you can tell a manual or drawing arrived.

> **The extension requires this application to be served over HTTPS.** An
> extension page is a secure context, and a browser may refuse to submit from one
> to a plain-`http://` address. The extension's own options screen warns you when
> the address you entered is not secure — which is where the mistake is made, and
> so where it is said. It saves the address anyway; it is your installation.
>
> The paste box on the capture page works either way.
>
> **Keep the extension's version and this application's in step.** The reader
> lives inside the extension now, so upgrading the application does not upgrade
> the reader — you install the matching extension by hand. The extension's
> options screen shows its version; this application's footer shows its own.
> They should read the same.

### When it is sold as a pack

A listing that sells a 3-pack quotes one price, and that price is what the *pack*
cost. A purchase records what *one* costs, and how many *items* you now own. So
the form asks for three things: **Packs Bought**, **Paid for the Pack** — already
filled in with the listing's price — and **Units in the Pack**. Fill those in and
both **Quantity** and **Unit Price** work themselves out.

They stay ordinary fields. Type over either if the listing was wrong, or if what
turned up in the box was; what is in the field when you press **Capture** is what
gets recorded, whoever arrived at it.

**Units in the Pack is not Quantity.** It is how many came in one pack; Quantity
is how many items the order brings in. Buy two packs of a hundred and Quantity
reads 200, because two hundred screws is what you will count on the shelf and
what a low-stock threshold has to mean.

Both pack fields **are** kept, on the purchase, as what the vendor charged — a
pack of 100 at $13.23, beside the 100 items at $0.13 the catalog records. The two
sit together on the order's page so you can check a line against a card statement
months later. They are a record of the invoice and nothing else: if 90 of that
pack of 100 turn up, you change the quantity on the receive screen and the pack
stays saying what was charged.

A pack price rarely divides evenly. $17.99 across three is $5.996666…, and a price
is recorded to the cent, so the unit price is rounded — $6.00 here. Three of those
do not add back up to the $17.99 you paid, and the page says so beneath the field
rather than letting you discover it during a reconciliation months later. That
rounding is also why the pack price is kept rather than worked out backwards
later: $6.00 times three is $18.00, not the $17.99 you were charged.

### Filing it while you are there

The confirmation page also asks for **Category**, **Storage Location** and
**Sub-Location** -- the same three fields the product form has, offering the same
suggestions from everything already recorded, metal stock included. Nothing on a
vendor's page can say what kind of thing this is to *you*, or where it goes in
*your* shop, so these three are what a capture can never bring you; typing them
here is what saves opening the product afterwards to file it.

All three are optional and independent, and leaving them blank is an ordinary
outcome rather than an omission to come back to. The category suggestions are the
[taxonomy](category-taxonomy.md)'s branches, and a category you type does not
have to be among them -- or to exist first. Typing it is how it is created.

**On a capture that attaches to a product you already own**, a value you type
here *replaces* the one the product had: you are holding the thing and saying
where it goes now, which is better information than an older order's. Leaving a
field blank changes nothing -- blank means "I am not saying", never "erase it",
so there is no way to unfile a product from this page.

Capturing the same listing twice **asks** rather than guessing: it tells you a
purchase for this listing is already recorded today, and lets you say whether
this is a second order or a double-click. Nothing is written until you answer,
and answering costs nothing -- everything the listing yielded is still attached to
the form. A repeat capture adds no second copy of an image and does not overwrite
a specification you have edited by hand; it only adds what the product does not
already have.

**It also asks when the purchase came from an order you have already captured.**
Here the dates will usually disagree, and that is the point: you type the date
you remember, and the vendor's order page states its own. So a listing capture is
also checked against the purchases already recorded as lines of an order --
within about three months either side, whatever the two dates say -- and the
warning names the order it belongs to. If it is that same purchase there is
nothing to record; open it and close the tab. If it genuinely is a second one,
tick the box and it is recorded alongside.


**A captured barcode makes the product scannable.** When the listing publishes
one -- a `UPC`, `EAN`, `GTIN`, `ISBN`, `GTIN-13` or `UPC-A` row in its product
information -- the capture records it as the product's barcode as well as
keeping it in the specification list, so the code printed on the box finds the
product without anyone typing it in. The confirmation page says what became of
it, because three things can stop it:

- **The value is not a valid barcode.** A vendor's product table is typed by a
  person and read by a selector, and either can be wrong. A value that fails its
  check digit is kept as a specification and is never recorded as a barcode.
  There is no "store it anyway" here, deliberately -- you are not watching this
  happen, so nothing should record a barcode you have not seen.
- **Another product already has it.** Then nothing moves and nothing is
  duplicated; the page tells you which product holds it, and you decide.
- **The product already lists a row of that name.** Your row wins, as it does
  for every other specification -- so the captured one is not examined, and the
  page says so. This is the case to know about for products captured before this
  existed: re-capturing them does not add the barcode. Add it by hand from the
  product's **Identifiers** card, or delete the old row and capture again.

**An abandoned capture leaves nothing.** Close the confirmation tab without
pressing Capture and there is no product, no purchase, no specification and no
stored image -- there was never a record, only a page.

When the parcel arrives, open the purchase and **Mark Received**. The captured
details are already there; amend the quantity or the price if what turned up
differed from what you ordered, which it sometimes does.

If the product has a **tracked count**, the receipt screen also offers a tick box
reading *I counted what is on the shelf*. It starts off, every time, and it is the
only thing on that screen that moves the *counted* date. Leave it alone and the
count still goes up by what arrived, but the date beside it keeps saying when you
last counted — adding a packing slip's number to a stored number is arithmetic,
not a look in the drawer. Tick it when you did open the drawer while unpacking
— often the shelf is right there — and the date says *counted just now*, because
it was.

It records no number of its own. What it asserts is that the total the receipt
arrives at is what is on the shelf. If you counted and got something else, that is
a correction, and it belongs in the count on the product page.

## When a Line Was Already Captured From Its Listing Page

The two ways of capturing meet here. If you captured a product from its own
listing page while deciding to buy it, and then later captured the order it
arrived on, the catalog used to record **two** purchases for one physical
purchase -- doubling what you had spent and what you had on order, with nothing
on screen saying so.

Now the review says so. A line whose item already has a purchase recorded against
it, under no order number and within about three months of this order, is shown
with what that purchase records -- its date, its quantity, its price and the
product it belongs to -- beside what the order says, and asks one question:

- **Same purchase — add it to this order.** Nothing new is written. The purchase
  you already had gains this order's number, its line number and its date, so it
  appears on the order screen with the rest of the lines and stops looking like a
  loose purchase. Its quantity and price are left as they are unless you tick
  *update it*, and if you had already marked it received it stays received --
  nothing about your receipt is undone, and a counted quantity does not move.
- **A separate purchase — record another.** You genuinely bought the thing twice.
  A second purchase is recorded and the first is left exactly as it was.

**An unanswered line refuses the whole order**, the same way an unanswered
"this part number already names something else" does. Nothing at all is written
until you answer, including the order's other lines. That is deliberate: half an
order is worse than none.

The question is only asked about purchases carrying **no** order number. A
purchase that already belongs to another order is a line of that one, and is
never offered. If you adopt the wrong one, remove it with
*[Removing a Purchase Recorded in Error](#removing-a-purchase-recorded-in-error)*
and capture again.

## Amazon Orders

You usually order more than one thing at a time, and capturing an eleven-item
order one listing at a time means eleven trips back to pages you have already
left. **Open the order and capture it once instead.**

### Capturing an order

Open the order in *Your Orders* so its own address is showing — the one ending
`/your-orders/order-details?orderID=...` — and click *Capture to Workshop*. A new
tab opens listing every item Amazon shows on that order: its title, how many were
ordered, what each cost, and whether this catalog already holds it.

**Nothing has been recorded at that point.** Write your own label description for
the items that are new, untick anything you do not want cataloged — a gift, a
consumable, a digital item — and confirm. One outstanding purchase is recorded
per line you kept, filed under the order number.

Capturing the *orders list* rather than one order does not work, and says so:
there is no single order on that page.

**Catching up on orders you placed before you had this catalog** is the same
capture with one extra step — picking the workshop orders out of a household's
Amazon history. See [Backfilling Past Orders](#backfilling-past-orders).

**The extension reads each item's own listing too.** An order page states only
a title, a quantity and a price; the pictures, the specifications, the *About
this item* bullets and the barcodes live on each item's listing page. So after
reading the order, the extension reads each listing in the background — a
small box on the Amazon page counts through them, *reading listing 3 of 5…* —
and the review shows, under each item, what its listing gave: the brand, how
many specification rows, how many pictures, and whether a barcode was found.
Confirming gives each new product all of that, exactly as capturing its listing
on its own would. A product already in the catalog only gains what it lacks;
nothing it already holds is overwritten.

**A listing that could not be read is marked *details not read*,** with the
reason — most often Amazon asking you to sign in or to prove you are not a robot
after several pages in a row. That item still captures with what the order page
stated, and the rest of the order is unaffected.

#### When a line is a multi-item pack

An Amazon order page counts *listings*, not items. Order one bag of a hundred
screws and it says "1" at the price of the bag — but a hundred screws is what
goes on the shelf, what you consume, and what a low-stock threshold has to mean.

So every line has an **In a pack** box. Say how many items came in one, and that
line's Units and Unit price convert: one bag of a hundred at $13.23 becomes 100
at $0.13. A line that is not a pack is left at 1 and records exactly what Amazon
stated. Converted lines are marked as such, with the arithmetic beside them, so
a pack line you have not got to yet cannot be mistaken for one that needed
nothing.

**Where the title names a count, the box arrives already filled in** — *Pack of
100*, *560 Pieces*, *5-Pack* and the like — and marked *read from the title —
check it*. That is a guess made from a sentence a marketing department wrote, so
it is yours to check against the box in your hands. Type over it and the mark
goes away. Titles that merely contain numbers — *6 Inch*, *12V*, *1/4-20* — are
never read as pack counts.

Both numbers stay editable whatever the pack says. And, as on the single-listing
page, what the pack was is kept beside what the catalog recorded, so the order
reconciles against a card statement later.

If Amazon changes their markup and a field stops reading, that field goes blank
and everything else still captures. The review marks what came back thin, and so
does the message after you confirm, so you know which records to look over.

### Filling in each product's details

After you confirm, you land on the order's page, and it doubles as a checklist.
Each line says whether its product's details are *captured* or *missing*, and the
top of the page says how many products still need them. A missing one has an
**Open listing** link. Follow it, click *Capture to Workshop* on the listing, and
the confirmation page opens with one message: *This is the item from order …*,
with **Add the listing's details to it — don't record a purchase** already
selected. Confirm, and you are back on the order's page with that line reading
*captured*. When every line does, the page says so.

A few things worth knowing:

- **No second purchase is recorded.** The order already recorded this purchase;
  filling in the product changes only the product. If you really did buy it
  again, choose *I bought it again — record a separate purchase*, and the page
  says plainly that it will count twice.
- **Nothing the product already holds is replaced unless you tick it.** Where the
  product has a manufacturer, a part number, a description or a specification row
  that differs from the listing, the confirmation page shows the current value
  beside the listing's with a *Replace* tick, unticked. What the product lacks is
  simply filled in.
- **This works for any product, not only ones an order made.** Capture a listing
  whose item number is already in the catalog and the page asks whether to
  record a purchase or *update its details only*. It defaults to recording a
  purchase, because that is usually why you are on a listing.
- **The product's own page says so too.** A product with no details from its
  listing shows a notice with the same *Open listing* link.
- **Capturing the order again fills in what an earlier capture
  left thin.** Lines already captured are not captured again, but the listings
  it reads still fill in their products, and the message says how many gained
  details. This is the quickest way to fix an order captured before listings were
  read.

### Seeing an order, and receiving the boxes

Open **Products → Captured Orders** and click through, or go straight to the
order. You get every line, its product, what you paid, whether it has arrived,
and a count of how many are still outstanding.

**Amazon receiving is done from that screen, not by scanning.** A DigiKey bag
names its order and its part, and a McMaster bag names its part — an Amazon box
names neither, and an item captured from an order page has no barcode recorded
for it either. So as each box arrives, open the order and receive the lines that
were in it. Amend the quantity if what turned up is short; confirming marks the
line received, raises the counted quantity and clears any low-stock flag, exactly
as receiving does anywhere else.

Where an item *does* carry a barcode this catalog knows — because you captured
its listing page at some point — scanning that barcode works too, and behaves the
way McMaster's does: one outstanding line goes straight to its receipt, several
ask you which.

## DigiKey Orders

A DigiKey order is not the shape the Amazon capture was built for. It is thirty
lines placed in one checkout, and it arrives weeks later as thirty anonymous bags
in one box. So DigiKey has its own path, and the unit of capture is the **order**
rather than the listing.

It reads your orders straight from DigiKey rather than off a web page, so nothing
here breaks when they redesign their site. Setting that up is a one-time job; see
**Setting up the DigiKey connection** at the end of this section.

### Capturing an order

**Products → Capture a DigiKey Order.** Your recent orders are listed on that
screen, so usually you can just press **Look Up** on the one you want. Otherwise
type the sales order number from your order confirmation — or read it off the
`1K` field of a bag label — and press **Look Up Order**.

That listing is what makes catching up on years of past orders a matter of
working down a list; see [Backfilling Past Orders](#backfilling-past-orders).

You get every line of the order: the DigiKey part number, the manufacturer and
part number, the description, the quantity and what each cost. Alongside each
line, whether the catalog already holds it.

![Reviewing a DigiKey order](images/screenshots/user-manual/digikey_order_review.png)
*Reviewing a DigiKey order before anything is written. Each line shows what the
order said and what DigiKey's part data added.*

**Nothing is recorded until you press Capture.** Close the tab and there is no
product and no purchase — there was never a record, only a page.

For each line you can:

- **Write the description.** For a line that will create a new product, this is
  what goes on the label and what you will search for. DigiKey's own words are
  the default; type over them.
- **Leave it out.** Untick a line and it produces nothing — a tool, a consumable,
  something you do not want cataloged.
- **Answer a question.** If a DigiKey part number already names a product whose
  manufacturer part number contradicts this line, you are asked whether it is the
  same thing. Nothing is written until you say. This is the rarest case and the
  most damaging one to get wrong, because nothing looks wrong afterwards — a
  product's price history quietly becomes the history of two different things.

Capturing records **one outstanding purchase per line**, so the reorder list stops
suggesting things that are already on the way.

**Each line is filled in from DigiKey's own part data** — the manufacturer and
the full parametric detail as specification rows. **Not the category**: DigiKey's
catalog is not your shelves, and because the category tree is built from the
values your products carry, storing theirs once puts a vendor-shaped branch in
it for good. Captured products arrive uncategorized, and you file them.

A DigiKey order line carries the manufacturer's part *number* but not their
*name*, so that is looked up separately for every line. A 24-line order therefore
takes ten or fifteen seconds to read, which is expected. If DigiKey will not answer for one
part, that line still captures with everything the order gave and the page says
which lines came back thin.

**Capturing the same order twice records nothing new.** A sales order number is
exact, so there is no guessing involved — unlike the Amazon capture, which has to
work out whether two clicks on the same day were one order or two.

**Re-capture an order that changed.** DigiKey splits a backorder or adjusts a
quantity; look the order up again and any new line is offered, a changed quantity
or price is shown against what you have with the option to apply it, and a line
the order no longer contains is reported rather than deleted.

### Receiving the box

The bags each carry a 2D label. Scan one in the header scan box and you land
**directly on the receipt for that line of that order** — the right product, the
right purchase, and the quantity the label says is in the bag rather than the
quantity that was ordered. Confirm, and it is received: the count goes up and any
manual low flag clears, exactly as receiving has always worked.

The label carries the sales order number and the DigiKey part number, which
together name exactly one line. Nothing has to be searched for.

- Scanning a bag whose line you have **already received** says so and receives
  nothing twice.
- Where the same part was ordered **twice on one order**, you are shown both and
  choose. The catalog does not pick one for you.
- A bag from an order you **never captured** behaves exactly as it did before:
  the product opens if you hold it, and a filled-in draft is offered if you do
  not.
- A label that **will not read** is no problem — open the order and receive that
  line by hand.

**Products → Capture a DigiKey Order** and then the order number, or any link
from a captured purchase, opens the order screen: every line, its state, and how
many are still outstanding. When the box is empty, what is still outstanding is
what DigiKey did not ship.

![A captured DigiKey order](images/screenshots/user-manual/digikey_order.png)
*A captured order part-way through unpacking: one line received, one still
outstanding.*

That screen is worked out from the purchases each time you open it. Nothing about
the order is stored separately, so it cannot fall out of step with them.

### Cataloging a single part

**Products → Capture a DigiKey Part.** Give it a DigiKey part number, a
manufacturer part number, or the address of a DigiKey product page, and you get a
filled-in product: manufacturer, both part numbers, the description, the
datasheet, the photograph and the part's full parametric detail as specification
rows. DigiKey's own category is shown alongside, for information — the Category
box on the form is yours, and starts empty. Fill it in if you know where the
part goes; leaving it blank is perfectly ordinary.

Useful for cataloging something already on the shelf, and for anything you want
in the catalog before you order it. Write your own description over DigiKey's —
theirs is a default, not a decision, and it is kept in the specification rows
either way.

If you already hold the part, the page says which product it is rather than
inviting a second one. If DigiKey does not recognize the part number, it says so
plainly and offers the ordinary product form carrying what you typed.

**This also makes a scanned bag much richer.** A label for a part you do not hold,
from an order you did not capture, used to produce a draft carrying only the four
or five values printed on the label. It now brings DigiKey's description,
manufacturer, category and specifications too.

### Setting up the DigiKey connection

One-time, and done outside the application:

1. Sign in at `developer.digikey.com` and create a **Production App**.
2. Subscribe it to **Product Information** and **Order Status**. Do *not*
   subscribe to **Ordering** — this application never places orders, and that is
   the product that requires a DigiKey Credit account.
3. The portal asks for an OAuth callback URL. Use `https://localhost`. It must be
   `https://`, and it is never actually used.
4. Put the client id and secret in `.env`, along with your DigiKey **account
   number** — the one printed on any order confirmation or invoice:

   ```
   DIGIKEY_CLIENT_ID=...
   DIGIKEY_CLIENT_SECRET=...
   DIGIKEY_ACCOUNT_ID=...
   ```

   The account number is not a secret, but it is required. DigiKey's credentials
   identify the *application* rather than you, so the account has to be named
   separately — without it every order lookup fails.

5. Restart.

**Leaving it unset is fine.** The DigiKey screens say the connection is not set
up and point at this; everything else in the catalog works exactly as it does
now.

When something goes wrong, the page tells you which of five things it is —
not set up, credentials refused, no such order on this account, DigiKey
throttling requests, or DigiKey unreachable. They are worth distinguishing
because what you do about each is completely different. Nothing is ever
half-recorded: a capture that fails leaves the catalog exactly as it was, and you
can simply try again once the cause is fixed.

## McMaster-Carr Orders

A McMaster order has the same shape problem a DigiKey one does — a dozen or two
lines placed in one checkout, arriving as a box of anonymous bags — but the
opposite premise. **There is no API to read it from.** McMaster's requires an
application review a one-person workshop will not pass, so the order is read off
the page you are looking at, by the same
[browser extension](capture-extension.md) you use on Amazon.

**Nothing needs setting up.** Unlike DigiKey, there is no account to register, no
key to paste and no connection to configure. The extension reads the page in
your own signed-in session, which is why it can see an order page at all.

### Capturing an order

Open one order from **Order History** on McMaster's site, so that order's own
address is showing, and capture it from the extension. A tab opens here with
every line of the order in it.

The same walk down that Order History page is how you catch up on orders placed
before you had this catalog; see
[Backfilling Past Orders](#backfilling-past-orders).

Each line shows what McMaster said — the part number, their description, how many
packs, what a pack holds and what a pack cost — and, next to it, what this
catalog will actually record: **units and a unit price**. Both of those are
editable. Individual screws are what you consume and what a low-stock flag has to
mean, so a line reading "2 packs of 100 at $6.00" is recorded as 200 at $0.03.

The pack itself is kept too, on the purchase, as what McMaster charged. The
order's page shows both — *2 packs of 100 at $6.00* beside *200 at $0.03* — so a
line still reconciles against a card statement after the division has rounded it.

Alongside each line, whether the catalog already holds it:

- **Nothing matches.** Write the label description you want — what goes on the
  label and what you will search for. McMaster's words are the default.
- **Already in the catalog.** The purchase attaches to the product you already
  have.
- **Already captured.** This line was recorded by an earlier capture of the same
  order. Nothing is written again. If the quantity or price has changed since,
  you are shown both and asked whether to update it.

Untick any line you do not want. An excluded line becomes nothing at all — no
product, no purchase, and no record that you skipped it.

**Nothing is written until you press Capture These Lines.** Close the tab and
there is no trace, because there was never a record — only a page.

### What you get

One outstanding purchase per line you took, each carrying the McMaster part
number, the order, which line of it, the quantity in units, the unit price and
the date. Each new product carries its McMaster part number as a distributor
identifier, so scanning or searching that number finds it.

**No manufacturer part number is invented.** McMaster sells to its own
specification and names no manufacturer on most of what they sell, so that field
is left empty rather than filled with a guess.

### Which order is which

**McMaster does not show an order number.** What identifies an order is the
**Purchase Order** name — the one you type at checkout, or the one they generate
from the date and your surname if you do not. That name is what this catalog
files the order under, and what you type to find it again.

That name is editable on McMaster's site. Renaming it there does not rename what
is already recorded here, so an order you captured will still be under its old
name. Captures are matched to each other by McMaster's own internal order id as
well, so re-capturing a renamed order still recognizes what it already has.

### Seeing an order, and receiving the box

Open **Products → McMaster-Carr Order** and type the Purchase Order name, or
follow the link after a capture. You get every line, its product, what you paid
and whether it has arrived, plus a count of how many are still outstanding.

It is also the checklist of which products still need their details, as an
Amazon order's page is: each line reads *captured* or *missing*, and a missing
one has an **Open listing** link to that part's page on mcmaster.com. Capture
it there (see [Capturing a single part](#capturing-a-single-part)) and you come
back to this page with the line reading *captured*. McMaster's pages cannot be
read in the background, so capturing the order does not fill these in for you
the way an Amazon order capture does — each one is a link you open.

When the box turns up, **scan the part number off a bag**. You land on that
line's receipt with the quantity already filled in — amend it if what arrived is
short — and confirming marks the line received, raises the counted quantity and
clears any low-stock flag.

Where the same part is outstanding on **two** orders, nothing about the bag says
which one it is, so you are asked to pick. The two can have been placed weeks
apart, so there is no single order screen that could show you both.

Scanning a part number with no outstanding line does what it has always done: it
opens the product. Nothing is ever received twice by scanning it twice.

### Capturing a single part

The same extension works on a McMaster **product** page. The confirmation form
arrives carrying the part number, McMaster's description, the price, what a pack
holds, the specification table, the product image and the part's **2-D PDF
drawing**, with nothing typed. Write your own label description over McMaster's —
theirs is kept alongside — and capture it.

The drawing is the 2-D PDF whichever format McMaster's CAD picker is showing: the
capture opens the picker for a moment to find it, and closes it again without
changing your choice. Parts McMaster publishes no CAD files for capture as before,
without one.

**Choose the variant first.** Some parts come in variants picked on the page —
with or without threadlocker, say — and until one is picked the page may show no
drawing to capture. Picking one moves the address to something like
`/3408A521-3408A523/`; capture that page, and the part number recorded is the one
the page shows.

**This is also how a part from a captured order gets its details.** An order
line gives its product little more than a description. Capture that part's
product page and the confirmation page says *This is the item from order …*,
with **Add the listing's details to it — don't record a purchase** already
selected — the same choice as for an Amazon order (see
[Filling in each product's details](#filling-in-each-products-details)). It
works in either order: a part captured from its page first is the product its
order line lands on later.

Pasting a McMaster product address into **Products → Capture** does the same
thing without the extension, reading the part number out of the address — the
first of the two, for a variant's address. Check it against the page.

### When the page does not give it up

McMaster's markup is not a contract, and this reads their markup. When they
change it, a capture loses fields rather than failing — and **it tells you which
ones**.

- A line whose price could not be read shows the price blank, editable, and
  marked as unread. The rest of the line still captures.
- If fewer lines could be read than were on the page, the review says so
  plainly: "Only 3 of the 14 line(s) on that page could be read." Those lines are
  not captured, and you are told to check the order and add anything missing.
- If no line could be read at all, you get a plain statement saying so rather
  than an empty review that would look like an order with no lines.

The flash after a capture repeats which lines came back thin, so the record of it
survives leaving the review page.

## Backfilling Past Orders

Everything in the three chapters above assumes you are capturing an order at the
moment you place it. Nobody starts there. You already own a workshop full of
things, most of it bought from these same three vendors, and none of it is in
the catalog — while the prices, the part numbers and the pack sizes are all
still sitting in the vendors' own order histories.

**Backfilling is walking that history and putting it through the capture you
already know.** There is no separate importer, no special mode, and nothing new
to learn about capturing. What is different is only how you find the orders, and
one extra thing you tell the review: *this one already arrived*.

Three practical points before you start.

**It is safe to stop and start again.** Capturing an order you have already
captured records nothing new — every vendor recognizes its own orders. So a
backfill can be done over a few evenings, interrupted by a re-login, or restarted
from the top when you lose your place. Meeting an order you have already done is
expected, not a fault.

**Say when it arrived, or the catalog will think it is still coming.** A capture
normally records outstanding purchases, because an order you just placed has not
turned up yet. That is wrong for an order from 2023 — and left alone, thirty
backfilled orders would leave several hundred lines claiming to be in transit on
the two screens that exist to tell you what is still coming. See
[Saying it already arrived](#saying-it-already-arrived) below. It is one tick box.

**Decide what you are cataloging before you start.** You will meet things you
have long since used up, given away or thrown out. Cataloging them anyway gives
you a real price history for something you may buy again, which is usually worth
it — the product costs you nothing to hold. Untick the ones that are genuinely
never coming back. There is no wrong answer, but picking one and sticking to it
is faster than deciding thirty times.

### DigiKey

**Products → Capture a DigiKey Order** lists your recent orders — the last five
years of them — above the sales-order-number box. Each row shows the sales order
number, when you placed it, your own reference if you gave one, and how many
lines it has. Press **Look Up** on one and you land on the review you already
know.

That listing comes from DigiKey itself, over the same connection the capture
uses, so there is nothing to set up beyond the connection you already needed and
nothing to copy by hand. If DigiKey will not answer, the page says so and the
box underneath still works.

Work up the list from the bottom. When you reach the top, you are done.

**How far back:** five years of listing. DigiKey's own order history goes back
further than that, and anything older can still be captured by typing its sales
order number into the box — it is on the order confirmation email.

**What you get:** everything, and this is the best of the three. A DigiKey line
carries the part numbers, the description, the quantity and the price, and each
one is then filled in from DigiKey's own part data — manufacturer, datasheet,
photograph and the full parametric specifications. A backfilled DigiKey product
is as complete as one captured the day you ordered it, and like that one it
arrives uncategorized: the category is the one thing a vendor cannot tell you.

### McMaster-Carr

There is no listing here, because there is no API to read one from — McMaster's
requires an application review a one-person workshop will not pass, which is why
their capture reads the page in your own browser.

So: open **Order History** on McMaster's site, and work down it. Open each order
so that its own address is showing, capture it from the extension, review, and
capture. Then go back and do the next one.

**How far back:** as far as McMaster's own order history goes, which for a
personal account is generally the whole life of the account.

**What you get:** everything the order page states — the part number, the
description, how many packs, what a pack holds and what it cost, converted to
units and a unit price, with the pack kept alongside. The same as capturing the
order the day you placed it, because it is the same page.

**Remember what identifies a McMaster order:** the Purchase Order name, not a
number. If you renamed one on McMaster's site since, it will be filed here under
the name it has now.

### Amazon

Amazon is the hard one, and not for a technical reason. Your Amazon account is
the household's. The thirty workshop orders are buried in several hundred
orders of groceries, books, presents and phone chargers, and opening every one
to find out which is which is not a procedure.

So the selection happens away from the browser, in a file.

**1. Ask Amazon for your order history.** Go to
[Request Your Data](https://www.amazon.com/hz/privacy-central/data-requests/preview.html),
choose **Your Orders**, and submit the request. **This is not immediate** —
Amazon typically takes a few hours, and can take a couple of days. They email you
a link when it is ready.

**2. Find the order history file in what they send.** It arrives as a zip. The
file you want is the retail order history — recent exports call it
`Retail.OrderHistory.1.csv`; older ones called it `Your Amazon
Orders/Order History.csv`. Amazon has renamed it before and may again; it is the
one with an `Order ID` column and one row per item.

**3. Delete the rows you do not want.** Open it in a spreadsheet and work down
the `Product Name` column, keeping only the workshop purchases. This is the whole
job, and it is judgement rather than a rule — you are the only one who knows that
a particular cable was for the lathe and not the television. Save it as CSV.

**Note that every order has several rows**, one per item. Keeping one row of an
order is enough; you do not have to find them all.

**4. Turn what is left into a list of orders to open.**

```bash
python manage.py orders amazon-urls edited.csv > to-capture.txt
```

That reads the file, works out which distinct orders your kept rows belong to,
and writes one address per line. It tells you what it did:

```text
Read 61 row(s); 24 distinct order(s).
2 row(s) carried an order id this could not use — digital orders and blank rows are expected here.
```

Read those numbers. A file you edited down to sixty rows that comes back with two
orders means the edit went wrong, and that is much easier to notice now than
after capturing two orders and believing you were finished.

It records nothing — it only reads your file. If it does not recognize the file
at all it says which column it could not find and stops, rather than handing you
a short list that looks like a complete one.

**5. Open each address and capture it.** Each one opens an Amazon order page;
capture it from the extension, review, and capture. Order pages of orders
long past open exactly like recent ones.

**How far back:** the export covers your whole account history.

**What you get:** the same as capturing the order the day you placed it. The
extension reads each line's own *listing* page as well as the order page, so a
backfilled product arrives with the pictures, the specifications, the *About this
item* bullets and the barcode, exactly as capturing that listing on its own
would. See [Amazon Orders](#amazon-orders) for what that looks like while it
runs.

**A backfill is where a listing is likeliest to be missing.** An item withdrawn
since, or one whose address now redirects to a replacement item, cannot be read;
and Amazon is readier to interrupt thirty order pages in a row with a sign-in or
a robot check than a single capture. Those lines are marked *details not read*
and capture with what the order page stated — a title, a quantity and a price.
For the handful where that detail actually matters, capture the listing page
afterwards the usual way: it attaches to the same product rather than making a
second one.

If a very old order will not read — Amazon changed the page, or it was a digital
item — the review says so plainly rather than showing you an empty order. Skip it
and move on.

### Doing the opening for you

Steps that say "open each of these thirty addresses and capture each one"
are exactly the kind of thing worth handing to something that drives a browser —
[Claude in Chrome](https://www.anthropic.com/claude-in-chrome) or any similar
tool. It works on your own signed-in session, which is the only reason the
McMaster and Amazon captures can see an order page at all.

**This application does not drive your browser and never will.** It has no
credentials for Amazon or McMaster and does not want any; what it has is a page
that accepts what the extension posts to it. Whatever opens the tabs is your
choice and runs on your machine.

Two things to expect if you automate it. Amazon notices thirty order pages
opening in a minute and may ask you to sign in again partway through — pick up
where you stopped, since re-capturing costs nothing. And review each capture
before confirming it: the point of the review is that you look at it, and a
backfill of thirty orders is thirty chances to catalog something you did not mean
to.

### Saying it already arrived

Everything you backfill has already turned up. Tell the review so.

On the review, above the lines, tick **This order has already arrived**. A date
box appears, and every line gets its own tick box beside its *Take* box.

- **Leave the date blank** and the order's own date is used. That is the best
  answer available, and it is never today's date — a delivery from 2023 recorded
  as arriving today would be wrong in exactly the way this exists to avoid.
- **Fill the date in** if you know roughly when the box actually turned up.
- **Untick a line** that never came — a back-ordered item, something refunded.
  That line stays outstanding and the rest are recorded as delivered.

Capture as normal. The order shows as complete on **Products → Captured Orders**,
and nothing from it is marked *on the way* on the reorder list.

**Two things this deliberately does not do**, and they are the difference between
this and receiving a box on the bench:

- **A counted quantity does not go up.** Something delivered eighteen months ago
  has already been used, and the number you last counted on the shelf is the true
  one. Receiving a real delivery does add to the count; backfilling does not.
- **A low flag you set by hand is not cleared.** You flagged it low last month
  because the drawer was empty. A delivery from 2023 is not evidence against
  that.

If you are capturing an order that genuinely just arrived, use this the same way
— and then adjust the count on the shelf with the **+** and **−** buttons, which
is what you would have done anyway.

**Do not tick it for an order that is still coming.** It is never ticked for you,
and an order marked delivered by mistake has to be sorted out on the product's
purchase record afterwards.

### If you forgot to say it

The tick above only applies while you are capturing. If you have already
captured a pile of old orders without it — or you started backfilling before the
tick existed — every one of those lines is sitting outstanding, and the reorder
list is telling you that a delivery from 2023 is on its way.

There is a command for that. It does the same thing afterwards:

```bash
python manage.py orders receive-outstanding --before 2026-01-01 --dry-run
```

It finds every outstanding purchase ordered **before** the date you give, lists
them, and — with `--dry-run` — stops there. Read the list. When it is right, run
it again without `--dry-run` and it shows you the same list and asks before
writing anything.

- **`--before` is required.** It is the whole safety rail: an order placed before
  it and still outstanding is almost certainly one that turned up and was never
  marked. Pick a date you are sure of.
- **`--vendor DigiKey` narrows it to one vendor.** Case does not matter. Leave it
  out and every vendor is included.
- **Each purchase is received on its own order date**, exactly as the tick does.
  Never today's.
- **A purchase with no order date is left alone** and the count of those is
  reported. There is no date to receive it at, and today's would be wrong.

It is the same kind of receipt as the tick, which means the same two things do
not happen: **a counted quantity does not go up**, and **a low flag you set by
hand is not cleared.**

**There is no un-receive.** If you sweep something that had not actually
arrived, the only way back is to delete that purchase from the product's
purchase record and capture it again. That is why the list is shown twice before
anything is written — use `--dry-run` first, and narrow the date if you see a
line that is genuinely still on order.

**For a mixed order** — most of it delivered years ago, one line still coming —
this command has no per-line control, on purpose. Narrow the date if that
separates them; otherwise leave that order out of the sweep and receive its
lines individually from the product pages.

## Printing Product Labels

These are the catalog's labels, carrying a product's internal code. For the
JA ID labels that go on inventory items, see [Label Printing](#label-printing).

**Print Label** on a product composes a label carrying four things:

- the description,
- the manufacturer and the manufacturer's part number, when the product has
  them,
- where it came from and what it cost, when there is a purchase to say so,
- the internal code, as a barcode **and** as readable text.

The manufacturer and part number are what you re-order the thing by, and what
identifies it once the bag is open and the box has been thrown away. They come
from the product itself rather than from a purchase, so a product you entered by
hand and have never bought still gets them on its label.

**The price is marked `ea`, because it is the price of one.** A bag of five
labelled `$6.50` is holding $32.50 of parts, and a label in a drawer is read
precisely because nobody wants to go and look the order up -- possibly years
later, by someone who never saw it. The three characters are there so the label
cannot be read as the value of what it is stuck to.

The middle two lines are dropped individually when there is nothing to say, and
a product with nothing to say at all gets a label with just a description and a
code, as before.

**A product whose quantity is tracked is marked `COUNTED`**, in white on a black
block at the right end of the label, with the count and the day it was last
counted (YYYY-MM-DD, left off if no count has been recorded) beneath it. These are
the figures at the time of printing, so reprint after a recount; the Flag stocks
have room only for the word, in a stripe at each end.

Both forms of the code are always present. Direct-thermal labels scuff on a
workshop shelf, and the readable code is what keeps a label with a damaged
barcode usable -- so it is never dropped to make room. On a narrow label the
description is shortened instead: the extra provenance line comes out of the
description's space, never out of the code's.

All six label stocks are available, the same set the inventory labels use. On the
1x2 stock the description will often be truncated; that is the trade-off, and it
is why you choose the stock at print time.

The code prints as an ordinary barcode rather than a square 2D symbol, and the
label carries no "if found, return to" line. Both were choices rather than
omissions: the goal is a code that can never be mistaken for a manufacturer's or
a distributor's, which either form of symbol meets, and a 2D symbol would only
have bought a smaller mark on the narrow stock where space is tight.

You can ask for up to 99 copies in one go, the same as the inventory labels --
useful when the same product is going into several bags. Leave it at 1 and
nothing changes.

Reprinting takes two clicks and no typing. The label is composed from the record
each time rather than stored, so a reprint after you have improved the
description shows the improved one.

Once the label has printed, the dialog shows the confirmation and closes itself
two seconds later. If printing fails, it stays open with the error.

### Printing Labels for Several Products at Once

You do not have to visit each product to label a box of parts you have just
unpacked. The products list works the same way the [Inventory
List](#from-inventory-list-bulk-printing) does:

1. Go to **Products** and filter or search until the list shows what you are
   holding
2. Tick the checkbox on each product you want a label for — or use the checkbox
   in the table header to take the whole list at once
3. **Print Labels**, at the top of the page, becomes available and shows how
   many products are selected
4. Choose a stock and how many labels you want **of each product**, then print

The selection only ever covers what the list is showing you. Narrow the filters
and the products that drop out of the list drop out of the selection with them,
so you cannot print a label for something you can no longer see.

The dialog names each product as its label goes to the printer, and tells you at
the end how many labels it produced. If one product fails — an unreachable
printer, a record deleted from another tab — the rest are still printed and the
one that failed is named. The count it reports is labels that actually came out,
so a product that failed contributes none of its copies to the total.

When every label has printed, the dialog closes itself two seconds after the
summary appears. If anything failed, it stays open so you can read which product
it was; close it with **Done**. The same applies to **Print Labels** on an
order's page and on Outstanding Products.

The labels themselves are exactly the ones you get from **Print Label** on a
single product, composed by the same code from the same record.

## Captured Orders

**Products → Captured Orders** answers the question the rest of this chapter
cannot: *what is still on its way, from anyone?*

Every order you have captured, from every vendor, most recent first — with its
date, how many lines it has and how many are still outstanding. An order with
nothing left outstanding is marked as complete, so a glance is enough to tell
what is still arriving from what has landed.

It is worked out from the purchases each time you open it: an order *is* the
purchases carrying its number, which is why the list cannot fall out of step with
them.

An order recorded through the [REST API](#orders-purchases-and-attachments) or
the MCP server can also carry order details (total, shipping, tax or duty, fees,
notes) and bundles. When it has them, the order page shows them above the lines,
and a Bundle column names each line's bundle.

![An order with order details and a bundle](images/screenshots/user-manual/order_details.png)

### Receiving several lines, and printing their labels

Every order page, from any vendor, has a checkbox on each line and one in the
header that ticks them all. Two buttons above the table act on the ticked lines:

- **Receive Selected** receives every ticked line that is still outstanding, with
  the quantity that was ordered, on the **Received date** beside it (blank means
  today). Each line is received exactly as its own Receive button would receive
  it with nothing changed: the counted quantity rises, the date of your last count
  stays put, and any low-stock flag clears. Lines already received are left alone,
  and the message says how many. If the date is refused for any line — it is
  before the order date, say — none of them is received. When something arrived
  short or different, use that line's own **Receive** button instead, where the
  quantity, price and description can be amended.
- **Print Labels** opens the same label dialog as the products list, for the
  ticked lines' products. A product on two lines is printed once.

### Outstanding Products

When boxes from several orders arrive on the same day, open **Products →
Outstanding Products** instead of each order in turn. It lists every purchase
that has not been received yet, from every vendor and every order, along with
purchases you recorded by hand with no order number.

![Outstanding Products](images/screenshots/user-manual/outstanding_products.png)
*Outstanding lines from three orders on one page, two of them ticked*

Lines from the same order are listed together, and the oldest order comes first,
since it is the one most likely to be in today's delivery. Purchases with no
order number come last. Each line links to its order's page.

**Receive Selected** and **Print Labels** work exactly as they do on an order
page, except that the ticked lines can come from any number of orders:

- Receiving uses the ordered quantity and the date you choose, and leaves the
  date of your last count alone.
- If the date is too early for any ticked line, none of them is received.
- A product ticked on two lines is printed once.

Received lines disappear from the list. If something arrived short or different
from the order, use that line's own **Receive** button, which opens the
single-receipt screen where quantity, price and description can be amended.

## Stock Levels and Reordering

Quantity is deliberately **three-state**, and the three are shown differently
everywhere:

![Reorder List](images/screenshots/user-manual/reorder_list.png)
*The reorder list: one row reached its threshold, one was flagged by hand three months ago, one has none on hand, and one is already on the way*

| State | Means | Shown as |
|---|---|---|
| Not tracked | You are not counting these | *Not tracked* |
| `0` | You are counting, and there are none | **None on hand** |
| A number | That many | the number |

New products are not tracked. Most things never need to be -- start counting only
the handful where running out costs you something.

Where a quantity is tracked, it is always shown with its age: *counted 8 months
ago*. A count nobody has revisited in eight months is not a fact about today, and
showing the age lets you decide how much to trust it. The age means **the last
time you counted** -- typing a number, pressing **+** or **−** at the shelf, or
ticking *I counted what is on the shelf* while receiving an order. Receiving on
its own adds to the count without touching the age, because a packing slip is not
you looking in the drawer. Every one of the three is you saying you looked;
nothing moves that date on your behalf.

A hand-set **Low** or **Out** flag is shown with its age the same way: *Flagged
low 3 months ago*, on the product page and on the reorder list. Pressing the same
flag again resets its age -- that is you saying you have just looked and it is
still low, which is the only way to renew the evidence on something you are not
counting.

Flags you set before this was added have no recorded date, and read *Flagged low
at an unknown time*. That is not an error: no date was kept at the time, and
inventing one from something else would be a guess dressed up as a fact. Press
the flag again to give it a real date.

**Products → Reorder List** gathers everything that needs buying:

- anything you flagged **Low** or **Out** by hand, and
- anything tracked that has reached its reorder threshold.

Items with an order already outstanding are marked **on the way**, worked out
from the orders themselves -- you never record that separately. Nothing on this
page is stored; it is all derived when you open it, so it cannot drift out of
step with your purchases.

Receiving an order clears both kinds of low: the count goes up, and a manual flag
is cleared for you -- along with the flag's age, so a flag you set later never
inherits an old date. What receiving deliberately leaves alone is the *count's*
age: the number accounts for the delivery, and the date beside it still tells you
when you last counted. What the delivery changed is on the purchase that changed
it.

The one exception is yours to make. Tick *I counted what is on the shelf* on the
receipt and the date moves too, because then somebody did look. It is off unless
you tick it, and it is never remembered from one receipt to the next.

All of these controls are buttons, not typing, so the whole flow works on a
handheld with no keyboard.

## Product Attachments

Products and purchases both take attachments -- images and PDFs, up to 20 MB.
The database server needs `max_allowed_packet` set to 64M for every file up to
20 MB to fit (see the deployment guide). With a smaller setting the limit can
be lower; a file that is too large is refused with a message stating the limit
in force.

A **datasheet or wiring diagram belongs to the product**. A **saved listing or
receipt belongs to the purchase** that captured it. Attach them where they
belong; PDFs get thumbnails like everywhere else in the application.

A product's attachments show as a **grid of thumbnails** -- a captured gallery is
a dozen images with derived filenames, and a list of those is not something
anyone can look through. Click one for the original. A product holds up to 100.

**Copy an image anywhere and paste it on a product page** to attach it, with no
file to save first. Pasting ordinary text does nothing and says nothing.

**Removing several at once.** Capture reads the page's markup, and markup
changes without warning, so a capture that brings in a dozen of the vendor's
*other* products is a normal outcome rather than a fault. Tick the ones you do
not want and press **Delete Selected** -- one confirmation, naming how many are
going, and they all go. **Select all** takes the whole grid, so clearing a
capture that got nothing right is three actions: select all, delete, confirm.

The trash button on a single thumbnail still removes just that one, and still
asks nothing first.

## Finding Products

**Products → All Products** searches descriptions, specifications, part numbers,
notes and every recorded identifier at once, including internal codes. Notes are
searched on the same terms as everything else, so a phrase you wrote in your own
words -- *left over from the lathe stand* -- finds the thing you wrote it about
without your having to remember which field you put it in.

![Product List](images/screenshots/user-manual/product_search.png)
*The product list, with the filter bar above it and all three quantity states visible at once*

**A product's code is also its address.** The code printed on a label works on
the end of the address bar: type `/products/WIT…` and you land on that product.
Handy when the label is in front of you and the scanner is not.

Filters, which combine:

- **Category** -- includes sub-categories. Filtering `electronics` finds
  `electronics/passives/resistors`, and does not find `electronics-surplus`.
- **Tag** -- ignores category entirely.
- **Stock** -- low, on order, tracked, not tracked, none on hand.
- **Missing** -- no category, no location, or either one. A sub-location without
  a location counts as no location.

**Products → Needs Action** opens the list with *Missing* set to *Category or
location*: everything still waiting to be categorized or put away. Fill the gaps in
with **Set Category** on the same list, the product's **Edit** page, or
[Move Products](#moving-products); a product leaves the list once it has both.
The list shows **Category**, **Location** and **Sub-location** in columns of their
own, so the blank cell on each row says which of the two it is still waiting for.

To browse the category and tag trees rather than search across them, see
[Categories and Tags](#categories-and-tags).

## Categories and Tags

**Products → Categories** browses the tree with a count against each. The rows
come from two places: the branches of the [category taxonomy](category-taxonomy.md),
and any category a product carries that the taxonomy does not name. The shipped
taxonomy is one workshop's and a deployment can replace it with its own -- see the
[deployment guide](deployment-guide.md#1-environment-variables) -- so the branches
you see may not be the ones documented there.

A branch showing a count of **0** holds nothing *directly*. It may still have
products further down: the count on each row is that row's own, so a parent
whose children hold everything reads 0 and is entirely normal.

A branch with nothing beneath it either carries no **Rename** button. There is no
row anywhere to rewrite, so such a branch exists only in the taxonomy record and
is renamed by editing `docs/category-taxonomy.md`. A parent with occupied
children keeps its button and renames like any other. A row marked *not in the record* is
one somebody typed on a product; it is perfectly legitimate, and the mark is
there so the divergence between the record and what your products actually carry
is visible rather than silent.

Categories the taxonomy does not name still work the old way: such a category
exists because something is in it, and moving the last product out removes it.

![Category Tree](images/screenshots/user-manual/category_tree.png)
*The category tree: branches on offer at a count of zero, and a typed category
marked "not in the record"*

### Setting a category on several products

**Set Category** sits next to **Print Labels** on three pages: **Products**, an
order's page, and **Outstanding Products**. Tick the rows, choose **Set
Category**, type the category and confirm. The field suggests the same
categories Edit Product does, and typing a new one creates it. On an order or
Outstanding Products, ticking a line selects its product, so two lines for the
same product change it once.

Every ticked product gets the category, and only the category changes. Afterwards
the page reloads with nothing ticked. A blank category is refused, because this
sets a category and does not clear one; clear a category from the product's Edit
page. If any ticked product no longer exists, nothing changes, and your ticks
stay so you can reload and try again.

**Products → Tags** is the same view for tags: every tag in use, with how many
products carry it. Unlike categories, a tag with nothing on it survives, and it
is shown here with a count of zero -- that is the debris the page exists to
reveal.

The tags page has a **Rename** button on every row. The categories page has one
on every row with products in it, for the reason above.

**Renaming a category carries everything beneath it.** Renaming `elctronics` to
`electronics` moves `elctronics/passives` and
`elctronics/passives/resistors` with it, along with every product in any of them
-- one action, not one edit per product. The boundary is the slash, so
`elctronics-surplus` is a *different* category and is left alone. The dialog
tells you how many products and how many categories will move before you commit.

Renaming is refused, with nothing changed, when:

| You try | What happens |
|---|---|
| Renaming onto a category that already exists | Refused, naming the collision. Renaming never merges two categories. |
| Renaming a category to somewhere inside itself (`power` → `power/supplies`) | Refused. |
| Changing only capitalization or spacing | Refused as a no-op -- those never distinguished two categories in the first place. |
| A name so long it would overflow a path beneath it | Refused. Nothing is silently truncated. |

A refusal is all-or-nothing: not one product moves.

**Renaming a tag onto a name already in use merges the two.** The dialog says so
before you commit. Afterwards one tag remains carrying both sets of products, and
a product that happened to carry both spellings carries the survivor exactly
once. Renaming onto an unused name is a plain rename. Tags are stored lowercase,
so renaming `Surplus` to `surplus` is a no-op and is refused as one.

Neither rename leaves a forwarding address. An old bookmark to a renamed category
or tag simply stops matching.

## Locations and Vendors: One Shared Vocabulary

Storage locations, sub-locations and vendors are suggested from everything
already recorded, on both halves of the application:

| Field | Drawn from |
|---|---|
| Storage Location | inventory items and products |
| Sub-Location | inventory items and products, scoped by the location you typed |
| Vendor | inventory items and purchases |

There is nothing to publish and nothing to keep in sync -- record `Drawer 3` on a
product and the Add Item form offers it immediately, and vice versa. A vendor
recorded only on a *deactivated* item is still offered; deactivating a piece of
stock does not retire the vendor's name. Two spellings differing only in case
count as one suggestion.

The suggestions are advisory. Every one of these fields is plain text, and typing
something that matches nothing saves exactly as typed.

Thread Size and Purchase Location are inventory-only fields and are unchanged --
nothing in the catalog records either.

## Using a Handheld Scanner

The handheld screens under `/h/` are built for an Android scanner such as the
Zebra TC52: a 360 px wide touch screen, a built-in scanner that types what it
reads, and an on-screen keyboard that would cover half the screen. They cover
the jobs done standing at a shelf -- looking something up, moving it, cutting
it, receiving it. Everything else opens the ordinary desktop page.

### Setting Up the Scanner

The scanner is set up in the **DataWedge** app on the device:

1. Open DataWedge and choose **Profile0 (default)**, or a profile bound to
   Chrome (`com.android.chrome`).
2. **Keystroke output → Basic data formatting → Send ENTER key**: turn it on.
   Without it a scan is typed but never submitted.
3. Under the barcode decoders, enable **Code 128** (the JA ID and `WIT…`
   labels), plus **DataMatrix** and **QR Code** for distributor and
   manufacturer 2D labels.
4. DigiKey 2D labels need no further setting. With the settings above, their
   field separators reach the page intact (see
   [Distributor Labels](#distributor-labels)).

Then in Chrome on the device:

1. Open `http://<host>:5000/h/`.
2. **Add to Home screen** from Chrome's menu, so the handheld landing page is
   one tap away.
3. Set the same address as Chrome's home page (**Settings → Homepage**), so the
   Home button in Chrome returns to it too.

### Scanning on the Handheld

Every handheld screen has a **Scan** box at the top that already has focus, so
scanning works without tapping anything first. It takes the same codes as the
desktop scan box (see [Scanning Products](#scanning-products)), and opens the
handheld screen for the result:

| What you scanned | What opens |
|---|---|
| An inventory JA ID | The handheld item screen |
| A product's `WIT…` code, or a barcode you have cataloged | The handheld product screen |
| A package with outstanding purchases | Handheld receiving: one line, a choice of lines, or the order |
| Anything else | The desktop page the desktop scan box would open |

The Scan box never raises the on-screen keyboard, even when tapped. To type a
code by hand, tap the **keyboard** button beside it, type, and press Enter;
after that the box goes back to scanning without the keyboard.

The **house** button in the top-left corner returns to the landing page from
any screen. Confirmations (deleting a photo or an attachment, for example)
appear as an in-page **Cancel**/**OK** box. The main action of each screen sits
in a bar fixed to the bottom, so it stays in view however long the page is.

### The Handheld Screens

**Landing page (`/h/`).** The Scan box and four buttons: **Move items**,
**Move products**, **Shorten** and **Orders**.

**Item.** The JA ID, material, type, shape, dimensions with the length in bold,
and location, followed by the item's photos. The bottom bar has **Label**
(the usual item label dialog), **Photos** (jumps to the photos, where **Upload Photos**
opens the camera or the file chooser), **Shorten** and **Move**, each opening
with this item already loaded. A JA ID that does not exist, or belongs to an
inactive item, says so and links to the desktop page.

**Product.** The description and location, then the same Stock card as the
desktop product page: quantity −/+ and set, counting on or off, and
Low/Out/clear. When the product has purchases still outstanding, an **On
order** card lists each order (tap it to open the order) and each outstanding
purchase with its own **Receive** button. Attachments follow, with **Select
all** and **Delete Selected**. The bottom bar has **Label**, **Attach**,
**Move** and, when something is on order, **Order** -- which opens the order,
or the On order card when there is more than one.

**Move (items or products).** The same sequence as the desktop pages (see
[Moving Items](#moving-items) and [Moving Products](#moving-products)): scan the
item or product, then the location, then optionally a sub-location, and finish
with the `>>DONE<<` barcode. The queue is shown as a list of cards. Opened from
an item or product screen, that item or product is already queued.

**Shorten.** Scan the JA ID; the item loads with its current length. Tap
**New length**, type the length that remains, tick the confirmation and tap
**Execute** in the bottom bar. This is the same operation as
[Shortening Items](#shortening-items), with the history kept. Scanning another
JA ID loads that item and clears the length and confirmation, so nothing typed
for one item is applied to the next.

**Receive.** Opened by scanning a package or tapping **Receive**. It shows the
product and how many were ordered, the **Quantity received** (filled in from
the label when the label carries one), and **I counted what is on the shelf**
for products whose quantity is tracked. Tap **Receive** in the bottom bar. A
purchase that has already been received says so and links to the product.

**Choose a line.** When a scan matches several outstanding lines, each is
listed with its order, line and date; tap the one the package came from. If
nothing is outstanding, the screen says so and links to the product or a
search.

**Orders.** Every captured order that still has outstanding lines, from every
vendor. Tap one to open it.

**Order.** The order's lines as cards. Tap outstanding lines to select them --
the line you scanned to get here is highlighted but not selected -- and tap
**Receive Selected**. Received lines show their date and cannot be selected.
Lines received here are dated today.

## Data Export

The system provides comprehensive data export functionality to backup your inventory data and materials taxonomy to Google Sheets or download as JSON data. This feature is essential for data backup, reporting, and integration with other systems.

### Export Types

#### 1. Inventory Export
Exports all inventory items with complete details including:
- Item identification (JA ID, type, shape, material)
- Physical dimensions (length, width, thickness, wall thickness, weight)
- Threading information (series, handedness, size, form)
- Location tracking (location, sub-location)
- Purchase details (date, price, vendor, part numbers)
- Status and history (active/inactive, dates, notes)

#### 2. Materials Taxonomy Export
Exports the hierarchical materials classification system:
- Material names and categories
- Hierarchy levels (1=Category, 2=Family, 3=Material)
- Parent-child relationships
- Example: Metal → Steel → 4140 Pre-Hard

#### 3. Combined Export
Exports both inventory and materials data in a single operation for complete backup.

### Export Destinations

#### JSON Format
- **Use Case**: API integration, data processing, development
- **Format**: Structured JSON with metadata, headers, and row data
- **Response**: Direct API response with immediate download
- **Benefits**: Machine-readable, preserves data types, includes export metadata

#### Google Sheets Upload
- **Use Case**: Backup, manual review, sharing with stakeholders
- **Format**: Direct upload to Google Sheets with proper formatting
- **Target Sheets**: `Metal_Export` (inventory), `Materials_Export` (materials)
- **Benefits**: Human-readable, accessible via web browser, collaborative editing

### Using the Web Interface

#### Admin Export Page
1. Navigate to `/admin/export` (admin access required)
2. Select export type: Inventory, Materials, or Combined
3. Choose destination: JSON Download or Google Sheets Upload
4. Configure options:
   - Include inactive items (inventory only)
   - Batch size for processing
   - Enable progress logging
5. Click "Export" to start the process
6. Monitor progress and download results

### API Access

#### Export to JSON
```bash
# Export inventory data only
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "inventory",
    "destination": "json",
    "options": {
      "include_inactive": true,
      "batch_size": 1000
    }
  }' | jq '.'

# Export materials taxonomy only
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "materials",
    "destination": "json",
    "options": {
      "materials_active_only": true,
      "batch_size": 1000
    }
  }' | jq '.'

# Export combined data
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "combined",
    "destination": "json",
    "options": {
      "include_inactive": false,
      "materials_active_only": true,
      "batch_size": 1000
    }
  }' | jq '.'
```

#### Export to Google Sheets
```bash
# Upload inventory data to Google Sheets
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "inventory",
    "destination": "sheets",
    "options": {
      "include_inactive": true,
      "batch_size": 1000,
      "enable_progress_logging": true
    }
  }' | jq '.'

# Upload materials taxonomy to Google Sheets
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "materials", 
    "destination": "sheets",
    "options": {
      "materials_active_only": true,
      "batch_size": 1000
    }
  }' | jq '.'

# Upload both datasets to Google Sheets
curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{
    "type": "combined",
    "destination": "sheets",
    "options": {
      "include_inactive": false,
      "materials_active_only": true,
      "batch_size": 1000,
      "enable_progress_logging": true
    }
  }' | jq '.'
```

#### Data Validation
```bash
# Validate export data before uploading
curl -X POST http://localhost:5000/api/admin/export/validate \
  -H "Content-Type: application/json" \
  -d '{
    "export_data": {
      "inventory": {
        "headers": ["Active", "JA ID", "Length", "..."],
        "rows": [["Yes", "JA000001", "5.5400", "..."]]
      },
      "materials": {
        "headers": ["Name", "Level", "Parent"],
        "rows": [["Steel", "2", "Metal"]]
      }
    }
  }' | jq '.'
```

### Export Options

#### Inventory Options
- **include_inactive**: Include inactive/historical items (default: true)
- **inventory_sort_order**: Sort order for results (default: "ja_id, active DESC, date_added")
- **batch_size**: Records per processing batch (default: 1000)

#### Materials Options  
- **materials_active_only**: Export only active materials (default: true)
- **materials_sort_order**: Sort order (default: "level, sort_order, name")
- **batch_size**: Records per processing batch (default: 1000)

#### General Options
- **enable_progress_logging**: Show detailed progress logs (default: true)
- **export_generated_by**: Attribution text for export metadata

### Response Format

#### Success Response (JSON)
```json
{
  "success": true,
  "export_data": {
    "type": "inventory",
    "headers": ["Active", "JA ID", "Length", "..."],
    "rows": [
      ["Yes", "JA000001", "5.5400", "..."],
      ["No", "JA000002", "3.2500", "..."]
    ],
    "metadata": {
      "export_type": "inventory",
      "timestamp": "2025-09-11T17:30:00.000Z",
      "records_exported": 476,
      "success": true,
      "errors": [],
      "warnings": []
    }
  },
  "export_type": "inventory",
  "timestamp": "2025-09-11T17:30:00.000Z"
}
```

#### Success Response (Google Sheets)
```json
{
  "success": true,
  "message": "Export to Google Sheets completed successfully",
  "export_type": "inventory",
  "upload_details": {
    "success": true,
    "rows_uploaded": 476,
    "sheets_updated": ["Metal_Export"],
    "upload_type": "inventory"
  }
}
```

#### Error Response
```json
{
  "success": false,
  "error": "Export operation failed: Invalid export type"
}
```

### Automated Backups

#### Scheduled Exports via Cron
```bash
# Daily backup at 2 AM - inventory and materials to Google Sheets
0 2 * * * curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{"type": "combined", "destination": "sheets", "options": {"include_inactive": true}}'

# Weekly backup to JSON files  
0 3 * * 0 curl -X POST http://localhost:5000/api/admin/export \
  -H "Content-Type: application/json" \
  -d '{"type": "combined", "destination": "json"}' \
  > "/backups/inventory_$(date +%Y%m%d).json"
```

### Best Practices

#### Performance
- Use appropriate batch sizes (1000 is optimal for most cases)
- Schedule large exports during low-usage periods
- Enable progress logging for monitoring long-running exports

#### Data Quality
- Validate exports regularly using the validation endpoint
- Compare record counts between source and destination
- Review export metadata for errors and warnings

#### Security
- Restrict admin export access to authorized users only
- Use HTTPS for all API communications
- Rotate Google Sheets credentials regularly
- Monitor export logs for unusual activity

#### Backup Strategy
- Regular automated backups to Google Sheets for accessibility
- Periodic JSON exports for long-term archival
- Test restore procedures using exported data
- Keep multiple backup versions for point-in-time recovery

### Troubleshooting Export Issues

#### Common Problems
- **"Google Sheets connection failed"**: Check credentials and sheet permissions
- **"Sheet not found"**: Ensure target sheets exist in the Google Sheets document
- **"Rate limit exceeded"**: Reduce batch size or add delays between operations
- **"Export timeout"**: Break large exports into smaller chunks or increase timeout

#### Performance Tuning
- Adjust batch_size based on dataset size and performance
- Use include_inactive=false for faster inventory exports
- Monitor system resources during large exports
- Consider off-peak hours for major backup operations

## REST API

The application exposes a small set of JSON endpoints intended for
programmatic clients (scripts, integrations, or the bundled Python
client described below). The endpoints are served from the same Flask
application as the web UI and share its database. They are exempt from
CSRF and have no built-in authentication; protect them at the network
layer if exposed beyond the local host.

### `POST /api/inventory/items`

Create one or more inventory items.

Request body: a JSON object. Unknown top-level keys are rejected with
a 400 so typos surface immediately. **The server allocates JA IDs
itself — do not send a `ja_id` field. Sending one is treated as an
unknown field and the request is rejected with 400.** The allocated
JA ID(s) come back in the response's `created_ja_ids` list.

The full set of accepted fields follows.

#### Required fields

| Field       | Type   | Description |
|-------------|--------|-------------|
| `item_type` | string | One of: `"Bar"`, `"Plate"`, `"Sheet"`, `"Tube"`, `"Threaded Rod"`, `"Angle"`, `"Channel"`. |
| `shape`     | string | One of: `"Rectangular"`, `"Round"`, `"Square"`, `"Hex"`. |
| `material`  | string | Material name. Validated against the materials taxonomy when one is configured; pass a name or alias from the taxonomy (e.g. `"Steel"`, `"4140"`, `"6061-T6"`, `"316"`). When the taxonomy is empty the field is accepted as-is. |
| `location`  | string | Physical location label (e.g. `"Shelf A"`). Free-form. |

#### Dimension fields (inches, except `weight` in pounds)

| Field            | Type             | Description |
|------------------|------------------|-------------|
| `length`         | string \| number | Length in inches. Strings may be decimal (`"12.5"`), simple fraction (`"3/4"`), or mixed number (`"1 1/2"`). Numbers are coerced to string before parsing. |
| `width`          | string \| number | Width in inches — **the diameter for any round item**. Same parsing rules as `length`. |
| `thickness`      | string \| number | Thickness in inches. Same parsing rules. |
| `wall_thickness` | string \| number | Wall thickness for tubular shapes, in inches. Same parsing rules. |
| `weight`         | string \| number | Weight in pounds. Always optional. |

Which of these are required depends on the item's type and shape — the
same rule the Add Item and Edit Item forms apply. A request missing one
returns 400 naming **every** dimension that is missing, so correcting one
omission does not reveal the next.

| Type           | Shape                         | Required |
|----------------|-------------------------------|----------|
| `Bar`          | `Rectangular`                 | `length`, `width`, `thickness` |
| `Bar`          | `Round`, `Square`, `Hex`      | `length`, `width` |
| `Plate`        | `Rectangular`, `Square`       | `length`, `width`, `thickness` |
| `Plate`        | `Round`                       | `width` (diameter), `thickness` — **no length** |
| `Sheet`        | `Rectangular`, `Square`       | `length`, `width`, `thickness` |
| `Sheet`        | `Round`                       | `width` (diameter), `thickness` — **no length** |
| `Tube`         | `Round`, `Square`, `Rectangular` | `length`, `width`, `wall_thickness` |
| `Threaded Rod` | `Round`                       | `length`, `thread_series`, `thread_size` |
| `Angle`        | `Rectangular`                 | `length`, `width`, `thickness` |
| `Channel`      | `Rectangular`, `Square`       | *(none)* |

A round plate or sheet is a disc, described by its diameter and its
thickness; a length is accepted and preserved if you send one, but is
never asked for.

```json
{
  "success": false,
  "error": "Missing required field(s) for Plate/Round: Diameter, Thickness"
}
```

An unparseable dimension (e.g. `"abc"`) returns 400 with the field
name in the error message.

#### Optional threading fields

| Field               | Type   | Description |
|---------------------|--------|-------------|
| `thread_series`     | string | One of: `"UNC"`, `"UNF"`, `"UNEF"`, `"UNS"`, `"Metric"`, `"BSW"`, `"BSF"`, `"NPT"`, `"Acme"`, `"Trapezoidal"`, `"Square"`, `"Buttress"`, `"Custom"`, `"Other"`. Case-insensitive (uppercased before storage). The literal string `"None"` is treated as not provided, matching the HTML form. |
| `thread_handedness` | string | `"RH"` (right-hand, the default if `thread_series` is set) or `"LH"` (left-hand). Case-insensitive. |
| `thread_size`       | string | Thread designation, e.g. `"1/4-20"`, `"M10x1.5"`, `"3/8-16"`. |

#### Optional location, purchase, and metadata fields

| Field                | Type             | Description |
|----------------------|------------------|-------------|
| `sub_location`       | string           | Sub-location within the primary location. |
| `purchase_date`      | string           | Date the item was purchased. Accepts ISO `YYYY-MM-DD`, US `MM/DD/YYYY`, or dotted `MM.DD.YYYY`. Unparseable values are silently stored as null (matching form behavior). |
| `purchase_price`     | string \| number | Purchase price. Stored as-supplied. |
| `purchase_location`  | string           | Where the item was purchased (vendor location, store name, etc.). |
| `vendor`             | string           | Vendor name. |
| `vendor_part_number` | string           | Vendor's part number. (This is the JSON field name; it is stored internally as `vendor_part`.) |
| `notes`              | string           | Free-form notes. |

#### Optional flags

| Field       | Type    | Description |
|-------------|---------|-------------|
| `active`    | boolean | Whether the item is active. **JSON booleans only** (`true` / `false`); string values like `"on"`, `"true"`, `"yes"` are rejected with a 400. Defaults to `false` when omitted, matching the HTML form's unchecked-checkbox semantics — pass `true` explicitly to create an active item. |
| `precision` | boolean | Whether the item carries precision dimensions. Same rules as `active`. Defaults to `false`. |

#### Bulk creation

| Field                | Type    | Description |
|----------------------|---------|-------------|
| `quantity_to_create` | integer | Number of items to create with sequential JA IDs (1-100). Defaults to 1. The server allocates the next free JA ID and assigns it to the first item, then increments for each subsequent item. The provided field values are applied to every created item. |

#### Response

Always JSON:

```json
{
  "success": true,
  "created_ja_ids": ["JA000123"],
  "errors": [],
  "message": "Item added successfully"
}
```

Each entry in `errors` has the shape
`{"index": <1-based attempt position>, "ja_id": <the JA ID that was attempted, may be null>, "message": "..."}`.
The `index` is 1-based — `index: 2` means "the second item the bulk
request tried to create." For single-item requests it is `0`.

#### Status codes

- `200 OK` — all requested items were created.
- `207 Multi-Status` — bulk request succeeded for some items but not
  all. `created_ja_ids` lists the ones that persisted; `errors` lists
  the failures.
- `400 Bad Request` — request-level validation problem: missing
  required field, unknown JSON key, malformed body, invalid enum
  value, unparseable dimension, invalid material, etc. Nothing was
  created. Also returned when every item in a bulk request failed
  for a parse-time validation reason.
- `500 Internal Server Error` — unexpected backend failure (e.g. DB
  unreachable). Nothing was created (or, in a bulk request, no items
  succeeded and at least one failure was a non-validation error).

#### Example: minimal single-item request

Request:

```json
{
  "item_type": "Bar",
  "shape": "Round",
  "material": "Steel",
  "location": "Shelf A",
  "active": true
}
```

Response (the JA ID was allocated by the server):

```json
{
  "success": true,
  "created_ja_ids": ["JA000123"],
  "errors": [],
  "message": "Item added successfully"
}
```

#### Example: fully-populated bulk request

```json
{
  "item_type": "Threaded Rod",
  "shape": "Round",
  "material": "316",
  "location": "Rack 3",
  "sub_location": "Bin 7",
  "length": "36",
  "width": "1/4",
  "thread_series": "UNC",
  "thread_handedness": "RH",
  "thread_size": "1/4-20",
  "purchase_date": "2024-09-15",
  "purchase_price": "8.95",
  "purchase_location": "McMaster-Carr",
  "vendor": "McMaster-Carr",
  "vendor_part_number": "98990A030",
  "notes": "Stocked for fixture builds.",
  "active": true,
  "precision": false,
  "quantity_to_create": 5
}
```

The five JA IDs the server allocates are returned in
`created_ja_ids` (e.g. `["JA000200", "JA000201", "JA000202",
"JA000203", "JA000204"]`).

### `POST /api/items/<ja_id>/photos`

Upload a photo for an existing item. Send a `multipart/form-data`
request with the file in either a `file` or `photo` field. Returns
`{success, photo, message}` on success; 400 on bad input; 500 on
storage failure. No CSRF token is needed:

```bash
curl -F "photo=@bar-end.jpg" http://localhost:5000/api/items/JA000123/photos
```

It also takes a JSON body of URLs and inline files, the same as
attachments (see [Attachments](#attachments) below), and answers
`{results, photos}`. Item photos are not checked for duplicates, so each
entry is stored or refused: 201 when anything was stored, 400 with
`results` when nothing was.

### `GET /api/inventory/field-suggestions/<field>`

Return distinct existing values currently recorded for a free-form
inventory field. Powers the database-backed autocomplete on the Add
and Edit Item forms; available for programmatic clients too.

Suggestions are pulled from **all rows** in `inventory_items`,
including inactive (history) rows, so deactivated items still seed
suggestions. Empty/whitespace values are excluded. Comparisons are
case-insensitive throughout.

#### Path parameter — `<field>`

Must be one of the following whitelisted field names. Any other value
returns 400.

| Field               | Description |
|---------------------|-------------|
| `thread_size`       | Thread designation (e.g. `1/4-20`, `M10x1.5`). |
| `purchase_location` | Where items were purchased (vendor location, store name). |
| `vendor`            | Vendor name. |
| `location`          | Physical location label. |
| `sub_location`      | Sub-location within a location. |

Material is intentionally excluded — it has its own taxonomy-backed
endpoint at `/api/materials/suggestions`.

#### Query parameters

| Parameter  | Type    | Description |
|------------|---------|-------------|
| `q`        | string  | Optional case-insensitive substring filter. When omitted, returns distinct values in alphabetical order up to `limit`. |
| `limit`    | integer | Maximum number of suggestions. Clamped to `[1, 50]`; defaults to 10. |
| `location` | string  | Only meaningful when `<field>` is `sub_location`. Restricts results to sub-locations recorded under the given location (case-insensitive). Ignored for other fields. |

#### Ordering

Returned in this priority order:

1. Exact case-insensitive match (at most one entry).
2. Starts-with matches, alphabetized.
3. Substring matches, alphabetized.

When `q` is omitted, results are alphabetized.

#### Response

```json
{
  "success": true,
  "field": "vendor",
  "suggestions": ["Grainger", "McMaster-Carr", "Online Metals"]
}
```

#### Status codes

- `200 OK` — suggestions returned (possibly empty list when nothing matches).
- `400 Bad Request` — `<field>` is not whitelisted.
- `500 Internal Server Error` — unexpected backend failure.

#### Example

```
GET /api/inventory/field-suggestions/sub_location?location=Shelf%20A&limit=5
```

Returns sub-locations currently recorded under Location "Shelf A":

```json
{
  "success": true,
  "field": "sub_location",
  "suggestions": ["Bottom Bin", "Top Bin"]
}
```

### `GET /api/taxonomy`

Return the full hierarchical materials taxonomy as a nested tree. This
is the general-purpose endpoint for programmatic clients that need the
materials taxonomy (the material names and aliases accepted by the
`material` field on `POST /api/inventory/items`).

The taxonomy has three levels: **Category** (level 1) → **Family**
(level 2) → **Material** (level 3). Each level's nodes are returned
under the `children` key of their parent.

#### Query parameters

| Parameter          | Type    | Description |
|--------------------|---------|-------------|
| `include_inactive` | boolean | When `true`, inactive taxonomy entries are included. Defaults to `false` (active entries only). |

#### Response

```json
{
  "success": true,
  "taxonomy": [
    {
      "id": 1,
      "name": "Steel",
      "level": 1,
      "active": true,
      "notes": "",
      "sort_order": 0,
      "children": [
        {
          "id": 5,
          "name": "Alloy Steel",
          "level": 2,
          "parent": "Steel",
          "active": true,
          "notes": "",
          "sort_order": 0,
          "children": [
            {
              "id": 9,
              "name": "4140",
              "level": 3,
              "parent": "Alloy Steel",
              "active": true,
              "aliases": ["41400"],
              "notes": "",
              "sort_order": 0
            }
          ]
        }
      ]
    }
  ]
}
```

Node fields:

| Field        | Levels        | Description |
|--------------|---------------|-------------|
| `id`         | all           | Database id of the taxonomy entry. |
| `name`       | all           | The taxonomy name (used as the parent reference of child nodes). |
| `level`      | all           | `1` = Category, `2` = Family, `3` = Material. |
| `active`     | all           | Whether the entry is active. |
| `notes`      | all           | Free-form notes (empty string if none). |
| `sort_order` | all           | Ordering hint within the parent. |
| `children`   | 1, 2          | List of child nodes (families under a category, materials under a family). |
| `parent`     | 2, 3          | `name` of the parent node. |
| `aliases`    | 3             | List of alias names for the material. |

#### Status codes

- `200 OK` — taxonomy returned (possibly an empty list when the
  taxonomy is unconfigured).
- `500 Internal Server Error` — unexpected backend failure.

### Orders, purchases and attachments

These routes do in JSON what the order, purchase and attachment pages do,
with the same validation. The [MCP Server](#mcp-server) tools call the same
code. Like the rest of the API they need no CSRF token.

Common rules:

- Bodies are JSON objects, sent with `Content-Type: application/json`; any
  other body, an empty one included, is refused with 400. An unknown key is
  refused with 400, naming it. The exceptions are attachment and item photo
  uploads, which also take a multipart body (see [Attachments](#attachments)).
- Whole numbers (quantities, counts, ids) must be JSON integers or their
  text: `2.5` and `false` are refused, not rounded.
- Money is a decimal string in answers (`"12.50"`). Requests take a string or
  a number.
- Dates are `YYYY-MM-DD` (ISO 8601 date and time is also accepted; one with an
  offset, such as `Z` or `+02:00`, is converted to local time).
- A refusal is 400 with `{success: false, message, details: {field}}`. A
  refused line names itself (`"Line 3: ..."`, field `lines[2].unit_price`).
  Writes are all or nothing: a refused request changes nothing.
- A missing order, product or purchase is 404.
- Successful answers carry `success: true`. Creates answer 201.

An order is addressed by its vendor and order number, as the order page is:
`/api/orders/<vendor>/<order_number>`. The vendor may contain `/`; an order
number may not, and one containing it is refused.

#### Order details and bundles

Beyond its lines, an order can carry **order details**: a `total`,
`shipping`, `tax` (tax or duty), `fees` and `notes`, all optional. A
**bundle** is several lines bought for one price, such as a kit. The bundle
and its price are listed in the order's details (`bundles: [{label, price}]`,
labels unique within the order), and each line in it names the bundle in its
`bundle_label`. A line in a bundle may leave `unit_price` blank. Every bundle
must be named by at least one line, a line can only name a bundle of its own
order, and a bundle that lines still name cannot be removed. The order page
shows the details and bundles when an order has them.

#### Shapes

- **Line** (in a request): exactly one of `product` (internal code string, or
  product ID number) or `new_product` (the fields `add_product` takes, to
  create the product with the order); then `quantity`, `unit_price`, or the
  pack fields `packs`, `pack_size`, `pack_price` (`packs` above one, or a
  `pack_price`, needs a `pack_size` of 2 or more); `line_number` (omitted
  continues after the order's highest), `bundle_label`, `vendor_item_id`,
  `listing_title`, `listing_url`, `notes`. All but the product are optional.
- **details**: `{total, shipping, tax, fees, notes, bundles: [{label, price}]}`,
  every key optional.
- **ReceiveLine**: `{purchase_id, quantity, count, location, sub_location,
  notes}`; only `purchase_id` is required. `quantity` is what arrived when it
  differs from the order. `count` is the shelf count after the receipt: it sets
  the product's count, dated now. `location` and `sub_location` move the
  product. Two counts for one product are refused. Receiving a line clears its
  product's low or out flag. A line already received is not received again,
  and a `quantity` or `notes` given for it is refused (edit the purchase
  instead), but a `count` or move given for it still applies.
- **OrderLine** (in an answer): `{purchase_id, line_number, product: {product_id,
  code, description}, quantity, unit_price, pack_size, pack_price,
  bundle_label, vendor, order_number, order_reference, vendor_item_id,
  listing_title, listing_url, notes, order_date, received_date,
  attachment_count}`.
- **Order** (in an answer): `{vendor, order_number, order_date,
  order_reference, line_count, outstanding_count, status, details, lines:
  [OrderLine]}`. `status` is `open` or `complete`; `details` is null when the
  order has none.
- **ReceiveResult**: `{received, skipped, lines: [{purchase_id, received,
  count_set, moved_to}], products}`. `skipped` counts lines that were already
  received; they are not counted twice. `products` are the products touched.

#### Orders

| Method | Path | Body or query | Answer |
|---|---|---|---|
| GET | `/api/orders` | `?status=open\|complete&vendor=` (vendor ignores case) | `{orders: [{vendor, order_number, order_date, line_count, outstanding_count, status}]}`, most recent first; 400 for another status |
| POST | `/api/orders` | `{vendor, order_number, order_date?, order_reference?, details?, lines}` | 201 `{order}`; 400 when the vendor already has that order number |
| GET | `/api/orders/<vendor>/<order_number>` | | `{order}`; 404 when it has no lines |
| PATCH | `/api/orders/<vendor>/<order_number>` | `{order_number?, order_date?, order_reference?, details?}` | `{order}` at its new number |
| POST | `/api/orders/<vendor>/<order_number>/lines` | `{lines, details?}` | 201 `{order}`; 404 for an unknown order |
| POST | `/api/orders/<vendor>/<order_number>/receive` | `{received_date?, lines?}` | ReceiveResult |

- **PATCH** corrects every line at once, as **Edit Order** does. A field left
  out stays as it is; `null` clears the date or reference. A new order number
  another order from that vendor already uses is refused. In `details`, each
  key given is written, and `bundles`, when given, replaces the whole set.
- **Adding lines**: the new lines take the order's date and reference.
  `details` merges: fields given are written, and each bundle given is added,
  or updates the price of the bundle with that label.
- **Receive**: without `lines`, every line is received as ordered. With
  `lines`, every purchase must be on that order. A blank `received_date` means
  now.

#### Purchases and receiving

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/products/<id>/purchases` | | `{purchases: [OrderLine]}`, oldest first |
| POST | `/api/products/<id>/purchases` | the **Record a Purchase** fields (below) | 201 `{purchase}` |
| GET | `/api/purchases/<id>` | | `{purchase}` |
| PATCH | `/api/purchases/<id>` | fields to change (below) | `{purchase}` |
| DELETE | `/api/purchases/<id>` | | `{success, attachments_deleted, product_id}` |
| GET | `/api/purchases/outstanding` | | `{purchases: [OrderLine]}`, in the Outstanding Products order |
| POST | `/api/purchases/receive` | `{received_date?, lines}` | ReceiveResult |

- **Recording** takes `vendor`, `vendor_item_id`, `listing_title`,
  `listing_url`, `order_date`, `received_date`, `quantity`, `unit_price`, `packs`,
  `pack_size`, `pack_price`, `order_reference`, `supplier_order_reference`
  (the vendor's order number), `order_line_number` and `notes`. Give
  `quantity` and `unit_price`, or the pack fields and they are worked out;
  `packs` above one, or a `pack_price`, needs a `pack_size` of 2 or more.
- **Editing** takes the same fields except `packs`, plus `bundle_label`. A
  field left out stays as it is; `null` or `""` clears it.
  Two purchases on one order cannot share a line number.
- **Deleting** removes the purchase and its attachments. The product's count
  is left alone.
- **Receiving** takes purchases from any number of orders, with the
  ReceiveLine options above.

#### Attachments

Attachments belong to a product or a purchase. Item photos (see
`POST /api/items/<ja_id>/photos` above) take the same JSON body.

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/products/<id>/attachments` | | `{attachments}` in display order |
| GET | `/api/purchases/<id>/attachments` | | the same, for a purchase |
| POST | `/api/products/<id>/attachments` | multipart, one or more `file` parts; or JSON `{urls?, files?}` | `{results, attachments}` (status below) |
| POST | `/api/purchases/<id>/attachments` | the same | the same |
| PUT | `/api/products/<id>/attachments/order` | `{attachment_ids}` | `{attachments}` |
| PUT | `/api/purchases/<id>/attachments/order` | the same | the same |
| DELETE | `/api/attachments/<attachment_id>` | | 204 |

- **JSON uploads**: `urls` is a list of addresses the server fetches; `files`
  is a list of `{filename, content_base64, content_type?}`. At least one entry
  is required. Images (JPEG, PNG, WebP) and PDFs are accepted, up to 20 MB
  each. A database server with `max_allowed_packet` below 64M may take less;
  a refused file's `reason` states the limit in force.
- **Multipart uploads**: send one or more `file` parts. This is the way to
  upload a local file from a script, with no base64 step and no CSRF token:

  ```bash
  curl -F "file=@datasheet.pdf" http://localhost:5000/api/products/42/attachments
  ```

  Repeat `-F "file=@..."` to send several files, and use
  `/api/purchases/<id>/attachments` for a purchase. The same types and size
  limit apply as for JSON uploads. When exactly one file is sent and stored,
  the answer also carries it as `attachment`.
- **Each entry is reported** in `results` as `{index, source, outcome,
  reason?, attachment?}` (`photo?` for item photos), where `outcome` is
  `stored`, `duplicate` (the same bytes are already attached) or `refused` with
  its `reason`. A stored entry carries what was stored. One refused entry does
  not stop the others.
- **Status**: 201 when anything was stored; 400 with `results` and `error`
  when nothing was stored and something was refused; 200 when every entry was
  a duplicate.
- **Attachment**: `{attachment_id, filename, content_type, size,
  display_order, photo_id, url, download_url}`. A new attachment goes last.
  The first is the primary one.
- **Reordering** must name every attachment of that product or purchase
  exactly once; the first becomes primary. The web UI has no control for
  this.

#### Other

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/tags/counts` | | `{tags: [{name, count}]}` |
| POST | `/api/tags/rename` | `{old_name, new_name}` | `{from, to, merged, products}`; when the new name exists the two tags are merged |
| POST | `/api/categories/rename` | `{old_path, new_path}` | `{from, to, products, categories}`; sub-categories move too |
| PATCH | `/api/inventory/<ja_id>/status` | `{active: true\|false}` | `{success, message, active}`; 404 for an unknown item |
| DELETE | `/api/products/<id>` | | `{product, attachments_deleted}`, where `product` is the product as it was, without its attachments, which are only counted; 400 while it has purchases |
| POST | `/api/products/<id>/identifiers` | `{id_type, value, vendor?, override?}` | 201 `{identifier}`; 409 with `owning_product_id` when another product has it |
| DELETE | `/api/products/<id>/identifiers/<identifier_id>` | | 204; 400 for the product's internal code, which cannot be removed |

The rename answers carry the report fields at the top level, beside
`success`. `products` counts the products changed and `categories` the
category paths rewritten.

### Python client

A standalone Python client lives at `app/api_client.py`. It depends
only on the `requests` library and exposes a `WorkshopInventoryClient`
class with `create_item(...)`, `upload_photo(...)`,
`get_field_suggestions(...)`, and `get_taxonomy(...)` methods. The client can be copied or
vendored into other projects without pulling in any of the
application's runtime dependencies.

```python
from app.api_client import WorkshopInventoryClient

client = WorkshopInventoryClient("http://localhost:5000")

result = client.create_item({
    "item_type": "Bar",
    "shape": "Round",
    "material": "Steel",
    "location": "Shelf A",
    "length": 12.5,
    "active": True,
})
# The server allocates JA IDs; read them back from the result.
print(result.created_ja_ids, result.errors)

ja_id = result.created_ja_ids[0]
photo = client.upload_photo(ja_id, file_path="part.jpg")

# Field-suggestion autocomplete:
vendors = client.get_field_suggestions("vendor", query="mc")
print(vendors.suggestions)  # e.g. ["McMaster-Carr"]

# Sub-location scoped to a Location:
subs = client.get_field_suggestions(
    "sub_location", location="Shelf A", limit=20
)
print(subs.suggestions)

# Full materials taxonomy tree:
taxonomy = client.get_taxonomy()
for category in taxonomy.taxonomy:
    print(category["name"], "->", [f["name"] for f in category["children"]])
```

`create_item`, `upload_photo`, `get_field_suggestions`, and
`get_taxonomy` return frozen dataclasses (`CreateItemResult`,
`UploadPhotoResult`, `FieldSuggestionsResult`, `TaxonomyResult`)
carrying the parsed response. Network errors raise
`requests.RequestException`; HTTP errors (4xx/5xx) populate the
result's `errors` list and set `success=False` rather than raising.

The constant `SUGGESTABLE_FIELDS` (a tuple of the five whitelisted
field names) is exported alongside the client for callers who want to
validate field names before issuing a request.

## MCP Server

The application serves a [Model Context Protocol](https://modelcontextprotocol.io/)
(MCP) endpoint, so an AI assistant such as Claude can look up and change inventory
items, products, orders and attachments for you: "what 1/2" aluminum plate do I
have?", "move JA000123 and JA000124 to Rack B", "mark the M3 screws low", "record
this order and attach the datasheets", "the Mouser box came, there are 25 of each".
It is served by the same
application as the web UI, at `http://<host>:<port>/mcp`, and works on the same
database.

Every tool that changes data runs the same validation and the same code as the web
page or API that does the same thing. A refused change writes nothing, and the
assistant is told why in the words the web page would use.

### Connecting Claude Code

```bash
claude mcp add --transport http workshop-inventory http://<host>:<port>/mcp
```

Then run `/mcp` in Claude Code to check that `workshop-inventory` is connected and
lists its tools.

### Connecting Claude Desktop

Claude Desktop cannot reach a LAN-only address directly, so it connects through the
`mcp-remote` bridge, which needs Node.js installed. Add this to
`claude_desktop_config.json` (Settings → Developer → Edit Config) and restart
Claude Desktop:

```json
{
  "mcpServers": {
    "workshop-inventory": {
      "command": "npx",
      "args": ["mcp-remote", "http://<host>:<port>/mcp", "--allow-http"]
    }
  }
}
```

`--allow-http` is required because the endpoint is plain HTTP on a host other than
localhost.

The endpoint takes only `Content-Type: application/json` requests, and refuses one
whose `Origin` header names another site (403), so a web page cannot call the tools.
MCP clients such as these send JSON and no `Origin`.

### Tools

**Inventory items**

| Tool | What it does |
|---|---|
| `search_items` | Search by material (including every material beneath it), type, shape, dimension ranges, thread, location or notes text. Active items only unless `include_inactive` is true. |
| `get_item` | One item by JA ID, with its full history (rows retired by shortening included). |
| `find_stock` | The stock a described part could be cut from, as on the Find Stock page. |
| `add_items` | Add one or more identical items; the server allocates and returns the JA IDs. |
| `edit_item` | Change only the fields given; `null` clears an optional field. |
| `shorten_item` | Record a cut to a shorter length; the JA ID stays, the previous row goes to history. |
| `move_items` | Move items to a location and optional sub-location; reports each item that failed. |
| `print_item_labels` | Print labels for one or more JA IDs. |
| `set_item_active` | Mark an item active or inactive, as the item page's status toggle does. |

**Products**

| Tool | What it does |
|---|---|
| `search_products` | Search by text and identifiers (including internal codes), category, tag, stock state, specification or missing information. |
| `get_product` | One product by internal code or product ID, with identifiers (each with its `identifier_id`), quantity and its count age, flag and its age, and latest purchase. |
| `get_reorder_list` | Products below their reorder threshold or flagged low/out, and whether each is on order. |
| `add_product` | Add a product; only the description is required. Returns its internal code. |
| `edit_product` | Change only the fields given. |
| `set_product_category` | Give several products one category, all or nothing. |
| `set_product_count` | Record a count, or `null` to stop tracking. |
| `adjust_product_count` | Add to or take from a tracked count, as the **+**/**−** buttons do. |
| `set_product_stock_flag` | Flag low or out, or clear the flag. |
| `move_products` | Move products by internal code to a location and optional sub-location. |
| `print_product_labels` | Print product labels. |
| `delete_product` | Permanently delete a product, with everything recorded on it. Needs both `product_id` and `code`, which must name the same product. Refused while it has purchases. |
| `add_product_identifier` | Attach an identifier (part number, UPC, vendor item ID...). Refused when another product has it, naming that product. |
| `remove_product_identifier` | Detach one identifier, by the `identifier_id` from `get_product`. The internal code cannot be removed. |
| `capture_listing` | Record an order for a vendor listing URL as an outstanding purchase, on the product its item ID names or a new one. When the purchase looks already recorded, or the item ID names a product without corroboration, it is refused with `details.assessment`; call again with the same arguments plus `acknowledged_duplicate_of` for the first and `attach_to` for the second, or both when both are reported. Acknowledging does not choose the product: without `attach_to`, a listing whose item ID names no product gets a new one. Attaching does not add the item ID to the product; `add_product_identifier` does. A `description` replaces that of the product it is attached to. Refused when `attach_to` names a product that does not exist, or a different product from the one the item ID already names. |
| `resolve_scan` | What a scanned or typed code is: a product, a captured order line to receive, an item, or unknown. |
| `list_tags` | Every tag with how many products carry it. |
| `rename_tag` | Rename a tag on every product; merges into the new name when it exists. |
| `rename_category` | Rename a category path with its sub-categories, all or nothing. |

**Orders and purchases**

| Tool | What it does |
|---|---|
| `record_order` | Record a whole order in one step: its lines (existing products by code or ID, or new products created with it) and optional order details and bundles. All or nothing. Refused when the vendor already has that order number. |
| `add_order_lines` | Add lines to an order already recorded. `details` merges: fields given are written, and each bundle given is added or updates the price of the bundle with that label. |
| `list_orders` | Orders, most recent first, with line and outstanding counts; `status` `open` or `complete`, `vendor` ignoring case. |
| `get_order` | One order with its details and every line. |
| `edit_order` | Correct an order's number (`new_order_number`), date or reference on every line, or its details. `null` clears the date or reference; `bundles`, when given, replaces the whole set. |
| `receive_order` | Receive an order, or chosen lines of it. Each line can set the shelf count and move the product. Without `lines`, every line is received as ordered. Lines already received are skipped. |
| `receive_purchases` | Receive purchases from any number of orders at once, with the same per-line options. |
| `list_outstanding_purchases` | Purchases not yet received, lines of one order together, oldest order first. |
| `list_purchases` | Every purchase of one product, oldest first. |
| `record_purchase` | Record one purchase of a product, as **Record a Purchase** does. `order_number` and `line_number` place it on an order. |
| `edit_purchase` | Correct one purchase. Only the fields given change; `""` or `null` clears one. Takes `order_number`, `line_number` and `bundle_label`. Clearing `received_date` does not take the quantity back off the count, so receiving the purchase again counts it twice. |
| `delete_purchase` | Remove a purchase recorded in error, with its attachments. The product's count is left alone. |

**Attachments and photos**

| Tool | What it does |
|---|---|
| `add_attachments` | Attach files to a product (`code` or `product_id`) or a purchase (`purchase_id`), from `urls` the server fetches and/or `files` sent as base64. Each entry is reported stored, duplicate or refused with its reason. |
| `list_attachments` | A product's or purchase's attachments in display order; the first is primary. |
| `delete_attachment` | Remove one attachment by `attachment_id`. |
| `reorder_attachments` | Set the display order; `attachment_ids` must name every attachment once, and the first becomes primary. |
| `add_item_photos` | Add photos (or PDFs) to an item by JA ID, from URLs or base64 files. |
| `list_item_photos` | An item's photos in display order, each with its `item_photo_id`. |
| `delete_item_photo` | Remove one photo from an item, by `item_photo_id`. |
| `copy_item_photos` | Copy every photo of one item to other JA IDs; reports each target. |

`add_attachments` and `add_item_photos` fail as a whole only when nothing was stored
and something was refused; the per-entry `results` are then in the error's details.

**Reference lookups**

`list_label_types`, `list_materials`, `list_item_types_and_shapes` (with the
dimensions each type and shape requires), `list_locations` (or the sub-locations
used within one location) and `list_product_categories`.

### Conventions

- Items are addressed by JA ID (`JA` and six digits, any case); products by internal
  code (the `WIT…` code on the label) or numeric product ID.
- Measurements are inches (weight in pounds). Tools accept `"1/2"`, `"1 1/4"`,
  `"0.375"` or a number, and return exact decimal strings.
- Money is returned as a decimal string (`"12.50"`) and accepted as a string or a
  number. Dates are `YYYY-MM-DD`.
- Orders are addressed by `vendor` and `order_number`; purchases (order lines) by
  `purchase_id`. Line, details and receive-line arguments are those of the
  [REST API](#orders-purchases-and-attachments).
- Search and list tools return 50 results by default (`limit` up to 200, `offset`
  for the next page) and say whether more remain.

### Example: an order from start to finish

"I ordered three new resistor kits and more M3 screws from Mouser, order
12345678. Here are the datasheets. The box came; there are 25 screws on the shelf
now, and the kits go in Drawer 4." Claude would:

1. `search_products` for the screws, to find the product that already exists.
2. `record_order` with vendor `Mouser`, order number `12345678`, the total and
   shipping in `details`, one line naming the screws by `product`, and three lines
   with `new_product` for the kits. The three new products are created with the
   order.
3. `add_attachments` for each kit's product, with the datasheet URLs.
4. `receive_order` with a line per `purchase_id` from step 2: `count: 25` on the
   screws, and `location: "Drawer 4"` on the kits.

`get_order` then shows the order complete, and `get_product` shows the screws
counted today.

### Not offered

These stay in the web UI:

- Capturing a DigiKey order by sales order number, and the review steps of
  McMaster-Carr and Amazon order capture.
- Deleting items.
- Exports.
- Materials administration.
- The handheld screens.

Reordering attachments works the other way round: it is available through the API
and MCP only, with no control in the web UI.

### Security

Like the rest of the application, the endpoint has no login: anyone who can reach
the application on the network can use it. Keep it on the LAN.

## Help and Utilities

### Quick Search
- `/` - Focus search field from anywhere in the application
- Use this to quickly jump to the search input without clicking

### Built-in Help
- `F1` or `Shift+/` - Show available help and shortcuts
- Hover over field labels for tooltips and guidance
- Check validation messages for field-specific help

### Barcode Scanner Support
- Most input fields support barcode scanning
- Ensure your scanner is configured as a "keyboard wedge"
- Test scanner functionality in any text editor first

### Context-Sensitive Features
- Form fields provide real-time validation feedback
- Auto-complete suggestions appear as you type
- Error messages guide you to correct formatting

## Tips and Best Practices

### ID Management
- Use consistent ID format (e.g., JA + 5 digits)
- Sequential numbering helps tracking
- Consider material codes in IDs

### Measurements
- Always use same units (inches recommended)
- Fractions preferred for common sizes
- Document measurement method in notes

### Threading
- Use standard nomenclature
- Include thread form for specialty threads
- Note if threads are damaged or modified

### Location Tracking
- Establish consistent location naming
- Use sublocation for precise placement
- Update locations promptly after moves

### Data Quality
- Complete all applicable fields
- Use notes for special conditions
- Regular data cleanup maintains accuracy

### Performance
- Search filters improve response time
- Batch operations when possible
- Regular browser cache clearing if slow

## Troubleshooting

### Common Issues

#### "Cannot connect to Google Sheets"
- **Check**: Internet connection
- **Verify**: Google Sheets permissions
- **Solution**: Refresh page, check credentials

#### "Item not found"
- **Check**: JA ID spelling/format
- **Verify**: Item still active
- **Solution**: Use search to locate similar items

#### "Duplicate item ID"
- **Check**: Existing item with same ID
- **Solution**: Use different ID or update existing

#### "Form validation errors"
- **Check**: Required fields completed
- **Verify**: Correct data formats
- **Solution**: Follow field help text

#### "Barcode scanner not working"
- **Check**: Scanner configured as keyboard wedge
- **Test**: Scanner in text editor
- **Solution**: Reconfigure scanner settings

#### "Search returns too many results"
- **Solution**: Add more specific filters
- **Tip**: Use range filters for dimensions
- **Export**: Download results for offline review

#### "Performance is slow"
- **Clear**: Browser cache and cookies
- **Check**: Internet connection speed
- **Reduce**: Number of active browser tabs

### Getting Help

#### Built-in Help
- Press `F1` for help and available shortcuts
- Hover over field labels for tooltips
- Check validation messages for guidance

#### Data Issues
- Verify entries in Google Sheets directly
- Check for formatting consistency
- Contact administrator for access issues

#### Technical Problems
- Clear browser cache
- Try different browser
- Check browser JavaScript enabled
- Ensure pop-ups allowed for application domain

### Performance Optimization
- Use search filters to limit results
- Close unused browser tabs
- Regular browser maintenance
- Consider wired connection for barcode scanners

---

## Quick Reference Card

### Most Common Operations
1. **Add Item**: Navigate to "Add Item" → Fill required fields → Submit
2. **Find Item**: Navigate to "Search" → Enter search criteria → View results
3. **Move Items**: Navigate to "Move Items" → Scan item/location pairs → Submit
4. **List All**: Navigate to "Inventory List" → Use filters as needed

### Required Fields for New Items
- JA ID, Type, Shape, Material

### Measurement Format
- Inches preferred: "1 1/4" or "1.25"
- Consistency is key

### Thread Format Examples
- Inch: "1/4-20", "3/8-16 UNC"
- Metric: "M10x1.5", "M6x1.0"
- Special: "3/4-6 Acme", "1/2-14 NPT"

This user manual provides comprehensive guidance for using the Workshop Inventory Tracking system efficiently and effectively.