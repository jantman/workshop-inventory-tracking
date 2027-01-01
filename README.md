# Workshop Inventory Tracking

[![Tests](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/test.yml/badge.svg)](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/test.yml)
[![Security](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/security.yml/badge.svg)](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/security.yml)
[![Release](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/release.yml/badge.svg)](https://github.com/jantman/workshop-inventory-tracking/actions/workflows/release.yml)

A ⚠️☠️🚨 **vibe-coded**, authored by Claude, and minimally reviewed ⚠️☠️🚨 Flask web application for comprehensive workshop materials inventory management with dual storage backend support (Google Sheets/MariaDB), advanced search capabilities, and professional user experience features.

## Features

![Inventory List](docs/images/screenshots/readme/inventory_list.png)
*Main inventory list interface showing materials with search, filtering, and batch operations*

- **Complete Inventory Management**: Add, move, shorten, and track materials with parent-child relationships
- **Product Catalog**: Catalog what you buy -- what a part is, what it cost, and where it came from. Manufacturer part numbers, retail barcodes and vendor item ids on every product, with a generated internal code that makes it scannable before any label is printed; scan a code to open the product, or to start a filled-in create form for a retail barcode or distributor's 2D label that matches no product; purchase and order tracking, including a derived reorder list that marks what is already on the way; and categories and tags that are created by using them, with renames that carry every product beneath them
- **Vendor Capture**: Three vendors have capture written for them -- Amazon, DigiKey and McMaster-Carr -- and anything else can still be cataloged from its address. **Whole orders** from Amazon and McMaster-Carr (one click of the [browser capture extension](docs/capture-extension.md) on the order page) and from DigiKey (one sales order number) -- every line becomes an outstanding purchase, with one screen listing what is still on its way from anyone. **Single listings** read off the page for Amazon and McMaster-Carr -- price, specifications, images and PDFs (McMaster's 2-D drawing, Amazon's manuals), not just a title -- and from the address alone for any site at all. **Catalog detail filled in for you** from DigiKey: manufacturer, category, datasheet and parametric specifications, both when cataloging a part on its own and when filling the blanks on a product an order line matched. DigiKey is the only one needing credentials. See [Which Vendors Are Supported](docs/user-manual.md#which-vendors-are-supported)
- **MariaDB Storage Backend**: Production-ready database with Google Sheets export functionality
- **Multi-Row Item History**: Complete shortening history tracking with active/inactive item management
- **Barcode Scanner Integration**: Keyboard wedge barcode scanner support across all workflows
- **Advanced Search & Filtering**: Range queries, compound filters, CSV export, and URL bookmarking
- **Item History API**: RESTful endpoints for accessing complete item modification history
- **REST API**: JSON endpoints for creating items, querying autocomplete suggestions for free-form fields (thread size, purchase location, vendor, location, sub-location), retrieving the hierarchical materials taxonomy, recording, editing and receiving orders and purchases, and adding attachments and item photos by upload, URL or base64, plus a standalone Python client (`app/api_client.py`) with only `requests` as a dependency. See [REST API](docs/user-manual.md#rest-api)
- **MCP Server for AI Assistants**: Claude Code and Claude Desktop can search, add, edit, shorten and move items, manage products, counts and flags, record and receive orders, attach files and photos, and print labels through an MCP endpoint at `/mcp`, with the same validation as the web UI. See [MCP Server](docs/user-manual.md#mcp-server)
- **Thread System Management**: Standardized thread formats with semantic validation
- **Professional UI/UX**: Bootstrap 5.3.2 responsive interface with 15+ keyboard shortcuts
- **Performance Optimization**: Caching, batch operations, and monitoring capabilities
- **Production-Grade Error Handling**: Custom exceptions, circuit breakers, and comprehensive logging
- **Automated Deployment**: Complete Docker containerization and monitoring tools

![Product Catalog](docs/images/screenshots/user-manual/product_search.png)
*The product catalog: what you bought, what it cost, and where it came from -- filtered by category, tag or stock level*

## Quick Start (Docker)

```bash
docker pull ghcr.io/jantman/workshop-inventory-tracking:latest

# Run migrations first -- they are not applied automatically
docker run --rm --env-file inventory.env \
  ghcr.io/jantman/workshop-inventory-tracking:latest python manage.py db upgrade

docker run -d --name workshop-inventory --restart unless-stopped \
  --env-file inventory.env -p 5000:5000 \
  ghcr.io/jantman/workshop-inventory-tracking:latest
```

See [Docker Deployment](docs/deployment-guide.md#docker-deployment) for the
environment variables, CUPS setup for label printing, and upgrade steps.

## Quick Start (from source)

1. **Clone and Setup**:
   ```bash
   git clone [repository-url]
   cd workshop-inventory-tracking
   python -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configure Database**:
   - Follow the setup guide in [docs/deployment-guide.md](docs/deployment-guide.md)
   - Set up MariaDB database
   - Configure Google Sheets credentials for export functionality (optional)

3. **Run the Application**:
   ```bash
   flask run --debug
   ```

Once running, navigate to `http://127.0.0.1:5000` to access the inventory interface:

![Add Item Form](docs/images/screenshots/user-manual/add_item_form.png)
*Add item interface showing comprehensive material tracking fields*

## Documentation

- **[Deployment Guide](docs/deployment-guide.md)** - Docker and bare-metal deployment, configuration, and releases
- **[User Manual](docs/user-manual.md)** - Complete feature guide and workflows, covering both halves of the application: inventory, and the [product catalog](docs/user-manual.md#the-product-catalog)
- **[Browser Capture Extension](docs/capture-extension.md)** - Installing, configuring and updating the extension that reads a vendor's page
- **[Development Testing Guide](docs/development-testing-guide.md)** - Testing framework and development workflow
- **[Troubleshooting Guide](docs/troubleshooting-guide.md)** - Problem-solving and diagnostics

## Production Deployment

For production deployment, follow the comprehensive setup guide in [docs/deployment-guide.md](docs/deployment-guide.md) which covers:

- MariaDB installation and configuration
- Environment variable setup
- Database migrations
- Application service configuration

## Testing

The project includes a comprehensive testing framework with 100% success rates:

- **Unit Tests**: 66/66 passing - `nox -s tests`
- **E2E Tests**: 20/20 passing - `nox -s e2e`
- **Coverage Report**: `nox -s coverage`

## Requirements

- Python 3.13
- MariaDB database server
- Google Cloud Console access for API credentials (for export functionality)
- Chrome/Chromium browser (for E2E testing)
