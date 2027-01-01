"""
Product catalog service.

All business logic for the product catalog lives here: routes in the ``product``
blueprint stay thin and issue no ORM queries and no raw SQL.

Session handling follows the InventoryService precedent -- take ``storage.engine``
and build a sessionmaker from it -- rather than routing catalog queries through
the sheet-shaped ``Storage`` ABC, which cannot express them. ``expire_on_commit``
is off so that an object handed back to a route is still readable after its
session closes.
"""

import logging
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote

from sqlalchemy import and_, case, create_engine, func, or_
from sqlalchemy.orm import selectinload, sessionmaker

from .database import (
    ItemPhotoAssociation,
    OrderBundle,
    OrderDetails,
    Photo,
    Product,
    ProductAttachment,
    ProductIdentifier,
    ProductSpecification,
    ProductTag,
    Purchase,
    Tag,
)
from .exceptions import (
    CaptureDecisionRequired,
    DuplicateItemError,
    ItemNotFoundError,
    ValidationError,
)
from .mariadb_storage import MariaDBStorage
from .services import order_vendors
from .models import (
    BARCODE_ROW_NAMES,
    CandidatePurchase,
    CaptureAssessment,
    price_to_cents,
    CapturedBarcode,
    DigiKeyOrder,
    IdentifierType,
    LISTING_DETAIL_FIELDS,
    ListingCapture,
    ListingDetailsResult,
    ListingMatch,
    MANUFACTURER_PART_NUMBER_MAX_LENGTH,
    CapturedOrder,
    OrderCaptureResult,
    McMasterOrder,
    OrderCaptureReview,
    OrderLineState,
    OutstandingReceipt,
    OutstandingReceiptPlan,
    ProductDeletion,
    PurchaseDeletion,
    ReviewedLine,
    ScanClassification,
    ScanKind,
    ScanResolution,
    StockStatus,
    normalized_row_name,
)
from .utils import category as category_utils
from .utils import gtin as gtin_utils
from .utils import internal_id as internal_id_utils
from .utils import catalog_taxonomy
from .utils.batch_move import destination
from .utils.clock import local_now, utc_now
from .utils.numbers import whole_number
from .utils.scan_router import classify
from .utils.sql import escape_like as _escape_like
from config import Config

logger = logging.getLogger(__name__)

# update_order's "leave this field as it is" (072). None already means "clear
# it", which is what the web order edit form sends for a blank field; a JSON or
# MCP edit that does not mention the date or reference must not touch them.
KEEP = object()

MAX_DESCRIPTION_LENGTH = 255
MAX_CATEGORY_PATH_LENGTH = 512
MAX_TAG_LENGTH = 64
MAX_SPECIFICATION_NAME_LENGTH = 100

# The column widths of the product details a listing capture can write that have
# no validator of their own (app/database.py, Product). Checked before a
# details-only capture writes anything, so an over-long brand is a message on
# the page rather than a database error (044).
DETAIL_FIELD_MAX_LENGTHS = {
    'manufacturer': 200,
    'manufacturer_part_number': MANUFACTURER_PART_NUMBER_MAX_LENGTH,
    'location': 100,
    'sub_location': 100,
}

# The most an Integer and a Numeric(10, 2) column hold.
MAX_INTEGER = 2**31 - 1
MAX_PRICE = Decimal('99999999.99')

# The identifier types whose meaning depends on knowing whose identifier it is.
VENDOR_SCOPED_TYPES = (IdentifierType.VENDOR, IdentifierType.DISTRIBUTOR)

# BARCODE_ROW_NAMES (016 FR-001) now lives in app/models.py beside
# normalized_row_name, so a ListingCapture can say whether it carries a barcode
# without importing this module. It is imported above and still reachable here.

# The vendor name a DigiKey capture files purchases under. Matches what
# ``_vendor_from_url`` already derives from a digikey.com address, so a capture
# and a hand-typed purchase land in the same place. Existing rows spelled
# 'Digi-Key' are left as they are; this feature does not rewrite history.
DIGIKEY_VENDOR = 'DigiKey'

# The vendor name a McMaster-Carr capture files purchases under. This **must**
# equal what ``_vendor_from_url`` derives from an mcmaster.com address
# (app/product/routes.py) -- the two are compared, and a mismatch would make
# every captured order unfindable and every scanned bag unreceivable.
MCMASTER_VENDOR = 'McMaster-Carr'

# The vendor name an Amazon capture files purchases under. Same rule as the two
# above: it **must** equal what ``_vendor_from_url`` derives from an amazon.com
# address, because an order captured from an order page and a listing captured
# from a product page have to land under the same vendor or the order screen
# cannot find them.
AMAZON_VENDOR = 'Amazon'

# What an order line, the order-level details and a receipt line may carry
# (072). The JSON API and MCP pass caller dictionaries straight through, so a
# misspelt key is refused by name rather than silently ignored.
ORDER_LINE_FIELDS = frozenset({
    'product', 'new_product', 'quantity', 'unit_price', 'packs', 'pack_size',
    'pack_price', 'line_number', 'bundle_label', 'vendor_item_id',
    'listing_title', 'listing_url', 'notes',
})
# The keyword arguments create_product takes: what an order line's inline
# ``new_product`` may carry (072 FR-011).
PRODUCT_FIELDS = frozenset({
    'description', 'manufacturer', 'manufacturer_part_number',
    'specifications', 'category_path', 'location', 'sub_location',
    'quantity', 'reorder_threshold', 'notes', 'identifiers', 'tags',
})
ORDER_DETAIL_FIELDS = frozenset({'total', 'shipping', 'tax', 'fees', 'notes', 'bundles'})
ORDER_DETAIL_MONEY_FIELDS = ('total', 'shipping', 'tax', 'fees')
ORDER_BUNDLE_FIELDS = frozenset({'label', 'price'})
RECEIVE_LINE_FIELDS = frozenset({
    'purchase_id', 'quantity', 'count', 'location', 'sub_location', 'notes',
})
# The width of order_bundles.label and purchases.bundle_label.
MAX_BUNDLE_LABEL_LENGTH = 100

# How far apart two order dates may be before they cannot describe the same
# physical purchase (033 FR-003).
#
# **This is the range within which the operator is asked, not a range within
# which anything is merged.** Nothing is ever joined without an answer, so a
# generous window costs an occasional question about a genuine repeat purchase
# and buys never missing a real duplicate that an operator's typed date put
# weeks away from the vendor's. The case this exists for was four days apart
# (issue #129); the window is ninety.
#
# A constant rather than a setting: Constitution I forbids a configuration knob
# for a future that has not arrived, and there is one operator with one answer.
CANDIDATE_WINDOW = timedelta(days=90)


class CatalogService:
    """Business logic for products, identifiers, purchases and reorder state."""

    def __init__(self, storage: MariaDBStorage = None):
        """Initialize with a MariaDB storage backend.

        Args:
            storage: The storage backend to borrow an engine from. A new
                MariaDBStorage is built from config when omitted.
        """
        if storage is None:
            storage = MariaDBStorage()

        self.storage = storage
        self.engine = storage.engine or self._create_engine()
        # expire_on_commit=False: a Product returned to a route must still be
        # readable after the session that loaded it has closed.
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)

    def _create_engine(self):
        """Create a database engine when the storage backend has none"""
        return create_engine(
            Config.SQLALCHEMY_DATABASE_URI,
            **Config.SQLALCHEMY_ENGINE_OPTIONS
        )

    @contextmanager
    def _session(self):
        """Session scope that commits on success and rolls back on failure."""
        session = self.Session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # -- Products ----------------------------------------------------------

    def create_product(
        self,
        description: str,
        manufacturer: Optional[str] = None,
        manufacturer_part_number: Optional[str] = None,
        specifications: Optional[List[Dict[str, str]]] = None,
        category_path: Optional[str] = None,
        location: Optional[str] = None,
        sub_location: Optional[str] = None,
        quantity: Optional[int] = None,
        reorder_threshold: Optional[int] = None,
        notes: Optional[str] = None,
        identifiers: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
    ) -> Product:
        """Create a product and give it an internal code.

        The internal identifier is assigned here, not when a label is first
        printed, so every product is scannable from the moment it exists
        (FR-015).

        Args:
            description: The operator's human-readable identity for the product.
            manufacturer: Optional manufacturer name.
            manufacturer_part_number: Optional convenience copy of the MPN.
            specifications: Optional list of ``{'name', 'value'}`` entries, in
                the order they should display. ``None`` and ``[]`` both mean
                "no specifications" and are not distinguished.
            category_path: Optional category path; normalized before storage.
            location: Optional storage location (FR-033).
            sub_location: Optional bin or drawer within the location. NULL is an
                ordinary state, the same way location's is.
            quantity: Optional count. None means "not tracked" (FR-023).
            reorder_threshold: Optional threshold; only valid alongside a count.
            notes: Optional notes.
            identifiers: Optional list of ``{id_type, value, vendor?, override?}``.
            tags: Optional list of tag names.

        Returns:
            The created Product, with identifiers and tags loaded.

        Raises:
            ValidationError: If any field or identifier fails validation.
        """
        # Validated before the session opens, so a refused specification means no
        # product is created at all.
        validated = self._validated_product(
            description=description,
            manufacturer=manufacturer,
            manufacturer_part_number=manufacturer_part_number,
            specifications=specifications,
            category_path=category_path,
            location=location,
            sub_location=sub_location,
            quantity=quantity,
            reorder_threshold=reorder_threshold,
            notes=notes,
            identifiers=identifiers,
            tags=tags,
        )

        with self._session() as session:
            product_id = self._insert_product(session, validated).id

        logger.info(f"Created product {product_id}: {validated['description']}")
        return self.get_product(product_id)

    def _validated_product(
        self,
        description: Any,
        manufacturer: Optional[str] = None,
        manufacturer_part_number: Optional[str] = None,
        specifications: Optional[List[Dict[str, str]]] = None,
        category_path: Optional[str] = None,
        location: Optional[str] = None,
        sub_location: Optional[str] = None,
        quantity: Optional[int] = None,
        reorder_threshold: Optional[int] = None,
        notes: Optional[str] = None,
        identifiers: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """The validation half of :meth:`create_product`, touching no session.

        Split out (072 R4) so an order can validate every inline product before
        opening the one session that writes them with its purchases.
        Identifiers and tags are checked as they are inserted, which is inside
        that session, so a refusal there still rolls everything back.

        Returns:
            The values :meth:`_insert_product` takes.

        Raises:
            ValidationError: If a field fails validation.
        """
        description = self._validate_description(description)
        category_path = self._validate_category_path(category_path)
        quantity = self._validate_quantity(quantity)
        reorder_threshold = self._validate_reorder_threshold(reorder_threshold, quantity)
        entries = self._validate_specifications(specifications)
        return {
            'description': description,
            'manufacturer': _clean(manufacturer),
            'manufacturer_part_number': _clean(manufacturer_part_number),
            'category_path': category_path,
            'location': _clean(location),
            'sub_location': _clean(sub_location),
            'quantity': quantity,
            'reorder_threshold': reorder_threshold,
            'notes': _clean(notes),
            'specifications': entries,
            'identifiers': list(identifiers or []),
            'tags': list(tags or []),
        }

    def _insert_product(self, session, validated: Dict[str, Any]) -> Product:
        """The write half of :meth:`create_product`, inside the caller's session.

        Args:
            session: The open session to write in.
            validated: What :meth:`_validated_product` returned.

        Returns:
            The new Product, flushed so it has an id.

        Raises:
            ValidationError: An identifier or tag failed validation.
        """
        quantity = validated['quantity']
        product = Product(
            description=validated['description'],
            manufacturer=validated['manufacturer'],
            manufacturer_part_number=validated['manufacturer_part_number'],
            category_path=validated['category_path'],
            location=validated['location'],
            sub_location=validated['sub_location'],
            quantity=quantity,
            quantity_updated_at=utc_now() if quantity is not None else None,
            reorder_threshold=validated['reorder_threshold'],
            notes=validated['notes'],
        )
        session.add(product)
        session.flush()  # assign product.id

        # display_order is the surviving list index, so dropping a blank row
        # leaves no gap.
        for order, entry in enumerate(validated['specifications']):
            session.add(ProductSpecification(
                product_id=product.id,
                name=entry['name'],
                value=entry['value'],
                display_order=order,
            ))

        # Every product carries its own code from the start.
        session.add(ProductIdentifier(
            product_id=product.id,
            id_type=IdentifierType.INTERNAL.value,
            value=self._unique_internal_code(session),
            vendor='',
            validation_overridden=False,
        ))

        for spec in validated['identifiers']:
            try:
                self._add_identifier(session, product.id, **spec)
            except DuplicateItemError as clash:
                # FR-008: identity is this product's own row. A vendor that
                # reuses an item identifier for a different product must not
                # merge the two or mutate the first, so the new product is
                # created and the colliding identifier is simply left off for
                # the operator to resolve.
                logger.warning(
                    f"Identifier {spec.get('value')!r} already belongs to product "
                    f"{clash.item_id}; created product {product.id} without it"
                )

        for name in validated['tags']:
            self._attach_tag(session, product, name)

        session.flush()
        return product

    def get_product(self, product_id: int) -> Optional[Product]:
        """Load one product with its identifiers, purchases and tags.

        Args:
            product_id: The product's surrogate id.

        Returns:
            The Product, or None when no such product exists.
        """
        with self._session() as session:
            return (
                session.query(Product)
                .options(
                    selectinload(Product.identifiers),
                    selectinload(Product.purchases),
                    selectinload(Product.tags),
                    # _session() closes before the caller sees this, so the
                    # detail page's <dl> and to_dict would hit a detached
                    # instance without it.
                    selectinload(Product.specifications),
                )
                .filter(Product.id == product_id)
                .first()
            )

    def list_products(self, limit: int = 500) -> List[Product]:
        """List the catalog, most recently added first.

        Args:
            limit: Most products to return.

        Returns:
            A list of Products with their tags loaded.
        """
        with self._session() as session:
            return (
                session.query(Product)
                .options(
                    selectinload(Product.tags),
                    selectinload(Product.identifiers),
                    selectinload(Product.specifications),
                )
                .order_by(Product.date_added.desc())
                .limit(limit)
                .all()
            )

    def search_products(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        tag: Optional[str] = None,
        stock: Optional[str] = None,
        spec_name: Optional[str] = None,
        spec_value: Optional[str] = None,
        missing: Optional[str] = None,
        limit: int = 500,
    ) -> List[Product]:
        """Find products by text, category subtree, tag, stock state, spec and gaps.

        Args:
            query: Matched against description, specifications, manufacturer,
                manufacturer part number, notes and every recorded identifier
                value (FR-032, 009 FR-010).
            category: A category path; matches it *and its sub-categories*, on
                segment boundaries, so filtering "foo" never pulls in "foo-bar".
            tag: A tag name; ignores category entirely (FR-031).
            stock: One of 'low', 'on-order', 'tracked', 'untracked',
                'none-on-hand'. The last two are the distinction SC-007 requires
                stay unambiguous.
            spec_name: A specification name, matched whole and case-insensitively
                (FR-012, FR-015).
            spec_value: With ``spec_name``, narrows to values *containing* this
                text (FR-013, FR-014). On its own it adds no clause -- a value
                filter without a name is not offered, and unusable input is
                dropped rather than raised, matching the other filters.
            missing: One of 'category', 'location', 'either' -- the products
                still waiting for that information (065). Blank counts as
                missing; a sub-location alone is not a location.
            limit: Most products to return.

        Returns:
            The matching products, ordered by description.
        """
        with self._session() as session:
            statement = session.query(Product).options(
                selectinload(Product.tags),
                # Loaded up front: a caller reading product.internal_code off a
                # result would otherwise hit a detached instance.
                selectinload(Product.identifiers),
                selectinload(Product.specifications),
            )

            text = (query or '').strip()
            if text:
                pattern = f"%{text}%"
                matching_ids = session.query(ProductIdentifier.product_id).filter(
                    ProductIdentifier.value.like(pattern)
                )
                statement = statement.filter(or_(
                    Product.description.like(pattern),
                    # FR-017: free text still reaches everything it reached when
                    # specifications were one column of text.
                    Product.specifications.any(or_(
                        ProductSpecification.name.like(pattern),
                        ProductSpecification.value.like(pattern),
                    )),
                    Product.manufacturer_part_number.like(pattern),
                    Product.manufacturer.like(pattern),
                    # 009 FR-010: the one field the operator writes prose in was
                    # the one field they could not search. `like`, not `ilike`,
                    # deliberately -- matching the clauses around it is what
                    # stops notes and description ever drifting apart, and a
                    # NULL note is simply never true rather than an error.
                    Product.notes.like(pattern),
                    Product.id.in_(matching_ids),
                ))

            category_path = category_utils.canonical(category)
            if category_path is not None:
                statement = statement.filter(or_(
                    Product.category_path == category_path,
                    Product.category_path.like(
                        category_utils.descendant_like_pattern(category_path), escape='\\'
                    ),
                ))

            tag_name = _clean(tag)
            if tag_name:
                statement = statement.filter(
                    Product.tags.any(Tag.name == tag_name.lower())
                )

            statement = self._apply_specification_filter(
                statement, spec_name, spec_value
            )

            statement = self._apply_stock_filter(session, statement, stock)
            statement = self._apply_missing_filter(statement, missing)

            return statement.order_by(Product.description).limit(limit).all()

    def set_quantity(self, product_id: int, quantity: Optional[int]) -> Product:
        """Set, change or stop tracking a product's quantity (FR-022, FR-023).

        Three states, and the caller must be able to reach all three: a number
        counts, ``0`` means tracked with none on hand, and ``None`` means stop
        tracking. Setting a count stamps ``quantity_updated_at``; switching
        tracking off clears it, because an age for a count that no longer exists
        is worse than no age at all.

        Args:
            product_id: The product.
            quantity: The count, or None to stop tracking.

        Returns:
            The updated Product.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If the quantity is not a non-negative whole number.
        """
        value = self._validate_quantity(quantity)

        with self._session() as session:
            product = session.query(Product).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(
                    f"Product {product_id} not found", item_id=str(product_id)
                )

            if value is None:
                product.quantity = None
                product.quantity_updated_at = None
                # A threshold with nothing to compare against means nothing.
                product.reorder_threshold = None
            else:
                product.quantity = value
                product.quantity_updated_at = utc_now()

        return self.get_product(product_id)

    def set_stock_status(self, product_id: int, stock_status: Optional[str]) -> Product:
        """Set or clear the operator's manual low/out flag (FR-025).

        Independent of any count: an untracked product can be flagged low, which
        is the whole point -- the operator knows things the count does not.

        Storing a flag also records **when** it was stored (008 FR-001), and
        that happens even when the value stored equals the value already there
        (008 FR-002): re-pressing "Low" on a product already flagged low is the
        operator saying "I have just looked and it is still low", which is the
        only way to renew the evidence on a product that has no count. It is
        also what makes the re-assertion produce an UPDATE at all -- assigning
        an identical string is no change as far as SQLAlchemy is concerned, so
        before feature 008 that button press did nothing.

        Clearing the flag discards its date with it (008 FR-003), so a later
        flag can never inherit an older one's.

        Args:
            product_id: The product.
            stock_status: 'low', 'out', or None to clear the flag.

        Returns:
            The updated Product.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If the status is not a valid value.
        """
        if stock_status is None or stock_status == '':
            value = None
        else:
            try:
                value = StockStatus(str(stock_status).lower()).value
            except ValueError:
                valid = ', '.join(s.value for s in StockStatus)
                raise ValidationError(
                    f"Unknown stock status {stock_status!r}. Valid values: {valid}, or null",
                    field='stock_status', value=str(stock_status)
                )

        with self._session() as session:
            product = session.query(Product).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(
                    f"Product {product_id} not found", item_id=str(product_id)
                )
            product.stock_status = value
            # Written unconditionally, including when `value` equals what is
            # already stored: 008 FR-002 makes a re-assertion a fresh look.
            product.stock_status_updated_at = utc_now() if value else None

        return self.get_product(product_id)

    # -- Reorder -----------------------------------------------------------

    def get_reorder_products(self) -> List[Dict[str, Any]]:
        """Everything that needs buying, with what is already coming marked.

        All of it is computed here, at query time. There is no stored status
        column and no background job, so there is nothing that can drift out of
        step with the purchase data it would have been derived from.

        Args:
            None.

        Returns:
            One entry per low product: the Product, why it is low, and whether an
            order for it is already outstanding.
        """
        with self._session() as session:
            products = (
                session.query(Product)
                .options(selectinload(Product.tags), selectinload(Product.purchases))
                .filter(self._effectively_low_clause())
                .order_by(Product.description)
                .all()
            )

            on_order_ids = {
                row[0] for row in session.query(Product.id).filter(
                    self._on_order_clause()
                ).all()
            }

        return [
            {
                'product': product,
                'is_threshold_low': product.is_threshold_low,
                'is_manually_low': product.is_manually_low,
                'is_on_order': product.id in on_order_ids,
                'outstanding': [p for p in product.purchases if p.received_date is None],
            }
            for product in products
        ]

    def _apply_specification_filter(
        self, statement, spec_name: Optional[str], spec_value: Optional[str]
    ):
        """Narrow a product query to one recorded specification (FR-012..FR-015).

        ``func.lower`` on the name rather than ``==``: SQLite compares BINARY, and
        FR-015 is case-insensitive. This is a *read*, so the deployed collation
        also folding accents is accepted -- it returns a near-spelling the
        operator probably wanted, and nothing is written.
        """
        name = _clean(spec_name)
        if not name:
            # A value with no name adds no clause, matching how the other
            # filters treat input they cannot use.
            return statement

        conditions = [func.lower(ProductSpecification.name) == name.lower()]

        value = _clean(spec_value)
        if value:
            # Contained, not exact (FR-014). The operator's own wildcards are
            # escaped because an unescaped % returns wrong answers.
            #
            # func.lower on both sides for the same reason the name uses it: a
            # bare LIKE is case-insensitive on MariaDB because of the collation
            # and only incidentally so on SQLite, which folds ASCII but obeys
            # `PRAGMA case_sensitive_like`. Lowering both sides makes the two
            # backends agree rather than leaving it to each one's defaults. No
            # index is lost -- FR-014 matches with a leading wildcard, which no
            # index serves, which is why `value` has none.
            conditions.append(func.lower(ProductSpecification.value).like(
                f"%{_escape_like(value.lower())}%", escape='\\'
            ))

        return statement.filter(Product.specifications.any(and_(*conditions)))

    def _apply_stock_filter(self, session, statement, stock: Optional[str]):
        """Narrow a product query by stock state, all of it derived at query time"""
        if not stock:
            return statement

        if stock == 'tracked':
            return statement.filter(Product.quantity.isnot(None))
        if stock == 'untracked':
            return statement.filter(Product.quantity.is_(None))
        if stock == 'none-on-hand':
            return statement.filter(Product.quantity == 0)
        if stock == 'low':
            return statement.filter(self._effectively_low_clause())
        if stock == 'on-order':
            return statement.filter(self._on_order_clause())

        valid = "'low', 'on-order', 'tracked', 'untracked', 'none-on-hand'"
        raise ValidationError(
            f"Unknown stock filter {stock!r}. Valid values: {valid}",
            field='stock', value=str(stock)
        )

    def _apply_missing_filter(self, statement, missing: Optional[str]):
        """Narrow a product query to those lacking a category and/or location"""
        if not missing:
            return statement

        no_category = or_(Product.category_path.is_(None),
                          func.trim(Product.category_path) == '')
        no_location = or_(Product.location.is_(None),
                          func.trim(Product.location) == '')

        if missing == 'category':
            return statement.filter(no_category)
        if missing == 'location':
            return statement.filter(no_location)
        if missing == 'either':
            return statement.filter(or_(no_category, no_location))

        valid = "'category', 'location', 'either'"
        raise ValidationError(
            f"Unknown missing filter {missing!r}. Valid values: {valid}",
            field='missing', value=str(missing)
        )

    def _effectively_low_clause(self):
        """FR-027: manually flagged, or tracked and at/below its threshold"""
        return or_(
            Product.stock_status.in_([StockStatus.LOW.value, StockStatus.OUT.value]),
            and_(
                Product.quantity.isnot(None),
                Product.reorder_threshold.isnot(None),
                Product.quantity <= Product.reorder_threshold,
            ),
        )

    def _on_order_clause(self):
        """FR-028: derived from purchase data, never recorded separately"""
        return Product.purchases.any(Purchase.received_date.is_(None))

    def update_product(self, product_id: int, **fields: Any) -> Product:
        """Update a product's editable fields.

        Only the fields present in ``fields`` are touched, so a caller that knows
        about three fields cannot blank the other ten.

        Args:
            product_id: The product to update.
            **fields: Any of description, manufacturer, manufacturer_part_number,
                specifications, category_path, location, sub_location, notes,
                reorder_threshold.

                ``specifications`` is a list of ``{'name', 'value'}`` entries and
                *replaces* the product's complete set. Omitting the key leaves
                the existing rows alone; passing ``[]`` or ``None`` clears them.

        Returns:
            The updated Product.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If a supplied field fails validation.
        """
        # Deliberately excludes quantity, stock_status and both of their dates.
        # Those are written by set_quantity, set_stock_status, create_product,
        # receive_purchase and the receipt lines' ``count`` (_receive_lines,
        # 072), and by nothing else -- which is the whole of why "what can
        # reset an age" (008 SC-003) is answerable by reading five functions
        # rather than auditing the codebase. Do not add them here.
        editable = {
            'description', 'manufacturer', 'manufacturer_part_number',
            'specifications', 'category_path', 'location', 'sub_location',
            'notes', 'reorder_threshold',
        }
        unknown = set(fields) - editable
        if unknown:
            raise ValidationError(
                f"Not editable through update_product: {', '.join(sorted(unknown))}",
                field=sorted(unknown)[0]
            )

        # Validated before the session opens for the same reason create does it:
        # a refused specification must leave the product's other fields alone.
        entries = (
            self._validate_specifications(fields['specifications'])
            if 'specifications' in fields else None
        )

        with self._session() as session:
            product = session.query(Product).options(
                selectinload(Product.specifications)
            ).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))

            if entries is not None:
                # Replacement, not merge: the form always posts the complete set
                # and no row has an identity to diff against.
                product.specifications.clear()
                product.specifications.extend(
                    ProductSpecification(
                        name=entry['name'],
                        value=entry['value'],
                        display_order=order,
                    )
                    for order, entry in enumerate(entries)
                )

            if 'description' in fields:
                product.description = self._validate_description(fields['description'])
            if 'category_path' in fields:
                product.category_path = self._validate_category_path(fields['category_path'])
            if 'reorder_threshold' in fields:
                product.reorder_threshold = self._validate_reorder_threshold(
                    fields['reorder_threshold'], product.quantity
                )

            # specifications is not in this loop: it is a list of rows, not a
            # scalar, and is replaced above.
            for name in ('manufacturer', 'manufacturer_part_number',
                         'location', 'sub_location', 'notes'):
                if name in fields:
                    setattr(product, name, _clean(fields[name]))

        logger.info(f"Updated product {product_id}")
        return self.get_product(product_id)

    def set_category(self, product_ids: Iterable[int], category_path: Any) -> Dict[str, Any]:
        """Give several products one category (063, issue #201).

        The category is normalized by the same ``_validate_category_path`` that
        ``update_product`` uses, so a bulk set and an Edit Product save store the
        same value for the same input. Blank is refused rather than clearing the
        category: this action sets one. Every id is checked before anything is
        written, so a stale selection changes nothing.

        Args:
            product_ids: The products to change. Repeats are collapsed.
            category_path: The category as typed.

        Returns:
            ``{'category_path', 'products'}`` -- the canonical category applied
            and the number of distinct products given it.

        Raises:
            ValidationError: If no product is named or the category is blank or
                too long.
            ItemNotFoundError: If any id names no product.
        """
        ids = sorted(set(product_ids))
        if not ids:
            raise ValidationError("No products were selected", field='product_ids')

        canonical = self._validate_category_path(category_path)
        if canonical is None:
            raise ValidationError(
                "A category is required; blank does not set one.",
                field='category_path', value=category_path
            )

        with self._session() as session:
            products = session.query(Product).filter(Product.id.in_(ids)).all()
            missing = sorted(set(ids) - {product.id for product in products})
            if missing:
                raise ItemNotFoundError(
                    f"Product(s) not found: {', '.join(str(i) for i in missing)}. "
                    f"Reload the page and try again.",
                    item_id=str(missing[0])
                )
            for product in products:
                product.category_path = canonical

        logger.info(f"Set category {canonical!r} on {len(ids)} product(s)")
        return {'category_path': canonical, 'products': len(ids)}

    def move_product(
        self, code: str, location: str, sub_location: Optional[str] = None
    ) -> Product:
        """Move a product, found by its internal code, to a new location.

        The product Move page's write. Moving always replaces the sub-location,
        as it does for inventory items: one not given -- absent, ``None`` or
        blank -- is cleared. Only ``location`` and ``sub_location`` change.

        Args:
            code: The product's ``WIT`` internal code, in any case.
            location: The destination location. Must not be blank.
            sub_location: The destination sub-location, if any.

        Returns:
            The moved Product.

        Raises:
            ItemNotFoundError: If no product carries ``code``.
            ValidationError: If ``location`` is blank, or either value is not
                text or is longer than its column.
        """
        normalized = code.strip().upper() if isinstance(code, str) else ''
        product = None
        if internal_id_utils.is_internal_id(normalized):
            product = self.find_product_by_identifier(
                normalized, id_type=IdentifierType.INTERNAL.value
            )
        if product is None:
            raise ItemNotFoundError(f"No product carries the code {code}", item_id=str(code))

        new_location, new_sub_location = self._validated_destination(location, sub_location)
        moved = self.update_product(
            product.id, location=new_location, sub_location=new_sub_location
        )
        logger.info(
            f'Moved product {normalized} from "{product.location}" / "{product.sub_location}" '
            f'to "{new_location}" / "{new_sub_location}"'
        )
        return moved

    def _validated_destination(
        self, location: Any, sub_location: Any
    ) -> Tuple[str, Optional[str]]:
        """Where moving a product puts it: ``(location, sub_location)``.

        The checks :meth:`move_product` makes, shared with receiving (072 R6)
        so a location given on a receipt is held to exactly the same rules.
        Moving always replaces the sub-location: one not given is cleared.

        Raises:
            ValidationError: ``location`` blank, either value not text, or
                either longer than its column.
        """
        if not isinstance(location, str) or not location.strip():
            raise ValidationError("A location is required to move a product", field='location')
        if sub_location is not None and not isinstance(sub_location, str):
            raise ValidationError("A sub-location must be text", field='sub_location')

        new_location, new_sub_location = destination(location, sub_location)
        # Held to the column widths here, so an over-long scan is refused as one
        # failed move rather than failing at the database mid-batch.
        self._validate_detail_value('location', new_location)
        if new_sub_location is not None:
            self._validate_detail_value('sub_location', new_sub_location)
        return new_location, new_sub_location

    def merge_specifications(
        self, product_id: int, entries: List[Dict[str, str]]
    ) -> List[Dict[str, str]]:
        """Add captured specification rows without disturbing what is there.

        The counterpart to ``update_product``'s replace-on-write, and not a
        variant of it: the form posts a complete set, a capture posts an
        incomplete one. A capture landing on an existing product and *replacing*
        its specifications would delete every row the operator had typed, which
        FR-011 forbids in as many words.

        The rule, and the whole of it:

        * A captured name the product already carries is dropped whole, value
          included (FR-010). The operator looked at the thing; a selector did
          not.
        * Survivors are appended after the highest existing ``display_order``,
          so no existing row moves.
        * **Nothing is ever removed.** That is a property of this method rather
          than of its callers, which is the point of it being a method.

        Validation runs **row by row rather than as a batch**, so one over-long
        name costs one row and not the other twenty-four (FR-008 scenario 8). A
        capture is all-or-nothing about nothing.

        Args:
            product_id: The product to add to.
            entries: ``{'name', 'value'}`` dicts, as the agent found them.

        Returns:
            The validated entries it appended, in the order it appended them.
            Empty is an ordinary outcome -- recapturing an unchanged listing adds
            nothing the second time -- and not a failure.

            **The rows rather than a count, because the caller needs to know
            which ones.** ``_promote_barcode_rows`` turns a captured ``UPC`` row
            into a GTIN identifier, and 016 FR-003 limits that to rows this
            capture actually added. Whether a row was added is decided here and
            nowhere else, so reporting it here is what keeps the drop rule from
            being implemented twice.

        Raises:
            ItemNotFoundError: If the product does not exist.
        """
        with self._session() as session:
            product = session.query(Product).options(
                selectinload(Product.specifications)
            ).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(
                    f"Product {product_id} not found", item_id=str(product_id)
                )

            added = self._merge_specification_rows(product, entries)

        if added:
            logger.info(
                f"Merged {len(added)} captured specifications into product {product_id}"
            )
        return added

    def _merge_specification_rows(
        self, product: Product, entries: Optional[List[Dict[str, str]]]
    ) -> List[Dict[str, str]]:
        """``merge_specifications``' rule, applied to a product already loaded.

        Split out so ``apply_listing_details`` can merge inside the same session
        that fills the product's other fields, and still obey the one add-only
        rule rather than a copy of it. ``product.specifications`` must be loaded.
        """
        # Folded in Python, never in SQL. The deployment's collation folds
        # accents as well as case, so a comparison pushed into SQL would
        # call "Volt" and "Vôlt" one name on MariaDB and two under the unit
        # suite -- a rule meaning two different things on two backends.
        # ProductSpecification's own docstring already says
        # _validate_specifications is the authority and compares in Python;
        # this joins it.
        existing = {row.name.lower() for row in product.specifications}
        next_order = max(
            (row.display_order for row in product.specifications), default=-1
        ) + 1

        added = []
        for entry in entries or []:
            try:
                validated = self._validate_specifications([entry])
            except ValidationError as e:
                logger.info(f"Captured specification dropped: {e.message}")
                continue
            if not validated:
                continue

            name = validated[0]['name']
            key = name.lower()
            if key in existing:
                continue

            existing.add(key)
            product.specifications.append(ProductSpecification(
                name=name,
                value=validated[0]['value'],
                display_order=next_order,
            ))
            next_order += 1
            added.append(validated[0])
        return added

    # -- Filling a product in from a listing (044) --------------------------

    def products_missing_details(self, product_ids) -> Set[int]:
        """The products among these that hold no specification row at all.

        That is what "missing details" means (044 FR-014), derived rather than
        stored. Every listing capture writes rows -- the listing's own, "About
        this item", the description -- and a product an order line created has
        none, so the catalog's existing rows classify correctly with nothing to
        backfill (FR-015). A listing that yielded no rows leaves its product
        reading as missing, which is true: the capture got nothing.

        One query for the whole set, because the order page asks it of every
        line at once.
        """
        ids = {int(product_id) for product_id in product_ids if product_id is not None}
        if not ids:
            return set()

        with self._session() as session:
            detailed = {
                row[0] for row in
                session.query(ProductSpecification.product_id)
                .filter(ProductSpecification.product_id.in_(ids))
                .distinct()
            }
        return ids - detailed

    def _find_listing_product(
        self, item_id: str, vendor: str,
    ) -> Optional[Product]:
        """The product a vendor's item number names, whichever kind records it.

        ``find_listing_match`` and ``capture_order`` both ask this, and must
        get the same answer: the page offers details-only for the product the
        submit would otherwise attach to. Order captures record McMaster and
        DigiKey part numbers as ``DISTRIBUTOR``, and single-listing captures
        before 049 recorded McMaster's as ``VENDOR``, so asking for only one
        kind misses a product that is there (issue #171). ``VENDOR`` is tried
        first, so every Amazon lookup is answered by exactly the query it
        always was.
        """
        for id_type in VENDOR_SCOPED_TYPES:
            product = self.find_product_by_identifier(
                item_id, id_type=id_type.value, vendor=vendor
            )
            if product is not None:
                return product
        return None

    def find_listing_match(
        self,
        vendor: Optional[str],
        vendor_item_id: Optional[str],
        url: Optional[str] = None,
        order_date: Optional[Any] = None,
    ) -> Optional[ListingMatch]:
        """The product a listing capture's item number names, or None. Writes nothing.

        The confirmation page asks this before the operator submits, so it can
        offer "update this product's details only" up front (044 FR-001) rather
        than only once ``capture_order`` has raised a question.

        The order purchase is ``_find_captured_purchase``'s own answer -- the
        same one ``capture_order`` would reach with the same date -- kept only
        when an *order* capture wrote it and it sits on this same product. That
        is issue #156's case, and the page then puts one question naming the
        order instead of the two ``capture_order`` would raise (FR-009).

        Args:
            vendor: The vendor, as the capture derives it.
            vendor_item_id: The listing's item number, e.g. an ASIN.
            url: The listing's address, for the duplicate lookup's fallback.
            order_date: The date on the form, if any. Unparseable or blank is
                today, which is ``capture_order``'s default too.
        """
        vendor_name = _clean(vendor)
        item_id = _clean(vendor_item_id)
        if not vendor_name or not item_id:
            return None

        product = self._find_listing_product(item_id, vendor_name)
        if product is None:
            return None

        try:
            ordered = _parse_datetime(order_date, 'order_date')
        except ValidationError:
            # The capture itself will refuse this date with a message; the page
            # rendering that message still wants to know what the listing is.
            ordered = None
        ordered = ordered or local_now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        purchase = self._find_captured_purchase(
            vendor_name, item_id, _clean(url), ordered
        )
        from_order = (
            purchase is not None
            and purchase.supplier_order_reference
            and purchase.product_id == product.id
        )

        return ListingMatch(
            product_id=product.id,
            description=product.description,
            manufacturer=product.manufacturer,
            manufacturer_part_number=product.manufacturer_part_number,
            category_path=product.category_path,
            location=product.location,
            sub_location=product.sub_location,
            specifications=tuple(
                (row.name, row.value)
                for row in sorted(product.specifications, key=lambda r: r.display_order)
            ),
            order_purchase_id=purchase.id if from_order else None,
            order_reference=purchase.supplier_order_reference if from_order else None,
            order_vendor=purchase.vendor if from_order else None,
        )

    def apply_listing_details(
        self,
        product_id: int,
        listing: Optional[ListingCapture],
        proposed: Optional[Dict[str, Any]] = None,
        replace: Any = frozenset(),
    ) -> ListingDetailsResult:
        """Write a listing onto an existing product, and record no purchase.

        The whole of 044's details-only capture, and what an order capture uses
        to fill in the products its lines landed on. The rule, and all of it:

        * **A blank is filled.** A proposed value for a field the product holds
          nothing in is written, and so is a listing row whose name it lacks.
        * **A held value is kept unless it is named in** ``replace`` (FR-004,
          FR-005) -- a field by its column name, a row as ``spec:<name>``. The
          operator ticked it, looking at both values; nothing else overwrites.
          An order capture passes nothing, which is exactly FR-027's "fill what
          it lacks, overwrite nothing".
        * **A blank proposal changes nothing.** An empty form field is not a
          request to clear the product.
        * **No purchase is created, changed or deleted, and no count moves**
          (FR-002). Nothing here touches quantity, stock status or the reorder
          threshold -- the same fence ``update_product`` keeps.

        Every proposed value is validated before anything is written, so a
        refused one leaves the product exactly as it was. Barcode rows this call
        added or replaced are promoted afterwards by the existing rule (016), and
        pictures are the route's job, outside this, as for every capture.

        Args:
            product_id: The product to fill in.
            listing: What the agent read off the listing, or None.
            proposed: Values for the fields in ``LISTING_DETAIL_FIELDS`` -- from
                the confirmation form, or the listing's brand and part number.
            replace: The field names and ``spec:<name>`` keys the operator
                chose to overwrite.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If a proposed value is refused. Nothing is written.
        """
        proposed = proposed or {}
        replace = set(replace or ())

        values = {}
        for name, _label in LISTING_DETAIL_FIELDS:
            value = _clean(proposed.get(name))
            if value is not None:
                values[name] = self._validate_detail_value(name, value)

        entries = listing.specification_entries() if listing is not None else []
        listed = {}
        for entry in entries:
            row_name, row_value = _clean(entry.get('name')), _clean(entry.get('value'))
            if row_name and row_value:
                listed.setdefault(row_name.lower(), row_value)
        replace_rows = {
            key[len('spec:'):].strip().lower()
            for key in replace if key.startswith('spec:')
        }

        with self._session() as session:
            product = session.query(Product).options(
                selectinload(Product.specifications)
            ).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(
                    f"Product {product_id} not found", item_id=str(product_id)
                )

            filled, replaced = [], []
            for name, value in values.items():
                if value is None:
                    continue
                current = getattr(product, name)
                if not current:
                    setattr(product, name, value)
                    filled.append(name)
                elif current != value and name in replace:
                    setattr(product, name, value)
                    replaced.append(name)

            # Replacements before the merge, so a row the merge is about to
            # append can never be mistaken for one the operator ticked.
            replaced_rows = []
            for row in product.specifications:
                key = row.name.lower()
                if key in replace_rows and key in listed and row.value != listed[key]:
                    row.value = listed[key]
                    replaced_rows.append({'name': row.name, 'value': row.value})

            added_rows = self._merge_specification_rows(product, entries)

        if added_rows or replaced_rows:
            self._promote_barcode_rows(product_id, added_rows + replaced_rows)

        result = ListingDetailsResult(
            product_id=product_id,
            fields_filled=tuple(filled),
            fields_replaced=tuple(replaced),
            specifications_added=len(added_rows),
            specifications_replaced=len(replaced_rows),
        )
        logger.info(
            f"Listing details on product {product_id}: filled {list(filled)}, "
            f"replaced {list(replaced)}, {len(added_rows)} row(s) added, "
            f"{len(replaced_rows)} replaced; no purchase recorded"
        )
        return result

    def _validate_detail_value(self, name: str, value: str) -> Optional[str]:
        """One proposed product detail, held to its column's rules."""
        if name == 'description':
            return self._validate_description(value)
        if name == 'category_path':
            return self._validate_category_path(value)
        limit = DETAIL_FIELD_MAX_LENGTHS.get(name)
        if limit is not None and len(value) > limit:
            label = dict(LISTING_DETAIL_FIELDS).get(name, name)
            raise ValidationError(
                f"The {label} is longer than {limit} characters",
                field=name, value=value[:100],
            )
        return value

    # -- Identifiers -------------------------------------------------------

    def add_identifier(
        self,
        product_id: int,
        id_type: str,
        value: str,
        vendor: Optional[str] = None,
        override: bool = False,
    ) -> ProductIdentifier:
        """Attach a coded name to a product (FR-007).

        Args:
            product_id: The product to attach to.
            id_type: One of the IdentifierType values.
            value: The identifier as scanned or typed; normalized before storage.
            vendor: Required for VENDOR and DISTRIBUTOR types, which are only
                meaningful within a vendor.
            override: Store a GTIN whose check digit failed anyway (FR-010). The
                override is recorded on the row so it is visible rather than
                silent. There is no override for an all-zero no-read.

        Returns:
            The created ProductIdentifier.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If the identifier fails validation or already
                belongs to another product.
        """
        with self._session() as session:
            if session.query(Product).filter(Product.id == product_id).first() is None:
                raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))

            identifier = self._add_identifier(
                session, product_id, id_type=id_type, value=value,
                vendor=vendor, override=override,
            )
            session.flush()
            identifier_id = identifier.id

        with self._session() as session:
            return session.query(ProductIdentifier).filter(
                ProductIdentifier.id == identifier_id
            ).first()

    def remove_identifier(self, product_id: int, identifier_id: int) -> bool:
        """Detach a coded name from a product.

        Removing every identifier a product has leaves the product itself intact:
        identity is the product row, never one of its names (FR-008).

        Args:
            product_id: The owning product.
            identifier_id: The identifier row to remove.

        Returns:
            True when a row was removed, False when there was nothing to remove.
        """
        with self._session() as session:
            identifier = session.query(ProductIdentifier).filter(
                ProductIdentifier.id == identifier_id,
                ProductIdentifier.product_id == product_id,
            ).first()
            if identifier is None:
                return False
            if identifier.id_type == IdentifierType.INTERNAL.value:
                # The label code is printed on the product's label; nothing can
                # add it back, and without it the label scans as nothing.
                raise ValidationError(
                    "A product's internal code cannot be removed",
                    field='identifier_id', value=str(identifier_id)
                )

            session.delete(identifier)
            return True

    def find_product_by_identifier(
        self,
        value: str,
        id_type: Optional[str] = None,
        vendor: Optional[str] = None,
    ) -> Optional[Product]:
        """Find the product carrying a given identifier value.

        The unique key makes "at most one product" true, so this returns a
        product or nothing -- never a list to disambiguate.

        Args:
            value: The identifier value, already normalized by the caller.
            id_type: Optionally narrow to one IdentifierType.
            vendor: Optionally narrow to one vendor's scope.

        Returns:
            The owning Product, or None.
        """
        if not isinstance(value, str) or not value.strip():
            return None

        with self._session() as session:
            query = session.query(ProductIdentifier).filter(
                ProductIdentifier.value == value.strip()
            )
            if id_type is not None:
                identifier_type = self._validate_identifier_type(id_type)
                query = query.filter(ProductIdentifier.id_type == identifier_type.value)
            if vendor is not None:
                query = query.filter(ProductIdentifier.vendor == (vendor.strip() or ''))

            identifier = query.first()
            if identifier is None:
                return None

        return self.get_product(identifier.product_id)

    # -- Purchases ---------------------------------------------------------

    def record_purchase(
        self,
        product_id: int,
        vendor: str,
        vendor_item_id: Optional[str] = None,
        listing_title: Optional[str] = None,
        listing_url: Optional[str] = None,
        order_date: Optional[datetime] = None,
        received_date: Optional[datetime] = None,
        quantity: Optional[int] = None,
        unit_price: Optional[Any] = None,
        order_reference: Optional[str] = None,
        supplier_order_reference: Optional[str] = None,
        notes: Optional[str] = None,
        pack_size: Optional[int] = None,
        pack_price: Optional[Decimal] = None,
        order_line_number: Optional[Any] = None,
    ) -> Purchase:
        """Record one acquisition of a product (FR-004, FR-005).

        Args:
            product_id: The product acquired.
            vendor: Who it came from. Required -- provenance is the point.
            vendor_item_id: The vendor's own identifier, if there is one.
            listing_title: The vendor's raw title, if captured at order time.
            listing_url: The listing's address, if captured at order time. Its
                own field rather than a line in notes, because the duplicate
                check reads it and notes is the operator's to overwrite.
            order_date: When it was ordered.
            received_date: When it arrived. None means the order is outstanding.
            quantity: How many.
            unit_price: Price per unit, as a Decimal.
            order_reference: The *customer's* order number -- ECIA ``K``.
            supplier_order_reference: The *supplier's* order number -- ECIA
                ``1K``, which for DigiKey is the sales order number. A different
                number from the one above; both are printed on the same label.
            notes: Free text.
            order_line_number: Which line of the supplier order this is (072).
                Refused when another purchase already holds that line.

        Returns:
            The created Purchase.

        Raises:
            ItemNotFoundError: If the product does not exist.
            ValidationError: If a field fails validation.
        """
        line_number = self._validate_order_line_number(order_line_number)
        _refuse_slash_in_order_number(_clean(supplier_order_reference), 'supplier_order_reference')
        columns = self._purchase_columns(
            vendor=vendor,
            vendor_item_id=vendor_item_id,
            listing_title=listing_title,
            listing_url=listing_url,
            order_date=order_date,
            received_date=received_date,
            quantity=quantity,
            unit_price=unit_price,
            order_reference=order_reference,
            supplier_order_reference=supplier_order_reference,
            notes=notes,
            pack_size=pack_size,
            pack_price=pack_price,
        )

        with self._session() as session:
            if session.query(Product).filter(Product.id == product_id).first() is None:
                raise ItemNotFoundError(f"Product {product_id} not found", item_id=str(product_id))

            purchase = Purchase(
                product_id=product_id, order_line_number=line_number, **columns
            )
            self._refuse_taken_line(session, purchase)
            session.add(purchase)
            session.flush()
            purchase_id = purchase.id

        logger.info(
            f"Recorded purchase {purchase_id} of product {product_id} from {columns['vendor']}"
        )
        return self.get_purchase(purchase_id)

    def _purchase_columns(
        self,
        vendor: Any,
        vendor_item_id: Optional[str] = None,
        listing_title: Optional[str] = None,
        listing_url: Optional[str] = None,
        order_date: Optional[Any] = None,
        received_date: Optional[Any] = None,
        quantity: Optional[Any] = None,
        unit_price: Optional[Any] = None,
        order_reference: Optional[str] = None,
        supplier_order_reference: Optional[str] = None,
        notes: Optional[str] = None,
        pack_size: Optional[int] = None,
        pack_price: Optional[Decimal] = None,
    ) -> Dict[str, Any]:
        """A purchase's column values from typed fields, validated (072 R3).

        The one implementation of "a purchase from typed fields": both
        :meth:`record_purchase` and an order's lines go through it, so neither
        can accept what the other refuses. Pure -- no session, nothing written.

        ``pack_size`` and ``pack_price`` are stored as given: they arrive
        already settled, by :meth:`_pack_columns` or a capture path.

        Returns:
            Keyword arguments for ``Purchase(...)``, less ``product_id``.

        Raises:
            ValidationError: If a field fails validation.
        """
        vendor_name = _clean(vendor)
        if not vendor_name:
            raise ValidationError("Vendor is required on a purchase", field='vendor')

        order_date = _parse_datetime(order_date, 'order_date')
        received_date = _parse_datetime(received_date, 'received_date')
        quantity = self._validate_purchase_quantity(quantity)
        price = self._validate_price(unit_price)
        self._validate_receipt_order(order_date, received_date)

        return {
            'vendor': vendor_name,
            'vendor_item_id': _clean(vendor_item_id),
            'listing_title': _clean(listing_title),
            'listing_url': _clean(listing_url),
            'order_date': order_date,
            'received_date': received_date,
            'quantity': quantity,
            'unit_price': price,
            'order_reference': _clean(order_reference),
            'supplier_order_reference': _clean(supplier_order_reference),
            'notes': _clean(notes),
            # What the vendor charged, where it sold a pack (046). Both
            # NULL for a purchase recorded by hand, which is the default
            # and must stay so: nothing about a pack may be inferred.
            'pack_size': pack_size,
            'pack_price': pack_price,
        }

    def _pack_columns(
        self,
        packs: Optional[Any] = None,
        pack_size: Optional[Any] = None,
        pack_price: Optional[Any] = None,
        quantity: Optional[Any] = None,
        unit_price: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Quantity, unit price and the stored pack from the typed pack fields.

        The arithmetic of :meth:`record_purchase_with_pack`, shared with an
        order's lines (072 FR-011): an empty quantity or unit price is worked
        out from the pack, a typed one is the operator's.

        Returns:
            ``quantity``, ``unit_price``, ``pack_size`` and ``pack_price``, for
            :meth:`_purchase_columns`.

        Raises:
            ValidationError: If a field fails validation, or the quantity or
                unit price is left to the pack fields without a pack size of 2
                or more -- which would otherwise record neither, in silence.
        """
        pack_count = self._validate_pack_size(pack_size)
        paid_per_pack = self._validate_price(pack_price, field='pack_price')
        count = self._validate_purchase_quantity(quantity)
        price = self._validate_price(unit_price)
        if pack_count < 2:
            # A pack of one is no pack (046 FR-031): beside a typed quantity
            # and price the pack fields change nothing, and one pack is the
            # Record a Purchase form's default. Only a value the pack would
            # have had to supply is a question.
            if count is None:
                try:
                    bought = self._validate_purchase_quantity(packs)
                except ValidationError as exc:
                    raise ValidationError(str(exc), field='packs') from exc
                if bought is not None and bought != 1:
                    raise ValidationError(
                        "Packs bought needs a pack size of 2 or more",
                        field='packs',
                    )
            if price is None and paid_per_pack is not None:
                raise ValidationError(
                    "A pack price needs a pack size of 2 or more", field='pack_price'
                )
        count, price = self._apply_pack(
            count, price, packs, pack_count, paid_per_pack,
        )
        return {
            'quantity': count,
            'unit_price': price,
            **_pack_fields(self, pack_count, paid_per_pack),
        }

    def record_purchase_with_pack(
        self,
        product_id: int,
        packs: Optional[Any] = None,
        pack_size: Optional[Any] = None,
        pack_price: Optional[Any] = None,
        quantity: Optional[Any] = None,
        unit_price: Optional[Any] = None,
        **fields: Any,
    ) -> Purchase:
        """Record a Purchase, as typed on the product's form (058).

        The same three pack fields the capture page has: how many packs were
        bought, what one cost and how many came in it. An empty Quantity or
        Unit Price is worked out from them, so the result does not depend on
        ``pack-unit-price.js`` having run; a typed one is the operator's. This
        form is never pre-filled, so empty is the whole of "untouched".

        The vendor's pack is stored when the operator *states* one -- a size of
        two or more, with a price. That is not the inference the 046 contract
        forbids on a hand-recorded purchase: nothing is worked out backwards
        from the quantity and unit price.

        Args:
            product_id: The product acquired.
            packs: Packs Bought. Blank means one.
            pack_size: Units in the Pack. Blank means one, which is no pack.
            pack_price: Paid for the Pack.
            quantity: Items brought in, if typed.
            unit_price: Price of one item, if typed.
            **fields: Everything else :meth:`record_purchase` takes.

        Returns:
            The created Purchase.

        Raises:
            ValidationError: If a field fails validation. Nothing is written.
        """
        return self.record_purchase(
            product_id,
            **self._pack_columns(packs, pack_size, pack_price, quantity, unit_price),
            **fields,
        )

    def get_purchase(self, purchase_id: int) -> Optional[Purchase]:
        """Load one purchase.

        Args:
            purchase_id: The purchase's id.

        Returns:
            The Purchase, or None.
        """
        with self._session() as session:
            return session.query(Purchase).filter(Purchase.id == purchase_id).first()

    def get_purchase_history(self, product_id: int) -> List[Purchase]:
        """Every purchase of a product, oldest order first (FR-006).

        Args:
            product_id: The product.

        Returns:
            The purchases in chronological order. Purchases with no order date
            sort last, because an unknown date is not an early one.
        """
        with self._session() as session:
            purchases = session.query(Purchase).filter(
                Purchase.product_id == product_id
            ).all()

        return sorted(
            purchases,
            key=lambda p: (p.order_date is None, p.order_date or datetime.min, p.id),
        )

    def get_latest_purchase(self, product_id: int) -> Optional[Purchase]:
        """The most recent purchase by order date (FR-006).

        Undated purchases are *not* candidates while any dated one exists. The
        history sorts them last on the grounds that an unknown date is not an
        early one -- but "last in that list" is not the same as "most recent",
        and treating it that way turns an honest agnosticism about the date into
        a false claim of recency.

        Args:
            product_id: The product.

        Returns:
            The most recent dated purchase; the last-added undated one if none of
            them carry a date at all; None if there are no purchases.
        """
        history = self.get_purchase_history(product_id)
        dated = [p for p in history if p.order_date is not None]

        if dated:
            return dated[-1]
        return history[-1] if history else None

    def get_latest_price(self, product_id: int) -> Optional[Decimal]:
        """The unit price of the most recent purchase by order date (FR-006).

        Args:
            product_id: The product.

        Returns:
            The price as a Decimal, or None when nothing priced has been bought.
        """
        history = self.get_purchase_history(product_id)
        dated = [p for p in history if p.order_date is not None]

        # A dated purchase always beats an undated one, however recently the
        # undated row happened to be entered.
        for candidate in (dated, history):
            for purchase in reversed(candidate):
                if purchase.unit_price is not None:
                    return purchase.unit_price
        return None

    def capture_order(
        self,
        vendor: str,
        vendor_item_id: Optional[str] = None,
        listing_title: Optional[str] = None,
        url: Optional[str] = None,
        unit_price: Optional[Any] = None,
        quantity: Optional[int] = None,
        order_date: Optional[datetime] = None,
        description: Optional[str] = None,
        manufacturer: Optional[str] = None,
        manufacturer_part_number: Optional[str] = None,
        acknowledged_duplicate_of: Optional[Any] = None,
        attach_to: Optional[Any] = None,
        listing: Optional[ListingCapture] = None,
        category_path: Optional[str] = None,
        location: Optional[str] = None,
        sub_location: Optional[str] = None,
        packs: Optional[Any] = None,
        pack_size: Optional[Any] = None,
        pack_price: Optional[Any] = None,
        refuse_missing_product: bool = False,
    ) -> Purchase:
        """Capture an order while the vendor's listing is still on screen.

        Creates an *unreceived* purchase (FR-020) and either attaches it to the
        product the captured identifier already names or creates one (FR-021).

        **It confirms rather than guesses.** Two things it used to decide alone
        it now refuses to decide: a capture that looks like one already recorded,
        and an item id that already names a product without corroboration. Either
        raises ``CaptureDecisionRequired`` carrying a ``CaptureAssessment``, and
        raises it *before anything is written* -- a caller handling that exception
        is looking at a database this call has not touched.

        Args:
            vendor: The vendor, derived from the listing's host.
            vendor_item_id: The vendor's identifier, e.g. an Amazon ASIN.
            listing_title: The page title, as the vendor wrote it.
            url: The listing URL, recorded on the purchase.
            unit_price: Price, if the operator supplied one.
            quantity: Quantity, if the operator supplied one.
            order_date: When it was ordered. Defaults to today.
            description: The operator's own wording for the product, authored
                while the listing is on screen. **Blank falls back to the listing
                title** rather than raising -- the opposite of the rule at
                receipt, where there is nothing to fall back to.
            manufacturer: Optional; recorded on a newly created product, and half
                of the corroboration test.
            manufacturer_part_number: Optional; the other half.
            acknowledged_duplicate_of: The id of a purchase the operator was
                shown and chose to record alongside anyway.
            attach_to: ``None`` to decide automatically, ``'new'`` to force a new
                product, or a product id to attach to.
            category_path: Where the operator files the product. Validated and
                normalized up front, with the price and the quantity, so an
                over-length path is refused before any question is raised.
            location: The storage location, as the operator states it.
            sub_location: The bin or drawer. Accepted with or without a
                ``location``, because the catalog stores one without the other.

                **None of these three is ever read off the listing** (018
                FR-013). No selector can produce a category or a shelf, and a
                guessed value that looks stated is worse than a blank one. On a
                product this call *creates*, blank means uncategorized, which is
                an ordinary state. On one it *attaches to*, a stated value
                replaces what the product held -- the rule ``description``
                already follows -- and a blank one changes nothing.
            listing: What the capture agent read off the vendor's page, if
                anything. ``None`` is exactly today's behaviour, which is what
                keeps the paste-a-URL form and the JSON representation of
                ``/api/capture`` working untouched. Its specification rows and
                its description are merged onto the product **after the product
                is resolved** -- the merge target is not known until the
                duplicate and recycled-identifier questions have been settled,
                so applying it any earlier would apply it to the wrong product.
                It never fetches an image; that is the route's job, and
                deliberately outside this transaction.
            refuse_missing_product: Raise when ``attach_to`` names a product
                that does not exist, instead of creating one. For a caller that
                can correct the id, which a page's operator cannot.

        Returns:
            The newly created Purchase.

        Raises:
            ValidationError: If vendor is missing or a value fails validation.
            CaptureDecisionRequired: If a duplicate or an uncorroborated
                identifier match needs the operator's answer. Nothing is written.
            ItemNotFoundError: With ``refuse_missing_product``, if ``attach_to``
                names a product that does not exist. Nothing is written.
        """
        vendor_name = _clean(vendor)
        if not vendor_name:
            raise ValidationError("Vendor is required to capture an order", field='vendor')

        item_id = _clean(vendor_item_id)
        title = _clean(listing_title)
        listing_url = _clean(url)
        ordered = _parse_datetime(order_date, 'order_date') or local_now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        price = self._validate_price(unit_price)
        count = self._validate_purchase_quantity(quantity)

        # 046. A listing that sells a pack of 100 puts 100 items on the shelf,
        # and until this feature the quantity recorded was the number of
        # *packs* -- one. `pack-unit-price.js` derives both visible fields as
        # the operator types, so `count` and `price` usually arrive already
        # converted. This is the same **override detection** the order review
        # uses (``contracts/pack-conversion.md`` §2), and for the same reason:
        # without it a browser with JavaScript disabled records the wrong
        # number in silence.
        #
        # **Comparing against None is not enough.** This form is rendered with
        # `quantity` pre-filled from `listing.quantity_from_pack`, which is
        # *one pack's worth* -- so with JS off the submitted `count` is
        # non-empty whatever the operator typed into Packs Bought, and their
        # "2" would be discarded. What distinguishes "untouched" from
        # "overruled" is equality with the value this form was rendered
        # carrying, which is reconstructible because it is a pure function of
        # the listing.
        pack_count = self._validate_pack_size(pack_size)
        paid_per_pack = self._validate_price(pack_price)
        if pack_count > 1:
            count, price = self._apply_pack(
                count, price, packs, pack_count, paid_per_pack,
                *self._rendered_pack_defaults(listing),
            )
        # Here rather than inside create_product/update_product so that an
        # over-length path is refused before the duplicate and recycled-
        # identifier questions are put to the operator, keeping this method's
        # "a refused capture writes nothing" contract in one place.
        filed_under = self._validate_category_path(category_path)

        # Blank is not an error here, it is a fallback (FR-003). Only a
        # non-blank description is held to the length limit (FR-006).
        wording = _clean(description)
        if wording is not None:
            wording = self._validate_description(wording)

        # The product is saved before the purchase, so a value the purchase's
        # columns cannot hold has to be refused before either.
        self._refuse_oversized_purchase(
            vendor=vendor_name, vendor_item_id=item_id, listing_title=title,
            listing_url=listing_url, quantity=count, unit_price=price,
            pack_size=pack_count, pack_price=paid_per_pack,
        )

        acknowledged = _as_int(acknowledged_duplicate_of)
        requested_product_id = None if attach_to == 'new' else _as_int(attach_to)
        create_new_requested = attach_to == 'new'

        # Both questions are worked out before either is raised, so a capture
        # that is a probable repeat *and* lands on a recycled identifier asks
        # once and is answered once. Nothing below writes.
        duplicate = self._find_captured_purchase(vendor_name, item_id, listing_url, ordered)
        duplicate_open = duplicate is not None and acknowledged != duplicate.id

        # FR-021: attach when the identifier already names a product -- but only
        # silently when the operator asked for it, or when the manufacturer and
        # part number both agree (FR-019).
        match = None
        if item_id:
            match = self._find_listing_product(item_id, vendor_name)

        product = None
        match_open = False
        if create_new_requested:
            product = None
        elif requested_product_id is not None:
            if match is not None and match.id != requested_product_id:
                # The answer was about a different product; it is stale.
                match_open = True
            else:
                product = self.get_product(requested_product_id)
        elif match is not None:
            if _corroborates(match, manufacturer, manufacturer_part_number):
                product = match
            else:
                match_open = True

        if duplicate_open or match_open:
            reasons = []
            assessment = {}
            if duplicate_open:
                reasons.append(
                    f"a purchase from {vendor_name} for this listing is already recorded "
                    f"on {duplicate.order_date.date():%Y-%m-%d}"
                    if duplicate.order_date else
                    f"a purchase from {vendor_name} for this listing is already recorded"
                )
                assessment.update(
                    duplicate_purchase_id=duplicate.id,
                    duplicate_order_date=duplicate.order_date,
                    duplicate_vendor=duplicate.vendor,
                    # Set only when the recognized row is a line of an order
                    # (033 FR-018). Naming the order is what tells the operator
                    # which record they are being asked about, and it is the
                    # only thing distinguishing this from the same-day case.
                    duplicate_order_reference=duplicate.supplier_order_reference,
                )
            if match_open:
                reasons.append(f"vendor item {item_id} already names a product")
                assessment.update(
                    matched_product_id=match.id,
                    matched_product_description=match.description,
                    matched_product_manufacturer=match.manufacturer,
                    matched_product_part_number=match.manufacturer_part_number,
                )

            logger.info(f"Capture needs a decision: {'; '.join(reasons)}; nothing written")
            raise CaptureDecisionRequired(
                f"This capture needs a decision: {'; '.join(reasons)}.",
                CaptureAssessment(**assessment),
            )

        if requested_product_id is not None and product is None:
            if refuse_missing_product:
                raise ItemNotFoundError(
                    f"Product {requested_product_id} not found", item_id=str(requested_product_id)
                )
            # The spec's stated edge case: the choice named a product that has
            # since gone. Creating one is what would have happened had there
            # been no match, and beats failing on a page the operator cannot
            # fix from.
            logger.info(
                f"Capture asked to attach to product {requested_product_id}, which "
                f"no longer exists; creating a product instead"
            )

        if product is None:
            product = self.create_product(
                description=(
                    wording
                    or title
                    or f"{vendor_name} item {item_id or 'without an identifier'}"
                ),
                manufacturer=manufacturer,
                manufacturer_part_number=manufacturer_part_number,
                notes=f"Captured from {listing_url}" if listing_url else None,
                identifiers=(
                    # Only when the identifier is free. A vendor item id names
                    # at most one product per vendor, so a deliberately separate
                    # product cannot claim one the matched product already
                    # holds -- the purchase still records it as its own
                    # vendor_item_id, which is where it belongs anyway.
                    #
                    # McMaster's part number is recorded as its order capture
                    # records it (028 FR-012); every other vendor as it always
                    # has been.
                    [{'id_type': (IdentifierType.DISTRIBUTOR.value
                                  if vendor_name == MCMASTER_VENDOR
                                  else IdentifierType.VENDOR.value),
                      'value': item_id, 'vendor': vendor_name}]
                    if item_id and match is None else None
                ),
                category_path=filed_under,
                location=location,
                sub_location=sub_location,
            )
        else:
            # FR-005: the operator is looking at the listing and is the
            # authority. Manufacturer and part number are deliberately *not*
            # written onto an existing product -- a mismatch there is the
            # evidence the recycled-identifier question depends on.
            #
            # **Filing is written by presence, not by value** (018 FR-010).
            # ``_clean('')`` and ``canonical('')`` are both None, and
            # update_product writes every key it is given -- so passing these
            # three unconditionally would set the columns to NULL and unfile a
            # product on every capture where the operator touched none of them.
            # Omitting the key is how "I am not saying" is said.
            changes = {}
            if wording is not None and wording != product.description:
                changes['description'] = wording
            # The two tests differ on purpose: _clean('///') is truthy and reads
            # as stated, while canonical('///') is None and would be stored as
            # NULL. Each field is asked the question its own normalizer answers.
            if filed_under is not None:
                changes['category_path'] = filed_under
            if _clean(location) is not None:
                changes['location'] = location
            if _clean(sub_location) is not None:
                changes['sub_location'] = sub_location
            if changes:
                self.update_product(product.id, **changes)

        if listing is not None:
            self._apply_listing(product.id, listing)

        return self.record_purchase(
            product.id,
            vendor=vendor_name,
            vendor_item_id=item_id,
            listing_title=title,
            listing_url=listing_url,
            order_date=ordered,
            quantity=count,
            unit_price=price,
            # What the vendor charged, beside what the catalog records. Both
            # or neither, and never a pack of 1 -- see
            # `contracts/purchase-pack-fields.md`.
            **_pack_fields(self, pack_count, paid_per_pack),
        )

    @staticmethod
    def _refuse_oversized_purchase(**values: Any) -> None:
        """Refuse a value that does not fit its purchases column.

        Raises:
            ValidationError: Naming the first field that does not fit.
        """
        for field, value in values.items():
            if value is None:
                continue
            label = field.replace('_', ' ')
            if isinstance(value, str):
                limit = Purchase.__table__.c[field].type.length
                if len(value) > limit:
                    raise ValidationError(
                        f"The {label} is longer than {limit} characters",
                        field=field, value=value[:100],
                    )
                continue
            limit = MAX_PRICE if isinstance(value, Decimal) else MAX_INTEGER
            if value > limit:
                raise ValidationError(
                    f"The {label} is too large: {value}", field=field, value=str(value)
                )

    def _apply_pack(
        self,
        count: Optional[int],
        price: Optional[Decimal],
        packs: Any,
        pack_count: int,
        paid_per_pack: Optional[Decimal],
        rendered_count: Optional[int] = None,
        rendered_price: Optional[Decimal] = None,
    ) -> tuple:
        """The quantity and unit price a stated pack implies (046, 058).

        One rule for the capture form and Record a Purchase: a value the
        operator left untouched is worked out from the pack, and one they
        typed is theirs. "Untouched" is empty, or equal to what the form was
        rendered carrying -- which only the capture page pre-fills, so only it
        passes ``rendered_count`` and ``rendered_price``.

        A pack of one is no pack, and changes nothing.

        Returns:
            ``(quantity, unit_price)``.
        """
        if pack_count < 2:
            return count, price
        if count is None or count == rendered_count:
            bought = self._validate_purchase_quantity(packs) or 1
            count = bought * pack_count
        if paid_per_pack is not None and (price is None or price == rendered_price):
            price = self._validate_price(paid_per_pack / pack_count)
        return count, price

    def _rendered_pack_defaults(self, listing) -> tuple:
        """The quantity and unit price the capture form was rendered carrying.

        The counterpart of :meth:`_rendered_pack_size` for the single-listing
        page: override detection needs to know what the operator was *shown*,
        and this reconstructs it. **Must stay a pure function of the listing**,
        because it is called at submission to reproduce a render that has
        already happened.

        It mirrors `capture.html` exactly, and has to keep doing so -- the two
        drifting apart is the failure mode, not a cosmetic inconsistency:

        * ``quantity`` ← ``listing.quantity_from_pack`` (one pack's worth)
        * ``unit_price`` ← ``listing.price``, else ``unit_price_from_pack``

        Returns:
            ``(quantity, unit_price)``, either of which may be None -- for a
            capture with no listing at all, which is the pasted-URL path where
            the operator types every field and nothing was pre-filled.
        """
        if listing is None:
            return None, None

        try:
            count = int(str(listing.quantity_from_pack).strip())
        except (TypeError, ValueError):
            count = None

        return count, self._validate_price(
            listing.price or listing.unit_price_from_pack
        )

    def _validate_pack_size(self, pack_size: Any) -> int:
        """How many items came in one pack. 1 when none was stated (046).

        Raises:
            ValidationError: Not a whole number of at least 1. Never coerced --
                a "0" or a "1.5" is a question about the pack, and answering it
                silently with "no pack" records the wrong quantity (FR-011).
        """
        if pack_size is None or pack_size == '':
            return 1
        try:
            size = int(str(pack_size).strip())
        except (TypeError, ValueError):
            size = 0
        if size < 1:
            raise ValidationError(
                f"The pack size must be a whole number of items, one or more: "
                f"{pack_size!r}",
                field='pack_size',
            )
        return size

    def _apply_listing(self, product_id: int, listing: ListingCapture) -> None:
        """Write the parts of a capture that belong to the product.

        The rows and the description, through one ``merge_specifications`` call
        so that both obey the same "already present wins" rule. A product that
        already has a ``Description`` keeps the one it has, which is the same
        rule as everything else and is what "the operator's value wins" means
        when the operator has not touched it.

        The brand is **not** written here. It reaches ``products.manufacturer``
        through the ``manufacturer`` parameter, which the route fills from the
        listing when the operator left it blank -- and onto an *existing* product
        ``capture_order`` deliberately does not write it at all, because a
        mismatch there is the evidence the recycled-identifier question depends
        on.
        """
        entries = listing.specification_entries()
        if entries:
            self._promote_barcode_rows(
                product_id, self.merge_specifications(product_id, entries)
            )

    def _promote_barcode_rows(
        self, product_id: int, added: List[Dict[str, str]]
    ) -> None:
        """Turn the barcode-named rows a capture added into GTIN identifiers.

        016's whole feature. A listing that publishes a UPC has handed us the
        thing that makes the product findable by the barcode on its box, and
        storing it only as a specification throws that away.

        **It reads the rows the merge added, not the rows the listing carried,
        and that is FR-003 in its entirety.** A captured row whose name the
        product already lists is dropped by ``merge_specifications`` and never
        reaches this list, so it cannot be promoted -- what is in the
        specification list is what was promoted, and no identifier can contradict
        a row the operator can see.

        **There is no override, deliberately** (FR-004). A value that fails its
        check digit is skipped and stays a specification row. ``add_identifier``
        has an override for a value an operator typed and stood behind; nobody
        typed this one, so nobody would see the prompt, and an unattended
        override is how a wrong barcode becomes permanent.

        Nothing here can fail the capture (FR-011). The purchase is already
        resolved by the time this runs, and a barcode the catalog will not accept
        is a smaller problem than a capture that refuses to complete.
        """
        for entry in added:
            if not _is_barcode_row_name(entry.get('name')):
                continue

            raw = entry.get('value') or ''
            key = gtin_utils.normalize_and_validate(raw)
            if key is None:
                logger.info(
                    f"Captured {entry.get('name')} row {raw!r} is not a valid barcode; "
                    f"kept as a specification on product {product_id}"
                )
                continue

            try:
                self.add_identifier(product_id, IdentifierType.GTIN.value, key)
                logger.info(f"Promoted captured barcode {key} onto product {product_id}")
            except DuplicateItemError as e:
                # FR-006: the catalog already has a claim on this value. Leaving
                # it as a specification is the only answer that does not guess.
                logger.info(
                    f"Captured barcode {key} not promoted onto product {product_id}: "
                    f"product {e.item_id} already holds it"
                )
            except ValidationError as e:
                # Belt and braces: normalize_and_validate has already agreed the
                # value is storable, so reaching here means the identifier rules
                # changed underneath this and the capture should still finish.
                logger.warning(
                    f"Captured barcode {key} refused by add_identifier: {e.message}"
                )

    def describe_captured_barcodes(
        self, product_id: int, listing: ListingCapture
    ) -> List[CapturedBarcode]:
        """What became of a listing's barcode-named rows, for the operator.

        Read-only, and called by the capture route **after** the write, so every
        outcome is derived from the catalog's final state rather than carried out
        of the write path. See the class docstring on
        :class:`~app.models.CapturedBarcode` for why the report is state-shaped.

        Args:
            product_id: The product the capture resolved to.
            listing: What the capture agent read off the vendor's page.

        Returns:
            One entry per barcode-named row, in listing order, deduplicated by
            normalized key -- a listing carrying both a 12-digit ``UPC`` and its
            13-digit ``EAN`` form is publishing one barcode, and two lines saying
            so reads as two. Empty when the listing carried no barcode-named row,
            which is when the route says nothing at all (FR-013).
        """
        notes: List[CapturedBarcode] = []
        seen = set()

        product = self.get_product(product_id)
        # What the product's specification list holds *now*, folded the way
        # merge_specifications folds it. This is how a row that did not survive
        # the merge is recognized -- see the first test in the loop.
        listed = {_fold(row.name): row.value for row in (product.specifications if product else [])}

        for entry in listing.specifications if listing else []:
            name = entry.get('name') or ''
            if not _is_barcode_row_name(name):
                continue

            raw = (entry.get('value') or '').strip()
            key = gtin_utils.normalize_and_validate(raw)

            # Only equivalent *valid* forms are one barcode (FR-009). Two rows
            # carrying the same unusable text are still two rows, and FR-009
            # wants every one of them accounted for.
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)

            listed_value = listed.get(_fold(name))
            kept = listed_value == raw

            # **Tested first, before anything about the value itself.** The
            # product already carries a row of this name holding something else,
            # so the merge dropped this one whole and the captured value is
            # stored nowhere (FR-010). Every outcome below would tell the
            # operator where the value is, and it is not anywhere.
            if listed_value is not None and not kept:
                notes.append(CapturedBarcode(
                    row_name=name, value=raw, outcome='not_examined',
                    kept_as_specification=False,
                ))
                continue

            if key is None:
                notes.append(CapturedBarcode(
                    row_name=name, value=raw, outcome='unusable',
                    kept_as_specification=kept,
                ))
                continue

            holder = self.find_product_by_identifier(key, id_type=IdentifierType.GTIN.value)
            if holder is not None and holder.id == product_id:
                notes.append(CapturedBarcode(
                    row_name=name, value=key, outcome='recorded',
                    kept_as_specification=kept,
                ))
            elif holder is not None:
                notes.append(CapturedBarcode(
                    row_name=name, value=key, outcome='taken',
                    holder_id=holder.id, holder_description=holder.description,
                    kept_as_specification=kept,
                ))
            else:
                # Inferred, not flagged: every row the merge *added* was either
                # promoted -- so this product holds it -- or refused because
                # another product does. A valid barcode nobody holds, on a row
                # whose value is already listed, is the same-value drop (FR-010).
                notes.append(CapturedBarcode(
                    row_name=name, value=key, outcome='not_examined',
                    kept_as_specification=kept,
                ))

        return notes

    def _find_captured_purchase(
        self,
        vendor: str,
        vendor_item_id: Optional[str],
        listing_url: Optional[str],
        order_date: datetime,
    ) -> Optional[Purchase]:
        """What a repeat capture looks like: same vendor, same listing, same day.

        The item id is the key when there is one. When there is not -- most
        vendors' URLs yield none -- the listing's address stands in for it
        (FR-013), which is what makes a second capture of the same page
        recognizable rather than a second purchase.

        The address is compared **exactly**, and deliberately not normalized. The
        case this has to catch is one page captured twice in a sitting, where
        ``location.href`` is byte-identical between clicks. Stripping "tracking
        junk" would need per-vendor rules -- Amazon puts ``/ref=sr_1_3`` in the
        path, not the query -- and a normalizer that is right for one vendor and
        wrong for the next produces false warnings on genuinely different
        listings, which is worse than a missed one.

        **A second arm, for one specific case** (033 FR-017). The same-day rule
        above is right for two clicks on one listing and wrong for a listing
        captured after the *order* it came on was: the operator types the date
        they remember and the vendor states its own, and the reported case had
        them four days apart (issue #129). So when the same-day query finds
        nothing, one more is tried -- and it is restricted to purchases that
        carry a supplier order number.

        **That restriction is what keeps the blast radius to this feature.** An
        ordinary repeat capture of a listing months later still meets only the
        same-day rule and still records a second purchase without a question;
        only a row an order capture wrote can be recognized across days. The
        listing-URL fallback is not widened either, and could not be: an order
        capture writes the *order page* address into ``listing_url``, never the
        listing's.
        """
        day_start = order_date.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)

        with self._session() as session:
            query = session.query(Purchase).filter(
                Purchase.vendor == vendor,
                Purchase.order_date >= day_start,
                Purchase.order_date < day_end,
            )
            if vendor_item_id:
                query = query.filter(Purchase.vendor_item_id == vendor_item_id)
            elif listing_url:
                query = query.filter(Purchase.listing_url == listing_url)
            else:
                # No identifier and no address: nothing to recognize, and saying
                # so is more honest than matching on the vendor and the date.
                return None

            same_day = query.first()
            if same_day is not None or not vendor_item_id:
                return same_day

            ordered = (
                session.query(Purchase)
                .filter(
                    Purchase.vendor == vendor,
                    Purchase.vendor_item_id == vendor_item_id,
                    Purchase.supplier_order_reference.isnot(None),
                    Purchase.order_date.isnot(None),
                    Purchase.order_date >= order_date - CANDIDATE_WINDOW,
                    Purchase.order_date <= order_date + CANDIDATE_WINDOW,
                )
                .order_by(Purchase.id)
                .all()
            )
            if not ordered:
                return None

            # Nearest by date, ties by lowest id -- the same choice
            # ``_assign_candidates`` makes, for the same reason: the operator is
            # about to be told which row this is, so which row it is must not
            # depend on how the database felt like ordering them.
            return min(
                ordered,
                key=lambda row: (abs(row.order_date - order_date), row.id),
            )

    def receive_purchase(
        self,
        purchase_id: int,
        received_date: Optional[datetime] = None,
        quantity: Optional[int] = None,
        unit_price: Optional[Any] = None,
        notes: Optional[str] = None,
        description: Optional[str] = None,
        counted: bool = False,
    ) -> Purchase:
        """Mark an outstanding purchase received, amending it if reality differed.

        What arrives is allowed to differ from what was ordered, so quantity and
        price can be amended here -- and so can the product's description, which
        is the whole point of confirming it with the thing in hand (FR-022).

        Receiving also **clears the product's manual low flag** (FR-029). This is
        the asymmetry worth stating: a threshold-derived low clears itself once
        the count changes, but a manually flagged product stays flagged until
        something clears it, and nothing else knows the operator's intent.

        A tracked count goes up by what arrived, and its **age does not move**
        (008 FR-007, FR-008). Those are two halves of one rule: the number the
        catalog reports should account for the delivery, and the date beside it
        should keep meaning "the last time a person counted". Adding to a count
        from a packing slip is not counting, and a screen that says otherwise
        undermines the age display everything else here depends on. What the
        receipt changed is recorded, with its date and quantity, on the purchase
        that changed it.

        ``counted`` is the one exception, and it is the operator's to make (041
        FR-003). Often the shelf is right there while the box is being unpacked,
        and the operator does look. Saying so moves the age; the rule that holds
        is not "receiving never refreshes an age" but "the machine never asserts
        a verification, and the operator always may".

        Marking an already-received purchase received again is a no-op, not an
        error.

        Args:
            purchase_id: The purchase that arrived.
            received_date: When. Defaults to now.
            quantity: The quantity actually received, if it differed.
            unit_price: The price actually paid, if it differed.
            notes: Replacement notes, if any.
            description: The product's description, confirmed or corrected
                against the thing in hand. ``None`` leaves it alone; **blank is
                refused** (FR-024) -- unlike at capture, there is no listing
                title here to fall back to.
            counted: The operator asserting they have counted what is on the
                shelf, and that the count this receipt arrives at is that
                number. An act, not a value -- it carries no quantity of its
                own. False, the default, is the behaviour feature 008 shipped.

        Returns:
            The updated Purchase.

        Raises:
            ItemNotFoundError: If the purchase does not exist.
            ValidationError: If an amended value fails validation.
        """
        received = _parse_datetime(received_date, 'received_date') or local_now()
        amended_quantity = self._validate_purchase_quantity(quantity)
        amended_price = self._validate_price(unit_price)
        # Validated before the session opens, so a refusal leaves the received
        # state alone as well as the description.
        amended_description = (
            self._validate_description(description) if description is not None else None
        )

        with self._session() as session:
            purchase = session.query(Purchase).filter(Purchase.id == purchase_id).first()
            if purchase is None:
                raise ItemNotFoundError(
                    f"Purchase {purchase_id} not found", item_id=str(purchase_id)
                )

            self._validate_receipt_order(purchase.order_date, received)

            if amended_quantity is not None:
                purchase.quantity = amended_quantity
            if amended_price is not None:
                purchase.unit_price = amended_price
            if notes is not None:
                purchase.notes = _clean(notes)

            product = session.query(Product).filter(
                Product.id == purchase.product_id
            ).first()

            # Outside the already-received guard on purpose (FR-025). Receiving
            # twice is a no-op for the received date and for the count; it is
            # not a no-op for a description the operator has just corrected with
            # the thing in front of them.
            if (
                product is not None
                and amended_description is not None
                and amended_description != product.description
            ):
                product.description = amended_description

            # Outside it for the same reason (041 FR-010): the operator either
            # looked at the shelf just now or did not, and what state this
            # purchase was already in has no bearing on that.
            #
            # `utc_now()` and not `received`, which the operator may have
            # backdated on this very form: an age is a recorded instant
            # (app/utils/clock.py), and quantity_age subtracts it from utc_now.
            #
            # Guarded on a tracked count, because receiving never starts one
            # (041 FR-006, 008 FR-009) -- but deliberately *not* on
            # purchase.quantity as the increment above is. A delivery with no
            # number on it does not stop the operator having counted the drawer.
            if counted and product is not None and product.quantity is not None:
                product.quantity_updated_at = utc_now()

            self._apply_receipt(purchase, product, received)

        return self.get_purchase(purchase_id)

    def receive_order_lines(
        self,
        vendor_name: str,
        order_number: str,
        purchase_ids: Iterable[Any],
        received_date: Optional[Any] = None,
    ) -> Tuple[int, int]:
        """Receive several lines of one order as ordered, all at once (060).

        Each outstanding line gets exactly what :meth:`receive_purchase` does
        with nothing amended and ``counted`` left false: the ordered quantity is
        what arrived, and nobody is asserting they looked in the drawer.

        **All or nothing.** One session for the whole batch, and every line is
        checked before any is changed, so a refusal leaves every ticked line as
        it was -- a bulk receipt never half-happens.

        Args:
            vendor_name: The order's vendor, as stored on its purchases.
            order_number: The order's number.
            purchase_ids: The ticked lines. Every one must be on this order.
            received_date: When they arrived. Blank means now, as on the
                receipt screen.

        Returns:
            ``(received, skipped)`` -- lines newly received, and ticked lines
            that were already received and so left alone.

        Raises:
            ValidationError: Nothing ticked, a line not on this order, an
                unreadable date, or a date before a line's order date.
        """
        result = self._receive_lines(
            _receipt_lines(purchase_ids), received_date, order=(vendor_name, order_number)
        )
        return result['received'], result['skipped']

    def receive_purchases(
        self,
        purchase_ids: Iterable[Any],
        received_date: Optional[Any] = None,
    ) -> Tuple[int, int]:
        """Receive outstanding purchases from any orders, as ordered, at once (062).

        The Outstanding Products page's receipt: :meth:`receive_order_lines`
        without the one-order restriction, because a delivery day's boxes come
        from several orders. Same effects, same all-or-nothing session.

        Args:
            purchase_ids: The ticked purchases, from any order or none.
            received_date: When they arrived. Blank means now.

        Returns:
            ``(received, skipped)``, as :meth:`receive_order_lines`.

        Raises:
            ValidationError: Nothing ticked, a purchase that no longer exists,
                an unreadable date, or a date before a line's order date.
        """
        result = self._receive_lines(_receipt_lines(purchase_ids), received_date)
        return result['received'], result['skipped']

    def _receive_lines(
        self,
        lines: Any,
        received_date: Optional[Any],
        order: Optional[Tuple[str, str]] = None,
        addressed: bool = False,
    ) -> Dict[str, Any]:
        """The bulk receipt behind the order page, Outstanding Products and the API.

        Every line is checked before any is changed, in one session, so a
        refusal leaves every line -- its receipt, any count and any location --
        as it was (072 FR-026). ``order``, a ``(vendor, order_number)`` pair,
        additionally requires every purchase to be on that order.

        Each line is a dict with ``purchase_id`` and, optionally (072 R6):

        * ``quantity`` -- what actually arrived; amends the purchase.
        * ``notes`` -- replaces the purchase's notes.
        * ``count`` -- the shelf count after the receipt. Sets the product's
          quantity absolutely, starting tracking if it was untracked, and dates
          the count now. Applied **after every receipt in the call**, so the
          receipt's increment does not stack on it and it wins over another
          line of the same product. Two counts for one product are refused.
        * ``location`` / ``sub_location`` -- moves the product, as
          :meth:`move_product` does.

        In order: amend quantity and notes; :meth:`_apply_receipt` (unchanged:
        an already-received line is a no-op and is not counted twice); then
        counts; then moves. Counts and moves apply to an already-received line
        too -- the operator is stating what is on the shelf now. Quantity and
        notes on an already-received line are refused: they belong to the
        receipt, which has already happened.

        Args:
            lines: The receipt lines.
            received_date: When they arrived. Blank means now.
            order: Restrict to one order.
            addressed: Refusals name the line (``"Line N: ..."``, field
                ``lines[i].<field>``) -- the API's form. False keeps the web
                pages' messages, which have no line to name.

        Returns:
            A ReceiveResult dict: ``received`` (lines newly received),
            ``skipped`` (already received), ``lines`` (per line, in order:
            ``{purchase_id, received: bool, count_set: int|None, moved_to:
            {location, sub_location}|None}``) and ``product_ids`` (the products
            touched, in first-seen order).
        """
        def refuse(index: int, refusal: ValidationError, field: Optional[str] = None):
            return _line_refusal(index, refusal, field) if addressed else refusal

        if not isinstance(lines, list) or not lines:
            raise ValidationError("Tick at least one line to receive", field='purchase_id')

        received = _parse_datetime(received_date, 'received_date') or local_now()

        options = []
        first_line: Dict[int, int] = {}
        for index, line in enumerate(lines):
            try:
                option = self._receipt_line_options(line)
            except ValidationError as refusal:
                raise refuse(index, refusal)
            if option['purchase_id'] in first_line:
                raise refuse(index, ValidationError(
                    f"Purchase {option['purchase_id']} is already line "
                    f"{first_line[option['purchase_id']] + 1} of this receipt",
                    field='purchase_id'
                ))
            first_line[option['purchase_id']] = index
            options.append(option)

        with self._session() as session:
            query = session.query(Purchase).filter(Purchase.id.in_(list(first_line)))
            if order is not None:
                vendor_name, order_number = order
                cleaned = (order_number or '').strip()
                query = query.filter(
                    Purchase.vendor == vendor_name,
                    Purchase.supplier_order_reference == cleaned,
                )
            found = {purchase.id: purchase for purchase in query}
            if len(found) != len(first_line):
                if addressed:
                    index = next(i for i, o in enumerate(options) if o['purchase_id'] not in found)
                    missing = options[index]['purchase_id']
                    raise refuse(index, ValidationError(
                        f"Purchase {missing} is not on {vendor_name} order {cleaned}"
                        if order is not None else f"Purchase {missing} not found",
                        field='purchase_id'
                    ))
                if order is not None:
                    # A stale page or a mistyped address must not receive a
                    # line of some other order.
                    raise ValidationError(
                        f"Some ticked lines are not on {vendor_name} order {cleaned}",
                        field='purchase_id'
                    )
                # Deleted since the page was rendered.
                raise ValidationError(
                    "Some ticked lines no longer exist; reload the page",
                    field='purchase_id'
                )

            counted: Dict[int, int] = {}
            moved: Dict[int, Tuple[int, Tuple[str, Optional[str]]]] = {}
            for index, option in enumerate(options):
                purchase = found[option['purchase_id']]
                if purchase.received_date is None:
                    try:
                        self._validate_receipt_order(purchase.order_date, received)
                    except ValidationError as refusal:
                        raise refuse(index, refusal)
                else:
                    # Amendments belong to the receipt; an already-received
                    # line's quantity must keep matching what it added to the
                    # count. Refused rather than dropped, so the caller knows.
                    for field, given in (
                        ('quantity', option['quantity'] is not None),
                        ('notes', option['notes'] is not _ABSENT),
                    ):
                        if given:
                            raise refuse(index, ValidationError(
                                f"Purchase {purchase.id} is already received; its "
                                f"{field} cannot be amended by receiving it -- edit "
                                f"the purchase instead",
                                field=field
                            ))
                if option['count'] is not None:
                    if purchase.product_id in counted:
                        raise refuse(index, ValidationError(
                            f"Line {counted[purchase.product_id] + 1} already counts this "
                            f"product -- a shelf has one count",
                            field='count'
                        ))
                    counted[purchase.product_id] = index
                if option['destination'] is not None:
                    earlier = moved.get(purchase.product_id)
                    if earlier is not None and earlier[1] != option['destination']:
                        raise refuse(index, ValidationError(
                            f"Line {earlier[0] + 1} already moves this product somewhere else",
                            field='location'
                        ))
                    moved[purchase.product_id] = (index, option['destination'])

            results = []
            products: Dict[int, Product] = {}
            newly_received = 0
            # Receipts in purchase-id order, as the web pages always did.
            for index in sorted(range(len(options)), key=lambda i: options[i]['purchase_id']):
                option = options[index]
                purchase = found[option['purchase_id']]
                # Amendments belong to the receipt (an already-received line
                # carrying one was refused above).
                if purchase.received_date is None:
                    if option['quantity'] is not None:
                        purchase.quantity = option['quantity']
                    if option['notes'] is not _ABSENT:
                        purchase.notes = option['notes']
                product = session.query(Product).filter(
                    Product.id == purchase.product_id
                ).first()
                if product is not None:
                    products.setdefault(product.id, product)
                if self._apply_receipt(purchase, product, received):
                    newly_received += 1
                    results.append((index, True))
                else:
                    results.append((index, False))
            results.sort()

            line_results = [
                {
                    'purchase_id': options[index]['purchase_id'],
                    'received': was_received,
                    'count_set': None,
                    'moved_to': None,
                }
                for index, was_received in results
            ]

            # After every receipt, so an increment cannot stack on a count
            # (072 R6). `utc_now()` for the age, as `counted` uses: an age is a
            # recorded instant, not the backdatable received date.
            for product_id, index in counted.items():
                product = products.get(product_id)
                if product is None:
                    continue
                product.quantity = options[index]['count']
                product.quantity_updated_at = utc_now()
                line_results[index]['count_set'] = options[index]['count']

            for product_id, (index, (location, sub_location)) in moved.items():
                product = products.get(product_id)
                if product is None:
                    continue
                product.location = location
                product.sub_location = sub_location
                line_results[index]['moved_to'] = {
                    'location': location, 'sub_location': sub_location,
                }

            product_ids = list(dict.fromkeys(
                found[option['purchase_id']].product_id for option in options
            ))

        return {
            'received': newly_received,
            'skipped': len(options) - newly_received,
            'lines': line_results,
            'product_ids': product_ids,
        }

    def _receipt_line_options(self, line: Any) -> Dict[str, Any]:
        """One receipt line's options, validated (072 R6); refusals unprefixed."""
        if not isinstance(line, dict):
            raise ValidationError("A line must be an object")
        _refuse_unknown_keys(line, RECEIVE_LINE_FIELDS, 'receipt line')

        try:
            purchase_id = whole_number(line.get('purchase_id'))
        except (TypeError, ValueError):
            raise ValidationError("Not a purchase id", field='purchase_id')

        try:
            count = self._validate_quantity(line.get('count'))
        except ValidationError as refusal:
            raise ValidationError(refusal.message, field='count')

        destination_given = (
            line.get('location') not in (None, '') or line.get('sub_location') not in (None, '')
        )
        notes = line['notes'] if 'notes' in line and line['notes'] is not None else _ABSENT
        if notes is not _ABSENT:
            notes = _clean(notes)
        return {
            'purchase_id': purchase_id,
            'quantity': self._validate_purchase_quantity(line.get('quantity')),
            'count': count,
            'destination': (
                self._validated_destination(line.get('location'), line.get('sub_location'))
                if destination_given else None
            ),
            'notes': notes,
        }

    def _apply_receipt(
        self, purchase: Purchase, product: Optional[Product], received: datetime
    ) -> bool:
        """What receiving does to a purchase and its product, inside a session.

        Shared by :meth:`receive_purchase` and :meth:`_receive_lines` (the order
        page and Outstanding Products), so a line received in bulk ends up exactly as one received singly with
        nothing amended (060 SC-003).

        An already-received purchase is left alone: its date stands and the count
        is not touched a second time.

        Returns:
            True if this call received the purchase, False if it already was.
        """
        if purchase.received_date is not None:
            return False
        purchase.received_date = received

        if product is not None:
            # A tracked count goes up by what arrived, which clears any
            # threshold-derived low on its own (008 FR-007).
            #
            # The count's age is deliberately *not* touched here (008
            # FR-008). Arithmetic against a packing slip is not a
            # verification: the number moved, but nobody has looked in the
            # drawer, and quantity_updated_at means the last time somebody
            # did. The one thing that can say somebody has is the operator
            # saying so -- `counted`, handled by receive_purchase.
            if product.quantity is not None and purchase.quantity:
                product.quantity = product.quantity + purchase.quantity

            # The manual flag has to be cleared explicitly -- this is the
            # other half of FR-029, and the half nothing else covers. Its
            # date goes with it (008 FR-006), so that a flag set again
            # later cannot inherit this one's age.
            if product.stock_status is not None:
                logger.info(
                    f"Clearing manual stock flag and its date on product "
                    f"{product.id}: purchase {purchase.id} received"
                )
                product.stock_status = None
                product.stock_status_updated_at = None
        return True

    @staticmethod
    def _delete_unused_photos(session, photo_ids: Iterable[int]) -> None:
        """Delete each photo that no attachment and no inventory item still uses.

        Call it after flushing the delete of the attachments that named them.

        **This is the third statement of one rule.** The other two are
        PhotoService.delete_attachment and
        PhotoService.cleanup_orphaned_photos; a change to the rule has to
        find all three. It is restated rather than shared because
        PhotoService holds a *separate* session, so calling into it here
        would make this two transactions -- and a crash between them would
        leave photos the caller promised were gone.
        """
        for photo_id in photo_ids:
            still_referenced = session.query(ProductAttachment).filter(
                ProductAttachment.photo_id == photo_id
            ).count() or session.query(ItemPhotoAssociation).filter(
                ItemPhotoAssociation.photo_id == photo_id
            ).count()

            if not still_referenced:
                photo = session.query(Photo).filter(Photo.id == photo_id).first()
                if photo is not None:
                    session.delete(photo)

    def delete_product(self, product_id: int) -> Optional[ProductDeletion]:
        """Remove a product recorded in error, and everything only it owns (077).

        Its identifiers, specifications, tag links and attachments go with it,
        and so does any photo those attachments were the last reference to.

        **Refused while the product has a purchase**, because the foreign key
        cascades: deleting the product would take its purchase history, and
        lines off orders, without a word. The product row is locked before the
        check, so no purchase can be added between it and the delete.

        Args:
            product_id: The product to remove.

        Returns:
            A ProductDeletion describing what went, or None when there was no
            such product.

        Raises:
            ValidationError: The product has purchases. Nothing was changed.
        """
        with self._session() as session:
            product = session.query(Product).filter(
                Product.id == product_id
            ).with_for_update().first()
            if product is None:
                return None

            purchases = session.query(Purchase).filter(
                Purchase.product_id == product_id
            ).count()
            if purchases:
                noun = 'purchase' if purchases == 1 else 'purchases'
                raise ValidationError(
                    f"Product {product_id} has {purchases} {noun} and cannot be deleted. "
                    f"If they were recorded in error too, delete them first.",
                    field='product_id', value=str(product_id)
                )

            photo_ids = [attachment.photo_id for attachment in product.attachments]
            deletion = ProductDeletion(
                product=product.to_dict(include_related=True),
                attachments_deleted=len(photo_ids),
            )

            session.delete(product)
            # Flush so the reference check sees the attachment rows gone.
            session.flush()
            self._delete_unused_photos(session, photo_ids)

        identifiers = [
            (i['id_type'], i['value'], i['vendor']) for i in deletion.product['identifiers']
        ]
        logger.info(
            f"Deleted product {product_id} with identifiers {identifiers}, "
            f"manufacturer {deletion.product['manufacturer']!r}, "
            f"part number {deletion.product['manufacturer_part_number']!r} "
            f"and {deletion.attachments_deleted} attachment(s)"
        )
        return deletion

    def delete_purchase(self, purchase_id: int) -> Optional[PurchaseDeletion]:
        """Remove one purchase recorded in error (032 FR-001, issue #130).

        A duplicate, a mis-captured line, an order captured twice by different
        paths. Several deliberate decisions elsewhere are written up as safe
        *because* the operator can delete a purchase afterwards -- an orphaned
        purchase is "reported and never deleted", a line excluded at capture is
        offered again -- and until this existed, all of them terminated in a
        decision the operator could not act on.

        **The product's counted quantity is deliberately left alone** (FR-007),
        along with its age and any hand-set stock flag. Receiving history and
        current stock are separate claims. Nothing on a purchase records whether
        its receipt ever moved a count -- one received through the receive
        screen did, one captured with an arrival date did not (031 FR-028) -- so
        subtracting would invent a loss for half of them, and would move a number
        nobody has looked at, which is what ``quantity_updated_at`` exists to
        prevent. The product page's own +/- controls are how a count gets fixed.

        Everything happens in one session (FR-012): the purchase, its attachment
        rows, any photo those attachments were the last reference to, and its
        order's order-level data when this was the order's last line (072).

        Args:
            purchase_id: The purchase to remove.

        Returns:
            A PurchaseDeletion describing what went, or None when there was no
            such purchase. None rather than raising, matching ``get_purchase``
            and ``remove_identifier`` -- the not-found decision is the route's.
        """
        with self._session() as session:
            purchase = session.query(Purchase).filter(
                Purchase.id == purchase_id
            ).first()
            if purchase is None:
                return None

            # Read before the delete: by the time the caller is told, the row is
            # gone, and a deleted ORM instance is not a thing to hand back.
            photo_ids = [attachment.photo_id for attachment in purchase.attachments]
            deletion = PurchaseDeletion(
                purchase_id=purchase.id,
                product_id=purchase.product_id,
                vendor=purchase.vendor,
                order_date=purchase.order_date,
                quantity=purchase.quantity,
                unit_price=purchase.unit_price,
                supplier_order_reference=purchase.supplier_order_reference,
                attachments_deleted=len(photo_ids),
            )

            session.delete(purchase)
            # The attachment rows go with it -- Purchase.attachments is
            # delete-orphan, and product_attachments.purchase_id is ON DELETE
            # CASCADE. Flush so the reference check below sees that.
            session.flush()
            # The order's order-level data goes with its last line (072 D1).
            self._drop_orphaned_order_details(
                session, deletion.vendor, deletion.supplier_order_reference
            )

            # FR-006: the bytes go only when nothing else wants them.
            self._delete_unused_photos(session, photo_ids)

        logger.info(
            f"Deleted purchase {purchase_id} "
            f"({deletion.vendor}, product {deletion.product_id}) "
            f"and {deletion.attachments_deleted} attachment(s)"
        )
        return deletion

    def update_purchase(
        self,
        purchase_id: int,
        vendor: Optional[str] = None,
        vendor_item_id: Optional[str] = None,
        listing_title: Optional[str] = None,
        listing_url: Optional[str] = None,
        order_date: Optional[Any] = None,
        received_date: Optional[Any] = None,
        quantity: Optional[Any] = None,
        unit_price: Optional[Any] = None,
        pack_size: Optional[Any] = None,
        pack_price: Optional[Any] = None,
        order_reference: Optional[str] = None,
        supplier_order_reference: Optional[str] = None,
        order_line_number: Optional[Any] = None,
        notes: Optional[str] = None,
        bundle_label: Optional[str] = None,
    ) -> Optional[Purchase]:
        """Correct a purchase in place (061, issue #192).

        A capture that got something wrong used to leave two fixes: the
        database by hand, or delete and record again -- which loses the order
        line the purchase came from. This keeps the row, and with it the line.

        **Absent is not blank.** ``None`` leaves a field as it is; ``''``
        clears it. The edit form submits every field it shows, so there blank
        means the operator cleared it; the one field it may not show is the
        received date, and leaving it out must not un-receive anything.

        **The product is never touched** -- its count, the count's age and any
        stock flag stay put, for the reason ``delete_purchase`` gives: nothing
        records whether a receipt ever moved a count, so neither a changed
        quantity nor a cleared receipt can say what the count should now be.

        For that reason a received date can only be *changed or cleared* here.
        Setting one on an outstanding purchase would be a receipt that skips
        what receiving does; the Receive screen is the way to do that.

        Changing the vendor or the supplier order number moves the purchase
        between orders -- which is how a purchase recorded by hand is attached
        to the order it belongs to. Moving an order's last purchase away
        removes that order's order-level data (072 D1).

        ``bundle_label`` names one of the order's bundles (072 D2); blank takes
        the purchase out of its bundle. A purchase that keeps a bundle label
        is checked against the order it ends up on, so moving a bundled
        purchase to an order without that bundle is refused.

        Returns:
            The updated Purchase, or None when there is no such purchase --
            matching ``get_purchase`` and ``delete_purchase``.

        Raises:
            ValidationError: A field failed validation. Nothing is written.
        """
        with self._session() as session:
            purchase = session.query(Purchase).filter(Purchase.id == purchase_id).first()
            if purchase is None:
                return None
            # What the line number is checked against below: unchanged, it is
            # not re-litigated, so a row that already shares a number with
            # another can still have its price corrected.
            line_key = (
                purchase.vendor, purchase.supplier_order_reference, purchase.order_line_number
            )

            if vendor is not None:
                vendor_name = _clean(vendor)
                if not vendor_name:
                    raise ValidationError("Vendor is required on a purchase", field='vendor')
                purchase.vendor = vendor_name

            if (supplier_order_reference is not None
                    and _clean(supplier_order_reference) != purchase.supplier_order_reference):
                _refuse_slash_in_order_number(
                    _clean(supplier_order_reference), 'supplier_order_reference'
                )
            for field, value in (
                ('vendor_item_id', vendor_item_id),
                ('listing_title', listing_title),
                ('listing_url', listing_url),
                ('order_reference', order_reference),
                ('supplier_order_reference', supplier_order_reference),
                ('notes', notes),
            ):
                if value is not None:
                    setattr(purchase, field, _clean(value))

            if order_date is not None:
                purchase.order_date = _keep_time_if_same_day(
                    _parse_datetime(order_date, 'order_date'), purchase.order_date
                )
            if received_date is not None:
                received = _parse_datetime(received_date, 'received_date')
                if received is not None and purchase.received_date is None:
                    raise ValidationError(
                        "This purchase is still outstanding -- receive it from "
                        "the Receive screen, which also adds it to the count",
                        field='received_date'
                    )
                purchase.received_date = _keep_time_if_same_day(
                    received, purchase.received_date
                )
            self._validate_receipt_order(purchase.order_date, purchase.received_date)

            if quantity is not None:
                purchase.quantity = self._validate_purchase_quantity(quantity)
            if unit_price is not None:
                purchase.unit_price = self._validate_price(unit_price)

            if pack_size is not None or pack_price is not None:
                purchase.pack_size, purchase.pack_price = self._validate_stated_pack(
                    purchase.pack_size if pack_size is None else pack_size,
                    purchase.pack_price if pack_price is None else pack_price,
                )

            if order_line_number is not None:
                purchase.order_line_number = self._validate_order_line_number(
                    order_line_number
                )

            new_key = (
                purchase.vendor, purchase.supplier_order_reference, purchase.order_line_number
            )
            if (
                new_key != line_key
                and purchase.supplier_order_reference
                and purchase.order_line_number is not None
            ):
                self._refuse_taken_line(session, purchase)

            moved = (purchase.vendor, purchase.supplier_order_reference) != line_key[:2]
            if bundle_label is not None or (moved and purchase.bundle_label):
                purchase.bundle_label = self._check_bundle_label(
                    session, purchase.vendor, purchase.supplier_order_reference,
                    purchase.bundle_label if bundle_label is None else bundle_label,
                )
            if moved:
                self._drop_orphaned_order_details(session, line_key[0], line_key[1])

        logger.info(f"Updated purchase {purchase_id}")
        return self.get_purchase(purchase_id)

    def _refuse_taken_line(self, session, purchase: Purchase) -> None:
        """Refuse a purchase claiming a line of its order another purchase holds.

        A re-capture pairs lines by this number (024): two purchases claiming
        one line would have it write to the wrong row. Shared by
        :meth:`update_purchase` and :meth:`record_purchase`.
        """
        if not purchase.supplier_order_reference or purchase.order_line_number is None:
            return
        taken = session.query(Purchase.id).filter(
            Purchase.id != purchase.id,
            Purchase.vendor == purchase.vendor,
            Purchase.supplier_order_reference == purchase.supplier_order_reference,
            Purchase.order_line_number == purchase.order_line_number,
        ).first()
        if taken is not None:
            raise ValidationError(
                f"Line {purchase.order_line_number} of {purchase.vendor} order "
                f"{purchase.supplier_order_reference} is already another purchase",
                field='order_line_number'
            )

    def update_order(
        self,
        vendor_name: str,
        order_number: str,
        new_order_number: Any,
        order_date: Any = KEEP,
        order_reference: Any = KEEP,
        details: Any = None,
    ) -> int:
        """Correct an order's number, date and customer reference (061).

        An order is not stored -- it is the purchases carrying one vendor and
        order number -- so this is those three fields written onto every one
        of them, in one session: all of its lines change, or none do.

        **Never a merge.** A new number another order from the same vendor
        already uses is refused: two orders' line numbers can collide, and a
        mistyped number is not fixed by folding one order into another. A
        single purchase can still be moved with :meth:`update_purchase`.

        The order's order-level data (072 D1) is renamed with it in the same
        session, and ``details`` edits it.

        Args:
            vendor_name: The order's vendor, as stored on its purchases.
            order_number: Its number now.
            new_order_number: Its number after the edit. Required.
            order_date: The date ordered; blank clears it on every line.
                :data:`KEEP`, the default, leaves every line's date alone.
            order_reference: The customer's reference; blank clears it.
                :data:`KEEP`, the default, leaves every line's alone.
            details: Optional order-level data (see
                :meth:`_validate_order_details`). Keys given are written, keys
                absent are left alone; ``bundles``, when given, is the order's
                complete set, and removing one that lines still carry is
                refused. Every value null and no bundles removes the data.

        Returns:
            How many lines were updated; 0 when the order has none.

        Raises:
            ValidationError: No number, a number already in use, an unreadable
                date, a date after one of the lines arrived, bad order-level
                data, or removing a bundle that lines still carry.
        """
        current = (order_number or '').strip()
        new_number = _clean(new_order_number)
        if not new_number:
            raise ValidationError("An order needs an order number", field='order_number')
        if new_number != current:
            _refuse_slash_in_order_number(new_number, 'order_number')
        keep_date = order_date is KEEP
        keep_reference = order_reference is KEEP
        ordered = None if keep_date else _parse_datetime(order_date, 'order_date')
        reference = None if keep_reference else _clean(order_reference)
        validated_details = self._validate_order_details(details)

        with self._session() as session:
            lines = session.query(Purchase).filter(
                Purchase.vendor == vendor_name,
                Purchase.supplier_order_reference == current,
            ).all()
            if not current or not lines:
                return 0

            if new_number != current and session.query(Purchase.id).filter(
                Purchase.vendor == vendor_name,
                Purchase.supplier_order_reference == new_number,
            ).first() is not None:
                raise ValidationError(
                    f"{vendor_name} order {new_number} already exists -- "
                    f"orders are not merged here",
                    field='order_number'
                )

            for purchase in lines:
                if not keep_date:
                    line_date = _keep_time_if_same_day(ordered, purchase.order_date)
                    self._validate_receipt_order(line_date, purchase.received_date)
                    purchase.order_date = line_date
                if not keep_reference:
                    purchase.order_reference = reference
                purchase.supplier_order_reference = new_number

            if new_number != current:
                self._rename_order_details(session, vendor_name, current, new_number)
            self._write_order_details(
                session, vendor_name, new_number, validated_details, replace=True
            )

        logger.info(
            f"Updated {len(lines)} line(s) of {vendor_name} order {current}"
            + (f", now {new_number}" if new_number != current else '')
        )
        return len(lines)

    def _rename_order_details(
        self, session, vendor_name: str, old_number: str, new_number: str
    ) -> None:
        """Move an order's order-level data to its new number (072 D1).

        Called once the order's lines carry the new number. Any row already
        under the new number belongs to an order with no lines -- every caller
        has just checked, or just moved those lines itself -- so it is an
        orphan and gives way.
        """
        stale = session.query(OrderDetails).filter(
            OrderDetails.vendor == vendor_name,
            OrderDetails.order_number == new_number,
        ).first()
        if stale is not None:
            session.delete(stale)
            session.flush()
        row = session.query(OrderDetails).filter(
            OrderDetails.vendor == vendor_name,
            OrderDetails.order_number == old_number,
        ).first()
        if row is not None:
            row.order_number = new_number
        session.flush()

    # -- Orders over the API (072) -----------------------------------------
    #
    # An order is still derived: the purchases sharing a vendor and a supplier
    # order number. What 072 adds is writing a whole order in one call, the
    # optional order-level row (D1) and bundles (D2), and reading an order back
    # as one shape. Every line is validated with the same helpers the web form
    # uses, and each write is one session: all of it happens or none does.

    def _validate_order_details(self, details: Any) -> Dict[str, Any]:
        """Order-level data, checked before any session opens (072 FR-016).

        Only the keys given are returned, so a caller can tell "leave alone"
        (absent) from "clear" (``None``).

        Args:
            details: ``{total, shipping, tax, fees, notes, bundles: [{label,
                price}]}``, any subset, or None.

        Returns:
            The validated subset: money as Decimal, notes cleaned, bundles as
            ``[{'label': str, 'price': Optional[Decimal]}]``.

        Raises:
            ValidationError: An unknown key, a bad amount (naming its field),
                or a bundle with a blank, over-long or repeated label.
        """
        if details is None:
            return {}
        if not isinstance(details, dict):
            raise ValidationError("Order details must be an object", field='details')
        _refuse_unknown_keys(details, ORDER_DETAIL_FIELDS, 'order detail')

        validated: Dict[str, Any] = {}
        for name in ORDER_DETAIL_MONEY_FIELDS:
            if name in details:
                validated[name] = self._validate_price(details[name], field=name)
        if 'notes' in details:
            validated['notes'] = _clean(details['notes'])

        if 'bundles' in details:
            bundles = details['bundles'] if details['bundles'] is not None else []
            if not isinstance(bundles, list):
                raise ValidationError("Bundles must be a list", field='bundles')
            seen: Set[str] = set()
            validated['bundles'] = []
            for index, bundle in enumerate(bundles):
                where = f'bundles[{index}]'
                if not isinstance(bundle, dict):
                    raise ValidationError(
                        f"Bundle {index + 1} must be an object with a label and a price",
                        field=where
                    )
                _refuse_unknown_keys(bundle, ORDER_BUNDLE_FIELDS, 'bundle', prefix=f'{where}.')
                label = self._validate_bundle_label(bundle.get('label'), field=f'{where}.label')
                if label is None:
                    raise ValidationError(f"Bundle {index + 1} needs a label", field=f'{where}.label')
                if _fold(label) in seen:
                    raise ValidationError(
                        f"The bundle label {label!r} is used twice on this order",
                        field=f'{where}.label'
                    )
                seen.add(_fold(label))
                validated['bundles'].append({
                    'label': label,
                    'price': self._validate_price(bundle.get('price'), field=f'{where}.price'),
                })
        return validated

    def _validate_bundle_label(self, label: Any, field: str = 'bundle_label') -> Optional[str]:
        """A bundle label: text up to the column width. Blank means none."""
        if label is not None and not isinstance(label, str):
            raise ValidationError("A bundle label must be text", field=field)
        cleaned = _clean(label)
        if cleaned is not None and len(cleaned) > MAX_BUNDLE_LABEL_LENGTH:
            raise ValidationError(
                f"A bundle label is at most {MAX_BUNDLE_LABEL_LENGTH} characters",
                field=field, value=cleaned[:100]
            )
        return cleaned

    def _write_order_details(
        self,
        session,
        vendor: str,
        number: str,
        details: Dict[str, Any],
        replace: bool,
    ) -> Optional[OrderDetails]:
        """Write validated order-level data onto an order, inside a session.

        Creates the row when there is data and none exists (D1). Only the keys
        in ``details`` are written. A row left with nothing in it -- every
        value null and no bundles -- is deleted, so "no order-level data" is
        always "no row".

        Args:
            session: The open session.
            vendor: The order's vendor, as stored on its purchases.
            number: The order's number.
            details: What :meth:`_validate_order_details` returned.
            replace: Whether ``bundles``, when given, is the order's complete
                set (an order edit) or bundles to add (adding lines). Either
                way a given label that exists has its price updated. Removing
                a bundle that lines still carry is refused.

        Returns:
            The row, or None when the order has no order-level data.

        Raises:
            ValidationError: A bundle to remove still has lines.
        """
        row = session.query(OrderDetails).filter(
            OrderDetails.vendor == vendor,
            OrderDetails.order_number == number,
        ).first()
        if not details:
            return row
        if row is None:
            row = OrderDetails(vendor=vendor, order_number=number)
            session.add(row)

        for name in ORDER_DETAIL_MONEY_FIELDS + ('notes',):
            if name in details:
                setattr(row, name, details[name])

        if 'bundles' in details:
            existing = {_fold(bundle.label): bundle for bundle in row.bundles}
            given = {_fold(bundle['label']): bundle for bundle in details['bundles']}
            if replace:
                for key, bundle in existing.items():
                    if key in given:
                        continue
                    in_use = session.query(Purchase.id).filter(
                        Purchase.vendor == vendor,
                        Purchase.supplier_order_reference == number,
                        Purchase.bundle_label == bundle.label,
                    ).first()
                    if in_use is not None:
                        raise ValidationError(
                            f"Bundle {bundle.label!r} still has lines on {vendor} order "
                            f"{number} -- take them out of it first",
                            field='bundles'
                        )
                    row.bundles.remove(bundle)
            for key, bundle in given.items():
                if key in existing:
                    # The stored label keeps its spelling: purchases carry it.
                    existing[key].price = bundle['price']
                else:
                    row.bundles.append(OrderBundle(label=bundle['label'], price=bundle['price']))

        if all(getattr(row, name) is None for name in ORDER_DETAIL_MONEY_FIELDS + ('notes',)) \
                and not row.bundles:
            if row.id is not None:
                session.delete(row)
            else:
                session.expunge(row)
            return None
        session.flush()
        return row

    def _drop_orphaned_order_details(self, session, vendor: Optional[str], number: Optional[str]) -> None:
        """Delete an order's details once no purchase carries the order (D1).

        Called in the same session as the delete or move that may have taken
        the order's last line, so order-level data never outlives its order.
        """
        if not vendor or not number:
            return
        session.flush()
        if session.query(Purchase.id).filter(
            Purchase.vendor == vendor,
            Purchase.supplier_order_reference == number,
        ).first() is not None:
            return
        row = session.query(OrderDetails).filter(
            OrderDetails.vendor == vendor,
            OrderDetails.order_number == number,
        ).first()
        if row is not None:
            logger.info(f"Removing order-level data of {vendor} order {number}: it has no lines")
            session.delete(row)

    def _check_bundle_label(
        self, session, vendor: str, number: Optional[str], label: Any
    ) -> Optional[str]:
        """The bundle a line names, as its order stores it (D2).

        Returns:
            The bundle's stored label, or None when ``label`` is blank.

        Raises:
            ValidationError: The purchase is on no order, or its order has no
                bundle by that name.
        """
        label = self._validate_bundle_label(label)
        if label is None:
            return None
        if not number:
            raise ValidationError(
                "A bundle label needs the purchase to be on an order", field='bundle_label'
            )
        row = session.query(OrderDetails).filter(
            OrderDetails.vendor == vendor,
            OrderDetails.order_number == number,
        ).first()
        for bundle in (row.bundles if row is not None else []):
            if _fold(bundle.label) == _fold(label):
                return bundle.label
        raise ValidationError(
            f"{vendor} order {number} has no bundle {label!r}", field='bundle_label'
        )

    def record_order(
        self,
        vendor: Any,
        order_number: Any,
        order_date: Any = None,
        order_reference: Any = None,
        lines: Any = None,
        details: Any = None,
    ) -> Dict[str, Any]:
        """Record a whole order in one transaction (072 FR-010 to FR-016).

        Every line is validated -- with the same helpers recording a single
        purchase with a pack uses -- before anything is written, and the
        products, purchases and order-level data are written in one session.
        A refusal anywhere writes nothing, inline products included.

        Args:
            vendor: Who it came from.
            order_number: The supplier's order number. An order of this vendor
                with this number must not already exist.
            order_date: When it was ordered.
            order_reference: The customer's own reference, if any.
            lines: One dict per line, keys from ``ORDER_LINE_FIELDS``: exactly
                one of ``product`` (an internal code string or a product id
                int) or ``new_product`` (``create_product`` keyword arguments);
                ``quantity`` and ``unit_price``, or ``packs``, ``pack_size``
                and ``pack_price``; optionally ``line_number`` (default: its
                position, from 1), ``bundle_label``, ``vendor_item_id``,
                ``listing_title``, ``listing_url``, ``notes``.
            details: Optional order-level data, see
                :meth:`_validate_order_details`. Each bundle given must be
                named by at least one line.

        Returns:
            The order as :meth:`get_order` returns it.

        Raises:
            ValidationError: Anything refused. A line's refusal reads
                ``"Line N: <the form's message>"`` with field
                ``lines[i].<field>`` (R5).
        """
        vendor_name, number = self._order_key(vendor, order_number)
        _refuse_slash_in_order_number(number, 'order_number')
        ordered = _parse_datetime(order_date, 'order_date')
        reference = _clean(order_reference)
        validated_details = self._validate_order_details(details)
        prepared = self._prepare_order_lines(
            lines, vendor_name, number, ordered, reference, first_default=1
        )
        self._check_lines_bundles(prepared, validated_details.get('bundles', []), vendor_name, number)

        with self._session() as session:
            existing = session.query(func.count(Purchase.id)).filter(
                Purchase.vendor == vendor_name,
                Purchase.supplier_order_reference == number,
            ).scalar()
            if existing:
                raise ValidationError(
                    f"{vendor_name} order {number} already exists, with {existing} "
                    f"line(s) -- add lines to it instead",
                    field='order_number'
                )
            self._check_line_numbers(prepared, set(), vendor_name, number)
            # Order-level data left at this key by an order that no longer has
            # lines (a renamed McMaster order, say) is not this order's.
            self._drop_orphaned_order_details(session, vendor_name, number)
            session.flush()
            self._write_order_details(session, vendor_name, number, validated_details, replace=True)
            self._write_order_lines(session, prepared, vendor_name, number)
            self._check_bundles_used(session, validated_details, vendor_name, number)

        logger.info(f"Recorded {vendor_name} order {number}: {len(prepared)} line(s)")
        return self.get_order(vendor_name, number)

    def add_order_lines(
        self,
        vendor: Any,
        order_number: Any,
        lines: Any,
        details: Any = None,
    ) -> Dict[str, Any]:
        """Add lines to an order that already has some (072 FR-015).

        The same rules as :meth:`record_order`. The new lines take the order's
        date and customer reference. A line number already on the order is
        refused; omitted ones continue after the order's highest.

        Args:
            vendor: The order's vendor, as stored on its purchases.
            order_number: The order's number.
            lines: As for :meth:`record_order`.
            details: Optional order-level data to merge in: fields given are
                written, bundles given are added (or have their price
                updated). Each bundle given must be named by a line of the
                order once the lines are added.

        Returns:
            The order as :meth:`get_order` returns it.

        Raises:
            ItemNotFoundError: The order has no lines.
            ValidationError: Anything refused, as :meth:`record_order`.
        """
        vendor_name, number = self._order_key(vendor, order_number)
        current = self.find_order_lines_for(vendor_name, number)
        if not current:
            raise ItemNotFoundError(f"No {vendor_name} order {number}", item_id=number)
        dated = [p.order_date for p in current if p.order_date is not None]
        ordered = min(dated) if dated else None
        reference = next((p.order_reference for p in current if p.order_reference), None)
        highest = max((p.order_line_number or 0 for p in current), default=0)

        validated_details = self._validate_order_details(details)
        prepared = self._prepare_order_lines(
            lines, vendor_name, number, ordered, reference, first_default=highest + 1
        )

        with self._session() as session:
            taken = {
                row.order_line_number for row in session.query(Purchase.order_line_number).filter(
                    Purchase.vendor == vendor_name,
                    Purchase.supplier_order_reference == number,
                    Purchase.order_line_number.isnot(None),
                )
            }
            self._check_line_numbers(prepared, taken, vendor_name, number)
            self._write_order_details(session, vendor_name, number, validated_details, replace=False)
            self._write_order_lines(session, prepared, vendor_name, number)
            self._check_bundles_used(session, validated_details, vendor_name, number)

        logger.info(f"Added {len(prepared)} line(s) to {vendor_name} order {number}")
        return self.get_order(vendor_name, number)

    def _order_key(self, vendor: Any, order_number: Any) -> Tuple[str, str]:
        """An order's vendor and number, both required."""
        vendor_name = _clean(vendor)
        if not vendor_name:
            raise ValidationError("Vendor is required on a purchase", field='vendor')
        number = _clean(order_number)
        if not number:
            raise ValidationError("An order needs an order number", field='order_number')
        return vendor_name, number

    def _prepare_order_lines(
        self,
        lines: Any,
        vendor: str,
        number: str,
        ordered: Optional[datetime],
        reference: Optional[str],
        first_default: int,
    ) -> List[Dict[str, Any]]:
        """Validate every line of an order before any session opens (R3, R5).

        Returns:
            Per line: ``index``, ``product`` (the reference, or None),
            ``new_product`` (validated create_product values, or None),
            ``columns`` (for ``Purchase``), ``line_number`` and
            ``bundle_label`` (as given; checked against the order later).
        """
        if not isinstance(lines, list) or not lines:
            raise ValidationError("An order needs at least one line", field='lines')

        prepared = []
        for index, line in enumerate(lines):
            try:
                prepared.append(self._prepare_order_line(
                    index, line, vendor, number, ordered, reference, first_default + index
                ))
            except ValidationError as refusal:
                raise _line_refusal(index, refusal)
        return prepared

    def _prepare_order_line(
        self,
        index: int,
        line: Any,
        vendor: str,
        number: str,
        ordered: Optional[datetime],
        reference: Optional[str],
        default_number: int,
    ) -> Dict[str, Any]:
        """One line of :meth:`_prepare_order_lines`; refusals are unprefixed."""
        if not isinstance(line, dict):
            raise ValidationError("A line must be an object")
        _refuse_unknown_keys(line, ORDER_LINE_FIELDS, 'line')

        has_product = line.get('product') is not None
        has_new = line.get('new_product') is not None
        if has_product == has_new:
            raise ValidationError("Give exactly one of product or new_product", field='product')

        new_product = None
        if has_new:
            spec = line['new_product']
            if not isinstance(spec, dict):
                raise ValidationError("new_product must be an object", field='new_product')
            try:
                _refuse_unknown_keys(spec, PRODUCT_FIELDS, 'product')
                if 'description' not in spec:
                    raise ValidationError("Description is required", field='description')
                new_product = self._validated_product(**spec)
            except ValidationError as refusal:
                raise ValidationError(
                    refusal.message,
                    field=f'new_product.{refusal.field}' if refusal.field else 'new_product',
                    value=refusal.value,
                )
        else:
            reference_value = line['product']
            if isinstance(reference_value, bool) or not isinstance(reference_value, (int, str)):
                raise ValidationError(
                    "A product is an internal code (text) or a product ID (whole number)",
                    field='product'
                )

        if line.get('packs') not in (None, ''):
            try:
                self._validate_purchase_quantity(line['packs'])
            except ValidationError as refusal:
                raise ValidationError(refusal.message, field='packs')
        columns = self._purchase_columns(
            vendor=vendor,
            vendor_item_id=line.get('vendor_item_id'),
            listing_title=line.get('listing_title'),
            listing_url=line.get('listing_url'),
            order_date=ordered,
            order_reference=reference,
            supplier_order_reference=number,
            notes=line.get('notes'),
            **self._pack_columns(
                line.get('packs'), line.get('pack_size'), line.get('pack_price'),
                line.get('quantity'), line.get('unit_price'),
            ),
        )

        try:
            line_number = self._validate_order_line_number(line.get('line_number'))
        except ValidationError as refusal:
            raise ValidationError(refusal.message, field='line_number')

        return {
            'index': index,
            'product': None if has_new else line['product'],
            'new_product': new_product,
            'columns': columns,
            'line_number': line_number if line_number is not None else default_number,
            'bundle_label': self._validate_bundle_label(line.get('bundle_label')),
        }

    def _check_line_numbers(
        self, prepared: List[Dict[str, Any]], taken: Set[int], vendor: str, number: str
    ) -> None:
        """Line numbers unique within the order, the update form's message."""
        used = set(taken)
        for line in prepared:
            if line['line_number'] in used:
                raise _line_refusal(line['index'], ValidationError(
                    f"Line {line['line_number']} of {vendor} order {number} is already "
                    f"another purchase",
                    field='line_number'
                ))
            used.add(line['line_number'])

    def _check_lines_bundles(
        self, prepared: List[Dict[str, Any]], bundles: List[Dict[str, Any]],
        vendor: str, number: str,
    ) -> None:
        """For a new order: every line's bundle is one the order declares."""
        declared = {_fold(bundle['label']): bundle['label'] for bundle in bundles}
        for line in prepared:
            label = line['bundle_label']
            if label is None:
                continue
            if _fold(label) not in declared:
                raise _line_refusal(line['index'], ValidationError(
                    f"{vendor} order {number} has no bundle {label!r}", field='bundle_label'
                ))
            line['bundle_label'] = declared[_fold(label)]

    def _check_bundles_used(
        self, session, details: Dict[str, Any], vendor: str, number: str
    ) -> None:
        """Each bundle given with order lines is named by a line of the order."""
        bundles = details.get('bundles', [])
        if not bundles:
            return
        labels = {
            _fold(row.bundle_label) for row in session.query(Purchase.bundle_label).filter(
                Purchase.vendor == vendor,
                Purchase.supplier_order_reference == number,
                Purchase.bundle_label.isnot(None),
            )
        }
        for index, bundle in enumerate(bundles):
            if _fold(bundle['label']) not in labels:
                raise ValidationError(
                    f"Bundle {bundle['label']!r} has no lines in it", field=f'bundles[{index}].label'
                )

    def _write_order_lines(
        self, session, prepared: List[Dict[str, Any]], vendor: str, number: str
    ) -> None:
        """Resolve every product, then insert inline products and the purchases.

        Products named by code or id are all looked up before anything is
        added, so an unknown one refuses the order with nothing written even
        to the session.
        """
        resolved: Dict[int, Product] = {}
        for line in prepared:
            if line['product'] is not None:
                try:
                    resolved[line['index']] = self._order_line_product(session, line['product'])
                except ValidationError as refusal:
                    raise _line_refusal(line['index'], refusal)

        for line in prepared:
            try:
                if line['new_product'] is not None:
                    product = self._insert_product(session, line['new_product'])
                else:
                    product = resolved[line['index']]
                bundle_label = line['bundle_label']
                if bundle_label is not None:
                    bundle_label = self._check_bundle_label(session, vendor, number, bundle_label)
            except ValidationError as refusal:
                field = refusal.field
                if line['new_product'] is not None and field != 'bundle_label':
                    field = f'new_product.{field}' if field else 'new_product'

                raise _line_refusal(line['index'], refusal, field=field)
            session.add(Purchase(
                product_id=product.id,
                order_line_number=line['line_number'],
                bundle_label=bundle_label,
                **line['columns'],
            ))
        session.flush()

    def _order_line_product(self, session, reference: Any) -> Product:
        """The product an order line names: an internal code or a product id."""
        if isinstance(reference, int):
            product = session.query(Product).filter(Product.id == reference).first()
            if product is None:
                raise ValidationError(f"Product {reference} not found", field='product')
            return product
        normalized = str(reference).strip().upper()
        identifier = session.query(ProductIdentifier).filter(
            ProductIdentifier.value == normalized,
            ProductIdentifier.id_type == IdentifierType.INTERNAL.value,
        ).first()
        if identifier is None:
            raise ValidationError(f"No product carries the code {reference}", field='product')
        return session.query(Product).filter(Product.id == identifier.product_id).one()

    def get_order_details(self, vendor: Any, order_number: Any) -> Optional[Dict[str, Any]]:
        """An order's order-level data alone, for the order page (072 FR-065).

        The ``details`` of :meth:`get_order`, without loading the lines again
        -- the page already has them.

        Returns:
            ``{total, shipping, tax, fees, notes, bundles: [{label, price}]}``,
            or None when the order has no order-level data.
        """
        vendor_name = _clean(vendor) or ''
        number = _clean(order_number) or ''
        if not (vendor_name and number):
            return None
        with self._session() as session:
            row = session.query(OrderDetails).options(
                selectinload(OrderDetails.bundles)
            ).filter(
                OrderDetails.vendor == vendor_name,
                OrderDetails.order_number == number,
            ).first()
            return _order_details_dict(row)

    def get_order(self, vendor: Any, order_number: Any) -> Dict[str, Any]:
        """One order with its order-level data and every line (072 FR-031).

        Returns:
            An OrderDetail dict (data-model.md); money is Decimal and dates are
            datetime, for the caller to render::

                {vendor, order_number, order_date, order_reference,
                 line_count, outstanding_count, status: 'open'|'complete',
                 details: None | {total, shipping, tax, fees, notes,
                                  bundles: [{label, price}]},
                 lines: [OrderLine, ...]}   # by line number, then id

            ``order_date`` is the earliest line's; ``order_reference`` the
            first line's that has one. OrderLine is :func:`purchase_line`.

        Raises:
            ItemNotFoundError: No purchase carries this vendor and number.
        """
        vendor_name = _clean(vendor) or ''
        number = _clean(order_number) or ''
        with self._session() as session:
            purchases = []
            if vendor_name and number:
                purchases = (
                    session.query(Purchase)
                    .options(selectinload(Purchase.product).selectinload(Product.identifiers))
                    .filter(
                        Purchase.vendor == vendor_name,
                        Purchase.supplier_order_reference == number,
                    )
                    .all()
                )
            if not purchases:
                raise ItemNotFoundError(f"No {vendor_name} order {number}", item_id=number)

            counts = self._attachment_counts(session, [p.id for p in purchases])
            purchases.sort(key=lambda p: (
                p.order_line_number is None, p.order_line_number or 0, p.id
            ))
            row = session.query(OrderDetails).options(
                selectinload(OrderDetails.bundles)
            ).filter(
                OrderDetails.vendor == vendor_name,
                OrderDetails.order_number == number,
            ).first()

            dated = [p.order_date for p in purchases if p.order_date is not None]
            outstanding = sum(1 for p in purchases if p.received_date is None)
            return {
                'vendor': purchases[0].vendor,
                'order_number': number,
                'order_date': min(dated) if dated else None,
                'order_reference': next(
                    (p.order_reference for p in purchases if p.order_reference), None
                ),
                'line_count': len(purchases),
                'outstanding_count': outstanding,
                'status': 'open' if outstanding else 'complete',
                'details': _order_details_dict(row),
                'lines': [purchase_line(p, counts.get(p.id, 0)) for p in purchases],
            }

    def list_orders(
        self, status: Optional[str] = None, vendor: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Orders, most recent first, as the orders list shows them (072 FR-030).

        Args:
            status: ``'open'`` (anything outstanding), ``'complete'``, or None
                for both.
            vendor: Only this vendor's orders (case-insensitive), or None.

        Returns:
            OrderSummary dicts: ``{vendor, order_number, order_date,
            line_count, outstanding_count, status}``.

        Raises:
            ValidationError: An unknown status.
        """
        wanted = _clean(status)
        if wanted is not None and wanted not in ('open', 'complete'):
            raise ValidationError(
                f"Status must be open or complete: {status!r}", field='status'
            )
        vendor_name = _clean(vendor)
        summaries = []
        for order in self.find_captured_orders():
            state = 'complete' if order.is_complete else 'open'
            if wanted is not None and state != wanted:
                continue
            if vendor_name is not None and _fold(order.vendor) != _fold(vendor_name):
                continue
            summaries.append({
                'vendor': order.vendor,
                'order_number': order.order_number,
                'order_date': order.order_date,
                'line_count': order.line_count,
                'outstanding_count': order.outstanding_count,
                'status': state,
            })
        return summaries

    def get_purchase_lines(self, purchase_ids: Iterable[int]) -> List[Dict[str, Any]]:
        """Purchases as OrderLine dicts, in the order the ids were given.

        For the API's purchase reads (one purchase, a product's history,
        outstanding purchases), so a purchase reads the same everywhere an
        order line does. Ids with no purchase are left out.
        """
        ids = [int(pid) for pid in purchase_ids]
        if not ids:
            return []
        with self._session() as session:
            purchases = {
                p.id: p for p in session.query(Purchase)
                .options(selectinload(Purchase.product).selectinload(Product.identifiers))
                .filter(Purchase.id.in_(ids))
            }
            counts = self._attachment_counts(session, list(purchases))
            return [
                purchase_line(purchases[pid], counts.get(pid, 0))
                for pid in ids if pid in purchases
            ]

    def _attachment_counts(self, session, purchase_ids: List[int]) -> Dict[int, int]:
        """How many attachments each purchase has."""
        if not purchase_ids:
            return {}
        return {
            purchase_id: int(count)
            for purchase_id, count in session.query(
                ProductAttachment.purchase_id, func.count(ProductAttachment.id)
            ).filter(
                ProductAttachment.purchase_id.in_(purchase_ids)
            ).group_by(ProductAttachment.purchase_id)
        }

    def receive_order(
        self,
        vendor_name: Any,
        order_number: Any,
        lines: Any = None,
        received_date: Any = None,
    ) -> Dict[str, Any]:
        """Receive an order, or chosen lines of it, with per-line options (072 D3).

        One transaction: every line is received, counted and moved, or none
        is. See :meth:`_receive_lines` for the options and their order.

        Args:
            vendor_name: The order's vendor, as stored on its purchases.
            order_number: The order's number.
            lines: Receipt line dicts (``RECEIVE_LINE_FIELDS``): ``purchase_id``
                and optionally ``quantity``, ``count``, ``location``,
                ``sub_location``, ``notes``. None receives every line of the
                order, as ordered.
            received_date: When it arrived. Blank means now.

        Returns:
            A ReceiveResult dict, see :meth:`_receive_lines`.

        Raises:
            ItemNotFoundError: ``lines`` is None and the order has no lines.
            ValidationError: Anything refused; nothing is written. A line's
                refusal reads ``"Line N: ..."`` with field ``lines[i].<field>``.
        """
        vendor = _clean(vendor_name) or ''
        number = _clean(order_number) or ''
        if lines is None:
            current = self.find_order_lines_for(vendor, number)
            if not current:
                raise ItemNotFoundError(f"No {vendor} order {number}", item_id=number)
            lines = [{'purchase_id': p.id} for p in current]
        return self._receive_result(
            self._receive_lines(lines, received_date, order=(vendor, number), addressed=True)
        )

    def receive_purchase_lines(self, lines: Any, received_date: Any = None) -> Dict[str, Any]:
        """Receive purchases from any orders, or none, with per-line options (072 FR-025).

        :meth:`receive_order` without the one-order restriction: the
        Outstanding Products workflow with counts and locations.

        Args:
            lines: Receipt line dicts, as for :meth:`receive_order`.
            received_date: When they arrived. Blank means now.

        Returns:
            A ReceiveResult dict, see :meth:`_receive_lines`.

        Raises:
            ValidationError: Anything refused; nothing is written.
        """
        return self._receive_result(
            self._receive_lines(lines, received_date, addressed=True)
        )

    def _receive_result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """A receipt's result with its products loaded after the commit."""
        result['products'] = [
            product for product in (self.get_product(pid) for pid in result.pop('product_ids'))
            if product is not None
        ]
        return result

    def _validate_stated_pack(
        self, pack_size: Any, pack_price: Any
    ) -> Tuple[Optional[int], Optional[Decimal]]:
        """A pack the operator typed: both blank, or two or more with a price.

        Stricter than :func:`_pack_fields`, which quietly drops a pack it cannot
        use. Here the operator is correcting the record and asked for exactly
        what they typed, so half a pack is a question to put back to them.
        """
        no_size = pack_size is None or str(pack_size).strip() == ''
        price = self._validate_price(pack_price)
        if no_size and price is None:
            return None, None
        size = self._validate_pack_size(pack_size)
        if size < 2:
            raise ValidationError(
                "A pack of one is no pack -- leave both pack fields blank",
                field='pack_size'
            )
        if price is None:
            raise ValidationError(
                "A pack needs what was paid for it, or leave both pack fields blank",
                field='pack_price'
            )
        return size, price

    def _validate_order_line_number(self, value: Any) -> Optional[int]:
        """Which line of the order: a whole number from 1, or blank."""
        if value is None or str(value).strip() == '':
            return None
        try:
            line = int(str(value).strip())
        except (TypeError, ValueError):
            line = 0
        if line < 1:
            raise ValidationError(
                f"The order line must be a whole number from 1: {value!r}",
                field='order_line_number'
            )
        return line

    def _validate_purchase_quantity(self, quantity: Any) -> Optional[int]:
        """A purchase of zero is not a purchase"""
        if quantity is None or quantity == '':
            return None

        try:
            value = whole_number(quantity)
        except (TypeError, ValueError):
            raise ValidationError(
                f"Purchase quantity must be a whole number: {quantity!r}", field='quantity'
            )

        if value <= 0:
            raise ValidationError("Purchase quantity must be greater than zero", field='quantity')
        return value

    def _validate_price(self, price: Any, field: str = 'unit_price') -> Optional[Decimal]:
        """Constitution III: a price is a Decimal, and it is never built from a float

        Args:
            price: The value to check.
            field: The field a refusal names. Every money value goes through
                here -- order totals and bundle prices too (072) -- so the
                refusal says which one it was.
        """
        if price is None or price == '':
            return None

        if isinstance(price, float):
            raise ValidationError(
                "A price must not be a float -- pass a Decimal or a string",
                field=field, value=repr(price)
            )

        try:
            value = Decimal(str(price).strip())
        except (InvalidOperation, ValueError):
            raise ValidationError(f"Not a price: {price!r}", field=field)

        if not value.is_finite():
            raise ValidationError(f"Not a price: {price!r}", field=field)

        if value < 0:
            raise ValidationError("A price cannot be negative", field=field)

        # Rounded here rather than by the Numeric(10, 2) column, which does it
        # silently. See app/models.py:price_to_cents. PR #116 review.
        return price_to_cents(value)

    def _validate_receipt_order(
        self, order_date: Optional[datetime], received_date: Optional[datetime]
    ) -> None:
        """Nothing arrives before it is ordered"""
        if order_date is not None and received_date is not None and received_date < order_date:
            raise ValidationError(
                "A purchase cannot be received before it was ordered",
                field='received_date'
            )

    def _resolve_arrival_date(
        self, arrived_date: Any, stated: Optional[datetime], fallback: datetime,
    ) -> datetime:
        """When a backfilled order arrived (031 FR-026).

        Blank falls back to the **order's own date**, which is the best answer
        available and is the whole point: a delivery from 2023 recorded as
        arriving today would be wrong in exactly the way backfilling exists to
        avoid. Where the vendor gave no date at all, the fallback is now, and
        the purchase's ``order_date`` and ``received_date`` then agree rather
        than differing by a microsecond -- which is the least wrong answer
        available rather than a good one.

        Args:
            arrived_date: What the operator typed, possibly blank.
            stated: The order's own date **as the vendor gave it**, so ``None``
                where they gave none. That None is the point: it is the
                validation floor, and there is no floor under an order nobody
                can date. Substituting now() here refused a real 2023 arrival
                date on an undated order -- the exact case backfilling exists
                for -- because the floor was today. Found in review of PR #128.
            fallback: What to use when nothing was typed. Never None.

        Validated against the same rule receiving uses, so the two screens
        cannot disagree about whether a date is allowed.

        Raises:
            ValidationError: Unreadable, or earlier than a date the order
                actually states. Called before the write session opens, so a
                refusal leaves nothing.
        """
        arrived = _parse_datetime(arrived_date, 'arrived_date') or fallback
        self._validate_receipt_order(stated, arrived)
        return arrived


    # -- DigiKey orders ----------------------------------------------------
    #
    # An order is not stored. It *is* the purchases carrying its sales order
    # number, the way the reorder list is derived rather than kept. What lives
    # here is the pair the capture flow needs: a read that decides and writes
    # nothing, and a write that does the whole order or none of it.

    def _pack_size_for_line(self, line, decision) -> int:
        """How many items are in one of what the vendor sold, for this line (046).

        **What the operator submitted, and nothing else.** The review renders
        the field pre-filled -- with the line's suggestion where it has one --
        so the submitted value is already the operator's answer to it, whether
        they accepted it, changed it, or cleared it.

        That is why a blank is 1 and not the suggestion: **clearing the field
        is how you say "this is not a pack"**, and falling back to the
        suggestion there would put it straight back with no way to refuse it
        (FR-021). A blank is a value, not an error.

        The absent case -- a form posted without the field at all -- reads the
        same way, which is correct for the only caller that can produce it: a
        vendor whose review does not offer the column and whose lines are
        therefore never packs.

        Raises:
            ValidationError: The entry is not a whole number of at least 1.
                **Never coerced to 1** (FR-011): silently treating "0" or "1.5"
                as no-pack records the wrong quantity on a line the operator
                plainly meant to convert, which is the defect this feature
                exists to fix.
        """
        entered = decision.get('pack_size')
        if entered in (None, ''):
            return 1

        try:
            size = int(str(entered).strip())
        except (TypeError, ValueError):
            size = 0

        if size < 1:
            raise ValidationError(
                f"The pack size must be a whole number of items, one or more: "
                f"{entered!r}",
                field=f'pack_size[{line.form_key}]',
            )
        return size

    def _rendered_pack_size(self, line) -> int:
        """The pack size the review drew for this line before anyone typed.

        **Must stay pure** -- no clock, no request state, no database read. The
        override detection below reconstructs what the server rendered by
        calling this again at confirmation, so a value that varied between the
        two would misclassify an override as an untouched field
        (``contracts/pack-conversion.md`` §2, preconditions).

        1 for any line whose class has no suggestion of its own, which is every
        vendor but Amazon.
        """
        return getattr(line, 'suggested_pack_size', None) or 1

    def _converted_quantity(self, line, decision) -> Optional[int]:
        """The quantity to record, honouring an override (046 FR-005, FR-007).

        **A value the operator did not change follows the pack size; a value
        they changed wins.** The comparison is against what this page *drew*,
        which is reconstructible because :meth:`_rendered_pack_size` is pure.

        Without this, a pack size entered in a browser with JavaScript disabled
        records the wrong number in silence: the quantity input still holds the
        rendered 1, that 1 wins as an "edit", and the purchase says one item at
        the price of a whole pack. With JavaScript the input already holds the
        converted value, differs from the rendered one, and comes back through
        the first branch as the same number the second branch would compute --
        so both browsers agree, which is what makes the script an ergonomic aid
        rather than part of the write path.
        """
        pack = self._pack_size_for_line(line, decision)
        rendered = self._pack_applied(line, self._rendered_pack_size(line))

        edited = decision.get('quantity')
        if edited not in (None, ''):
            try:
                value = int(str(edited).strip())
            except (TypeError, ValueError):
                value = None
            if value is not None and value > 0 and value != rendered.quantity:
                return value

        return self._pack_applied(line, pack).quantity

    def _converted_unit_price(self, line, decision) -> Optional[Decimal]:
        """The unit price to record, honouring an override. The price half of
        :meth:`_converted_quantity`, and the same rule.

        Through ``_validate_price`` either way, so a sub-cent unit price from a
        pack division is rounded deliberately here rather than silently by the
        Numeric(10, 2) column.
        """
        pack = self._pack_size_for_line(line, decision)
        rendered = self._pack_applied(line, self._rendered_pack_size(line))

        edited = decision.get('unit_price')
        if edited not in (None, ''):
            try:
                typed = self._validate_price(Decimal(str(edited).strip()))
            except (InvalidOperation, ValueError):
                typed = None
            if typed is not None and typed != rendered.unit_price:
                return typed

        return self._validate_price(self._pack_applied(line, pack).unit_price)

    @staticmethod
    def _pack_applied(line, pack_size: int):
        """The line as it reads with this pack size applied.

        ``dataclasses.replace`` because the line is frozen, deliberately -- and
        because replacing it is what makes every reader see the conversion at
        once. ``ReviewedLine.has_change``, ``price_rounds`` and the review
        template all read ``line.quantity`` directly, so converting here rather
        than in each of them is what makes FR-010 fall out instead of needing
        four copies of one division.
        """
        return replace(line, pack_size=pack_size if pack_size > 1 else None)

    def _mcmaster_quantity(self, line, decision) -> Optional[int]:
        """The quantity to record: what the operator typed, else the computed one.

        FR-020a. The computed value is packs x pack size; an edit overrules it,
        because the operator can see the box and the page and this code can only
        see the page.
        """
        edited = decision.get('quantity')
        if edited not in (None, ''):
            try:
                value = int(str(edited).strip())
            except (TypeError, ValueError):
                value = None
            if value is not None and value > 0:
                return value
        return line.quantity

    def _mcmaster_unit_price(self, line, decision) -> Optional[Decimal]:
        """The unit price to record: what the operator typed, else the computed one.

        Through ``_validate_price`` either way, so a sub-cent unit price from a
        pack division is rounded deliberately here rather than silently by the
        Numeric(10, 2) column.
        """
        edited = decision.get('unit_price')
        if edited not in (None, ''):
            try:
                return self._validate_price(Decimal(str(edited).strip()))
            except (InvalidOperation, ValueError):
                pass
        return self._validate_price(line.unit_price)

    def _product_for_order_line(self, session, reviewed, line, part, decision, vendor):
        """The product this line's purchase attaches to, creating one if needed.

        Returns:
            ``(product, created)``.

        Raises:
            ValidationError: A conflicted line with no resolution. Raised inside
                the session, so the whole capture rolls back rather than this
                one line being skipped -- the operator answered a question about
                an order, not about a line, and half an order is worse than
                none.

        One implementation since feature 029. The error's ``field`` is keyed by
        ``form_key`` for every vendor now; DigiKey's used to key it by part
        number, which two lines of one order can share. Nothing reads it -- the
        route flashes ``e.message`` only -- so this is a correctness tidy rather
        than a visible change.
        """
        if reviewed.state is OrderLineState.CONFLICT:
            resolution = (decision.get('resolution') or '').strip().lower()
            if resolution not in ('attach', 'separate'):
                raise ValidationError(
                    f"{vendor.item_id_of(line)} already names "
                    f"{reviewed.product_description!r}, whose part number is "
                    f"{reviewed.product_manufacturer_part_number!r} rather than "
                    f"{line.manufacturer_part_number!r}. Say whether to attach to "
                    f"that product or create a separate one.",
                    field=f'resolution[{line.form_key}]',
                )
            if resolution == 'attach':
                return session.get(Product, reviewed.product_id), False
            # 'separate': a new product, and the existing one is left entirely
            # alone -- including its identifiers. The contested item id stays
            # where it is; the new product records it on the purchase instead,
            # via vendor_item_id.
            return vendor.create_product(
                self, session, line, part, decision, claim_distributor=False
            ), True

        if reviewed.state is OrderLineState.MATCHED:
            # The product predates this order and may have blanks the vendor can
            # fill. Enrichment writes gaps only -- a manufacturer someone
            # corrected or a category someone filed always wins.
            #
            # **Only on MATCHED.** A CONFLICT resolved with 'attach' deliberately
            # does not enrich: the operator has just said two things the catalog
            # thought were different are the same, which is not a licence to
            # write one's detail onto the other. That was the behaviour before
            # this was consolidated and it is preserved exactly.
            product = session.get(Product, reviewed.product_id)
            if vendor.enrich_product is not None:
                vendor.enrich_product(self, session, product, part)
            return product, False

        return vendor.create_product(self, session, line, part, decision), True

    def review_order(self, order, vendor, client=None) -> OrderCaptureReview:
        """Decide what capturing this order would do, without doing any of it.

        **Writes nothing.** An operator who closes the tab leaves no product, no
        purchase and no trace -- there was never a record, only an order.

        Args:
            order: The order, however this vendor's reader obtained it.
            vendor: Which vendor's half of capture to drive.
            client: Passed to the vendor's enrichment where it has any. None
                means no enrichment, which is an ordinary state and not an error.

        Returns:
            An OrderCaptureReview: one ReviewedLine per line, plus any purchase
            recorded against this order that no line of it claims.

        One implementation since feature 029; it was written twice before.
        """
        # **Enrichment happens before the session opens.** It is network I/O at
        # up to ten seconds a call, and holding a transaction open across
        # twenty-five of them is a long-lived lock in exchange for nothing.
        #
        # The exposure here is worse than a capture's, not better -- a review
        # enriches every line, where a capture enriches only the included ones.
        # This read used to sit inside the session, which contradicted the
        # comment on its sibling. PR #116 review; do not move it back.
        parts = {}
        if vendor.enrich is not None:
            parts = vendor.enrich(self, client, order.lines)

        with self._session() as session:
            recorded = self._recorded_order_lines(session, order, vendor)
            # Read in the same session as the pairing above, and after it: a
            # candidate is only offered to a line the pairing left undecided
            # (033 FR-005).
            candidates = self._assign_candidates(
                session, order, vendor, order.order_date, recorded,
            )

            reviewed = [
                self._review_order_line(
                    session, line, parts.get(vendor.item_id_of(line)),
                    recorded, vendor, candidates,
                )
                for line in order.lines
            ]
            orphaned = self._orphaned_order_purchases(
                session, order, vendor, recorded
            )

        return OrderCaptureReview(
            order=order,
            lines=tuple(reviewed),
            orphaned=orphaned,
        )

    def capture_order_lines(
        self, order, vendor, decisions: Dict[str, Dict[str, Any]], client=None,
        arrived_date=None,
    ) -> OrderCaptureResult:
        """Record a reviewed order: one purchase per included line.

        **The whole order writes in one session, or none of it does.** Every
        other method here opens its own session, so building a twenty-four line
        order from outside would be forty-eight transactions and a half-written
        order when line thirteen fails.

        ``capture_order`` is deliberately not called. It encodes Amazon's
        single-listing decision model -- a same-day vendor+item duplicate
        heuristic, a listing title fallback, pack pricing, captured-barcode
        promotion. An order number plus a line number is an *exact* idempotency
        key, so that heuristic is not merely unnecessary here, it is wrong: two
        lines of one order are two purchases and it would merge them.

        Args:
            order: The order. For a vendor that can be re-read it is the
                authority; for one read off a page it is what the review
                displayed, carried through the confirmation.
            vendor: Which vendor's half of capture to drive.
            decisions: Keyed by ``line.form_key``. ``include`` absent or false
                excludes the line; ``description`` overrides the suggested one;
                ``quantity`` and ``unit_price`` overrule the computed values
                where the vendor offers that; ``resolution`` is 'attach' or
                'separate' and is required on a conflicted line;
                ``apply_change`` applies a changed quantity or price to an
                already-captured line.
            client: Passed to the vendor's enrichment where it has any.
            arrived_date: When a backfilled order arrived. Applies only to the
                lines whose decision says ``arrived``; blank falls back to the
                order's own date, **never to today** (031 FR-026). See
                :meth:`_resolve_arrival_date`.

        Returns:
            An OrderCaptureResult describing what happened.

        Raises:
            ValidationError: A conflicted line with no resolution, or a refused
                description. Either way **nothing is written** -- the session
                rolls back whole, because the operator answered a question about
                an order rather than about a line.

        One implementation since feature 029; it was written twice before.
        """
        # Validated before the session opens, for the reason receiving does the
        # same: a refused date must leave nothing half-written. It is also the
        # only thing here that can raise on the operator's own input rather
        # than on the vendor's.
        #
        # **Only when a line actually claims to have arrived.** The review's
        # date field is hidden with `d-none` when the operator unticks "already
        # arrived", and `display: none` does not keep a field out of a
        # submission -- only `disabled` does. So a date typed and then thought
        # better of still arrives here, and validating it unconditionally
        # refused the whole capture over a value no line would have used, with
        # the offending field hidden on the re-render. Gated on the server
        # because a fix in the page's JavaScript is only as good as the
        # JavaScript having run. Found in review of PR #128.
        now = local_now()
        stated = order.order_date
        arrived = None
        if any((d or {}).get('arrived') for d in decisions.values()):
            arrived = self._resolve_arrival_date(arrived_date, stated, stated or now)

        # **An order the vendor did not date takes the arrival date as its own.**
        # The two defaults used to be chosen independently -- the stored
        # order_date fell back to today while the arrival date was whatever the
        # operator typed -- so backfilling an undated 2023 order wrote a
        # purchase ordered today and received in 2023. That is the row
        # `_validate_receipt_order` exists to refuse and that every other write
        # path does refuse, and the product page renders the pair side by side,
        # so the contradiction was visible. Found in review of PR #128.
        #
        # Deriving one from the other keeps the property the blank-arrival-date
        # case already had -- the two agree rather than contradict -- and today
        # is only reached when nothing at all is known about when this happened.
        order_date = stated or arrived or now

        # Before the session, and only for the lines a confirmation will act on
        # -- unlike the review above, which enriches every line.
        parts = {}
        if vendor.enrich is not None:
            parts = vendor.enrich(self, client, [
                line for line in order.lines
                if (decisions.get(line.form_key) or {}).get('include')
            ])

        purchase_ids = []
        adopted_ids = []
        # Which product each written, adopted or already-captured line is on, so
        # the confirm route can apply that line's listing to it (044).
        line_products = []
        # The candidate rows this capture has already claimed. A row is offered
        # to every line that could be its line, so this is what keeps it to one.
        claimed = set()
        products_created = products_attached = 0
        lines_excluded = lines_already_captured = lines_updated = 0
        lines_arrived = 0
        lines_incomplete = []
        renamed_from = ''

        with self._session() as session:
            recorded = self._recorded_order_lines(session, order, vendor)
            if vendor.adopts_renames:
                renamed_from = self._adopt_renamed_order(session, order)

            # Re-computed here rather than carried from the review, for the same
            # reason ``recorded`` is: the review ran against an earlier read, and
            # a purchase may have been recorded or deleted since. The assignment
            # is deterministic, so the row the operator was shown is the row this
            # claims (033 FR-004).
            #
            # **``stated``, not ``order_date``.** The two differ for an order the
            # vendor did not date, where ``order_date`` above falls back to the
            # arrival date or to today. ``review_order`` has no such fallback and
            # matches on the stated date alone, so matching on the derived one
            # here would find candidates the review never showed -- and refuse
            # the capture over a question that was never asked, with no control
            # on the re-rendered page able to answer it. The stamp below still
            # uses the derived date, because that is what the order's other rows
            # carry.
            candidates = self._assign_candidates(
                session, order, vendor, stated, recorded,
            )

            order_fields = vendor.order_fields(order)

            for line in order.lines:
                decision = decisions.get(line.form_key) or {}

                # **Already captured is a fact about the line, not a decision
                # about it**, so it is settled before the include gate below.
                #
                # The ordering is load-bearing and was wrong once: the review
                # renders no "take this line" checkbox for a line already
                # captured -- there is nothing to decide -- so ``include`` is
                # always false for one. Gating here on ``include`` therefore
                # made the "Update it?" tick-box dead through the form while
                # passing a unit test that built the decision by hand, and
                # counted every already-captured line as excluded, so a
                # re-capture reported "2 skipped" rather than "2 already
                # captured". PR #116 review.
                #
                # Re-checked inside the session rather than trusted from the
                # review: the review ran against an earlier read.
                existing = recorded.get(line.form_key)
                if existing is not None:
                    lines_already_captured += 1
                    # 044 FR-030: a re-capture that read this line's listing
                    # fills its product in, so the product is reported too.
                    line_products.append((line.form_key, existing.product_id))
                    if decision.get('apply_change'):
                        if self._apply_order_change(
                            existing, line, decision, vendor
                        ):
                            lines_updated += 1
                    continue

                if not decision.get('include'):
                    lines_excluded += 1
                    continue

                # Read before the adoption branch rather than after it. The
                # branch used to `continue` past this, which skipped the only
                # place a CONFLICT line's `resolution` is enforced -- so an
                # operator who said "different part, make a new product" *and*
                # "same purchase" got the purchase claimed onto the contradicted
                # product with no error. PR #144 review.
                part = parts.get(vendor.item_id_of(line))
                reviewed = self._review_order_line(
                    session, line, part, recorded, vendor
                )

                # **A purchase for this item may already exist, written by a path
                # that knew nothing about this order** (033 FR-001). The operator
                # says whether it is the same physical purchase; nothing here
                # decides it, because nothing here can.
                candidate = candidates.get(line.form_key)
                if candidate is not None:
                    answer = (decision.get('same_purchase') or '').strip().lower()
                    if answer not in ('adopt', 'separate'):
                        # Raised inside the session, so the whole order rolls
                        # back rather than this one line being skipped -- the
                        # operator answered a question about an order, and half
                        # an order is worse than none. The same rule an
                        # unanswered CONFLICT already follows.
                        raise ValidationError(
                            f"A purchase for {vendor.item_id_of(line)} is "
                            f"already recorded and carries no order number. Say "
                            f"whether it is this order's line or a separate "
                            f"purchase.",
                            field=f'same_purchase[{line.form_key}]',
                        )
                    # **The first line to want it takes it** (FR-004). Two
                    # lines carrying one item id are both offered the same row,
                    # so that excluding one does not lose the question -- and one
                    # purchase cannot be two lines of an order, so a second line
                    # wanting a row already claimed is an ordinary line and
                    # records its own purchase. That is the right answer as well
                    # as the safe one: the operator bought the thing twice.
                    if answer == 'adopt' and candidate.purchase_id not in claimed:
                        # **A contradicted line whose candidate sits on the
                        # contradicted product has to be settled first.**
                        # Adopting writes no product, so the row keeps the one it
                        # already has -- and when that is the product the
                        # operator has just called wrong, claiming it records
                        # this line's purchase against the wrong part. Only
                        # "same thing, attach" makes the two answers coherent.
                        #
                        # **Gated on the products, not on `resolution` alone.**
                        # A candidate is matched by item id and is independent of
                        # any product, so it can sit on a *third* product that is
                        # already right: a vendor recycles a part number, the
                        # operator captures the new part from its listing page
                        # and correctly gets a new product (the listing path
                        # looks up VENDOR identifiers and never sees the old
                        # product's DISTRIBUTOR one), and the order then flags
                        # the line against the old product while the candidate
                        # sits on the new one. There "not that product" and "yes,
                        # that purchase" are both true, and refusing them left
                        # `attach` -- a false statement -- as the only way
                        # through. Answering `separate` instead wrote the
                        # duplicate this feature exists to prevent. PR #144
                        # review; reproduced before fixing.
                        #
                        # Where the products differ, `resolution` is not
                        # consulted at all: this line creates no product under
                        # any answer, so there is nothing for it to decide.
                        if (
                            reviewed.state is OrderLineState.CONFLICT
                            and candidate.product_id == reviewed.product_id
                        ):
                            resolution = (
                                decision.get('resolution') or ''
                            ).strip().lower()
                            if resolution != 'attach':
                                raise ValidationError(
                                    f"{vendor.item_id_of(line)} names "
                                    f"{reviewed.product_description!r}, whose "
                                    f"part number contradicts this line, and the "
                                    f"purchase already recorded under that id is "
                                    f"on that same product. Say the two are the "
                                    f"same thing, or record a separate purchase.",
                                    field=f'resolution[{line.form_key}]',
                                )

                        # No product resolution and no new Purchase: the row
                        # already exists and already has a product, and creating
                        # one here would be the duplicate this closes (FR-013,
                        # FR-015). products_created and products_attached
                        # deliberately do not move.
                        purchase = session.get(Purchase, candidate.purchase_id)
                        self._claim_purchase(
                            purchase, line, order_fields, order_date,
                        )
                        adopted_ids.append(purchase.id)
                        claimed.add(purchase.id)
                        line_products.append((line.form_key, purchase.product_id))
                        if decision.get('apply_change') and self._apply_order_change(
                            purchase, line, decision, vendor
                        ):
                            lines_updated += 1

                        # **An adopted line arrives like any other** (031 FR-024).
                        # The review renders the same "arrived" box for it, and
                        # the order-level box ticks every one of them, so
                        # backfilling a delivered order is the natural way to
                        # reach this. Dropping the tick left the purchase on
                        # order for ever and under-counted the flash. FR-014 asks
                        # that an *already received* purchase keep its receipt --
                        # which is why this only fills an empty one -- not that a
                        # fresh arrival be discarded. PR #144 review.
                        #
                        # The column is set directly, exactly as the create path
                        # below does: no tracked count moves and no manual low
                        # flag clears (031 FR-028).
                        if decision.get('arrived') and purchase.received_date is None:
                            purchase.received_date = arrived
                            lines_arrived += 1
                        continue

                product, created = self._product_for_order_line(
                    session, reviewed, line, part, decision, vendor
                )
                if created:
                    products_created += 1
                else:
                    products_attached += 1

                # Outstanding at capture, whatever the vendor says about
                # shipping. Shipped is their state; received is the operator's,
                # and only they can say it -- which they now get two chances to
                # do. A backfilled order arrived long ago, and saying so here is
                # what stops the reorder list and the captured-orders list
                # reporting a two-year-old delivery as still in transit
                # (031 FR-024).
                #
                # **This deliberately does not do what receive_purchase does.**
                # No tracked count goes up and no manual low flag is cleared:
                # goods delivered two years ago have already been consumed, and
                # a flag set last month is a statement about today's shelf
                # (031 FR-028). Satisfied by construction -- a purchase born
                # with a received_date never passes through receive_purchase --
                # and pinned by tests/unit/test_order_backfill.py, which is the
                # only thing that will notice if that ever changes.
                has_arrived = bool(decision.get('arrived'))
                purchase = Purchase(
                    product_id=product.id,
                    vendor=vendor.name,
                    order_date=order_date,
                    received_date=arrived if has_arrived else None,
                    **order_fields,
                    **vendor.line_fields(self, line, decision),
                )
                if has_arrived:
                    lines_arrived += 1
                session.add(purchase)
                session.flush()
                purchase_ids.append(purchase.id)
                line_products.append((line.form_key, product.id))

                if vendor.incomplete_label is not None:
                    label = vendor.incomplete_label(line, part)
                    if label:
                        lines_incomplete.append(label)

            # The ids just written are passed in: they are flushed, so the
            # re-query inside this session returns them, and `recorded` was
            # built before the loop and cannot account for them.
            # Adopted ids belong here for exactly the reason the freshly
            # written ones do, and it is easier to miss: claiming stamps this
            # order's reference onto the row *inside this session*, so the
            # re-query below returns it -- while `recorded` was built before the
            # loop and cannot name it. Omit them and every adoption is reported
            # back to the operator as a stale line.
            orphaned = self._orphaned_order_purchases(
                session, order, vendor, recorded,
                also_claimed=purchase_ids + adopted_ids,
            )

        result = OrderCaptureResult(
            purchase_ids=tuple(purchase_ids),
            purchases_adopted=tuple(adopted_ids),
            line_products=tuple(line_products),
            products_created=products_created,
            products_attached=products_attached,
            lines_excluded=lines_excluded,
            lines_already_captured=lines_already_captured,
            lines_updated=lines_updated,
            lines_arrived=lines_arrived,
            lines_incomplete=tuple(lines_incomplete),
            orphaned=orphaned,
            renamed_from=renamed_from,
        )
        logger.info(
            f"Captured {vendor.name} order "
            f"{order_fields.get('supplier_order_reference')}: "
            f"{len(purchase_ids)} purchase(s), "
            f"{len(adopted_ids)} adopted, "
            f"{products_created} product(s) created"
        )
        return result

    # -- The vendor-named entry points -------------------------------------
    #
    # Thin wrappers over the one flow above. They exist because the routes and
    # the two shipped test suites call them by name, and those suites are this
    # feature's regression gate -- they are not edited to accommodate the
    # refactor.

    def review_digikey_order(self, order, digikey_client=None) -> OrderCaptureReview:
        """Review a DigiKey sales order. See :meth:`review_order`."""
        return self.review_order(order, DIGIKEY_ORDER_VENDOR, digikey_client)

    def capture_digikey_order(
        self, order, decisions: Dict[str, Dict[str, Any]], digikey_client=None,
        arrived_date=None,
    ) -> OrderCaptureResult:
        """Confirm a reviewed DigiKey order. See :meth:`capture_order_lines`."""
        return self.capture_order_lines(
            order, DIGIKEY_ORDER_VENDOR, decisions, digikey_client,
            arrived_date=arrived_date,
        )

    def review_mcmaster_order(self, order) -> OrderCaptureReview:
        """Review a McMaster order read off its page. See :meth:`review_order`."""
        return self.review_order(order, MCMASTER_ORDER_VENDOR)

    def capture_mcmaster_order(
        self, order, decisions: Dict[str, Dict[str, Any]], arrived_date=None,
    ) -> OrderCaptureResult:
        """Confirm a reviewed McMaster order. See :meth:`capture_order_lines`."""
        return self.capture_order_lines(
            order, MCMASTER_ORDER_VENDOR, decisions, arrived_date=arrived_date,
        )

    def _candidate_order_purchases(
        self, session, order, vendor, order_date: Optional[datetime],
    ) -> List[Purchase]:
        """Purchases that might already record a line of this order (033 FR-001).

        The blind spot this closes: every vendor's ``order_purchases`` finds rows
        by ``supplier_order_reference``, and a single-listing capture leaves that
        NULL -- so the pairing below has never been handed one to claim, and an
        order capture wrote a second purchase for a product the operator had
        already captured from its listing page (issue #129).

        **Vendor-agnostic on purpose, and that is what makes FR-021 free.** The
        three facts this needs are written identically by both paths: the vendor
        name (``OrderVendor.name`` must equal what ``_vendor_from_url`` derives,
        which is what ``capture_order`` records), ``vendor_item_id``, and
        ``order_date``. Nothing here differs per vendor, so nothing here belongs
        on :class:`OrderVendor` -- adding a member would be the speculative
        generality Constitution I forbids, and would need editing three times.

        **Deliberately not folded into ``order_purchases``.** Those rows feed
        ``_orphaned_order_purchases``, which reports "recorded against this order
        and claimed by no line". A listing capture is recorded against no order
        at all, and reporting one as a stale line of this one would be a new
        false alarm.

        Restrictions, each one a requirement:

        * ``supplier_order_reference IS NULL`` -- a purchase that already names an
          order is a line of *that* order, never of this one (FR-002).
        * within :data:`CANDIDATE_WINDOW` of the order's date (FR-003).
        * a date on both sides; nothing can be dated against nothing (FR-006).
        """
        if order_date is None:
            return []

        item_ids = {
            item_id for item_id in (
                vendor.item_id_of(line) for line in order.lines
            ) if item_id
        }
        if not item_ids:
            return []

        return (
            session.query(Purchase)
            # ``_assign_candidates`` reads ``row.product.description`` off every
            # row it is handed, so the relationship is loaded with them rather
            # than one query at a time. Measured on a 25-line order with a
            # candidate for each: 78 SELECTs for the review before, 54 after.
            # Not machinery -- it states what the query is already for, and it is
            # what this file's other Purchase reads do. PR #144 review.
            .options(selectinload(Purchase.product))
            .filter(
                Purchase.vendor == vendor.name,
                Purchase.vendor_item_id.in_(item_ids),
                Purchase.supplier_order_reference.is_(None),
                Purchase.order_date.isnot(None),
                Purchase.order_date >= order_date - CANDIDATE_WINDOW,
                Purchase.order_date <= order_date + CANDIDATE_WINDOW,
            )
            .order_by(Purchase.id)
            .all()
        )

    def _assign_candidates(
        self, session, order, vendor, order_date: Optional[datetime],
        recorded: Dict[str, Purchase],
    ) -> Dict[str, CandidatePurchase]:
        """Which lines are offered which candidate purchase (033 FR-004).

        Returns a mapping of ``line.form_key`` to a :class:`CandidatePurchase`.

        **Every line that could be the candidate's line is offered it**, so two
        lines carrying the same item id are both asked. This is not the obvious
        design and the obvious one was wrong: draining a pool as lines matched
        gave the row to the *first* line only, and if the operator then excluded
        that line, the second captured with no question raised and wrote exactly
        the duplicate this feature exists to prevent. Found in review of PR #144,
        and reproduced before it was fixed.

        The assignment therefore cannot depend on the operator's decisions --
        ``review_order`` has none, and a capture that asked about a line the
        review never offered a control for would be unanswerable. So it depends
        on nothing but the order and the database, and **which line actually
        gets the row is settled at claim time** by ``capture_order_lines``:
        the first line to answer "same purchase" takes it, and a second line
        wanting the same row is an ordinary line, because one purchase cannot be
        two lines of an order.

        **A line already paired exactly takes nothing.** CAPTURED is settled
        before anything else and is not a question (FR-005).

        Where an item has two candidates -- the same thing bought twice inside
        the window -- the one **closest in date** to the order's is the one
        offered, ties by lowest id. Deterministic, so the review and the
        confirmation that follows it name the same row. The other is left alone
        rather than being offered to a second line: a purchase this capture does
        not claim stays exactly as it was, which is the conservative half of
        every choice in this flow.
        """
        rows = self._candidate_order_purchases(session, order, vendor, order_date)
        if not rows:
            return {}

        def nearness(row):
            return abs(row.order_date - order_date), row.id

        nearest: Dict[str, Purchase] = {}
        for row in rows:
            held = nearest.get(row.vendor_item_id)
            if held is None or nearness(row) < nearness(held):
                nearest[row.vendor_item_id] = row

        assigned: Dict[str, CandidatePurchase] = {}
        for line in order.lines:
            if line.form_key in recorded:
                continue
            item_id = vendor.item_id_of(line)
            if not item_id:
                continue
            row = nearest.get(item_id)
            if row is None:
                continue
            assigned[line.form_key] = CandidatePurchase(
                purchase_id=row.id,
                product_id=row.product_id,
                order_date=row.order_date,
                quantity=row.quantity,
                unit_price=row.unit_price,
                product_description=(
                    row.product.description if row.product else None
                ),
                is_received=row.received_date is not None,
            )

        return assigned

    def _recorded_order_lines(self, session, order, vendor) -> Dict[str, Purchase]:
        """Pair this order's lines to the purchases already recorded for it.

        Returns a mapping of ``line.form_key`` to its Purchase, so a caller can
        ask about a *line* rather than about an item id.

        **An item id does not identify a line**, and an order can carry the same
        item twice. Pairing them positionally, or by counting item-id
        occurrences, corrupts data as soon as that happens: capture one of two
        such lines, re-open the order, and the other line claims its purchase,
        reads as captured with the wrong quantity, and applying a change writes
        to the wrong row. The information is not derivable, so
        ``purchases.order_line_number`` stores it. PR #116 review.

        Reading a page rather than a service makes that case stronger, not
        weaker: a page's line ordering is not a contract at all.

        Two passes, and the order matters:

        1. **By line number.** Exact, and the only pass that runs for anything
           an order capture wrote.
        2. **By item id, for purchases carrying no line number** -- one recorded
           by hand against the same order, or captured before that column
           existed. Each is claimed once, by the first line that wants it, and
           never by a line that already matched exactly.

        A purchase no line claims is orphaned, which the caller reports.

        One implementation since feature 029; it was written twice before, once
        per vendor, with the item id substituted. What the vendor supplies is
        how its rows are found and what its item id is.
        """
        rows = vendor.order_purchases(self, session, order)
        if not rows:
            return {}

        by_line_number = {
            row.order_line_number: row
            for row in rows
            if row.order_line_number is not None
        }

        paired: Dict[str, Purchase] = {}
        claimed = set()
        for line in order.lines:
            row = by_line_number.get(line.line_number)
            if row is not None and id(row) not in claimed:
                paired[line.form_key] = row
                claimed.add(id(row))

        # Pass two: the ones with no line number to pair on.
        unclaimed = [
            row for row in rows
            if row.order_line_number is None and id(row) not in claimed
        ]
        for line in order.lines:
            if line.form_key in paired or not unclaimed:
                continue
            item_id = vendor.item_id_of(line)
            # A line with nothing to identify its item by cannot claim a
            # purchase this way. McMaster's reader has always skipped these;
            # DigiKey's never produced one, because a line without a DigiKey
            # part number is not built at all.
            if not item_id:
                continue
            for row in unclaimed:
                if row.vendor_item_id == item_id:
                    paired[line.form_key] = row
                    claimed.add(id(row))
                    unclaimed.remove(row)
                    break

        return paired

    def _mcmaster_order_purchases(self, session, order) -> List[Purchase]:
        """Every purchase already recorded for this order.

        **Two passes, and the order matters** -- because the Purchase Order
        string is editable in place on McMaster's page and is auto-generated as
        MMDD+SURNAME, so it is neither stable nor guaranteed unique
        (research.md §14).

        1. **By ``vendor_order_id``**, the stable id from the order's URL. This
           is what survives a renamed Purchase Order, and what tells two orders
           sharing an auto-generated name apart.
        2. **By ``supplier_order_reference``, for rows carrying no
           ``vendor_order_id``** -- anything recorded by hand, or captured
           before that column existed.

        Pass two is deliberately *not* a plain union with pass one. A union
        would hand order Y every row belonging to order X whenever the two share
        an auto-generated name, which is the collision this is here to prevent.
        Restricting it to rows with no id at all limits it to the genuinely
        ambiguous case, where there is nothing better to go on.

        When the payload carries no ``order_id``, the order number is all there
        is, and every row under it is taken -- which is exactly today's
        behaviour.
        """
        cleaned = (order.order_number or '').strip()
        if not cleaned:
            return []

        if not order.order_id:
            return (
                session.query(Purchase)
                .filter(
                    Purchase.vendor == MCMASTER_VENDOR,
                    Purchase.supplier_order_reference == cleaned,
                )
                .order_by(Purchase.id)
                .all()
            )

        return (
            session.query(Purchase)
            .filter(
                Purchase.vendor == MCMASTER_VENDOR,
                or_(
                    Purchase.vendor_order_id == order.order_id,
                    and_(
                        Purchase.vendor_order_id.is_(None),
                        Purchase.supplier_order_reference == cleaned,
                    ),
                ),
            )
            .order_by(Purchase.id)
            .all()
        )

    def _adopt_renamed_order(self, session, order) -> str:
        """Carry a renamed Purchase Order onto the rows already recorded for it.

        Returns the name they were filed under before, or `''` if nothing moved.

        **The id is the identity; the Purchase Order string is a label.** When
        the operator renames an order on McMaster's site, ``vendor_order_id``
        still recognizes it -- that is what the column is for -- but the rows go
        on carrying the old name, and the order screen is keyed by the *name*
        because that is the only thing a human can type. Left alone, a
        re-capture reconciles perfectly and then redirects the operator to a
        page reading "Nothing captured under this order", and a rename that also
        adds a line splits one order across two names with no view showing it
        whole. PR #123 review.

        So the record follows the vendor's own label. Only rows matched by id
        are touched: a row found by name already carries the name, and a row
        with no id is one this feature never wrote and has no business
        renaming.

        Not gated on ``apply_change``. That gate is for a quantity or price the
        operator is being asked to decide about; this is the catalog keeping up
        with a rename that has already happened, and leaving it stale breaks
        the screen rather than preserving anything.
        """
        cleaned = (order.order_number or '').strip()
        if not cleaned or not order.order_id:
            return ''

        stale = (
            session.query(Purchase)
            .filter(
                Purchase.vendor == MCMASTER_VENDOR,
                Purchase.vendor_order_id == order.order_id,
                Purchase.supplier_order_reference != cleaned,
            )
            .all()
        )
        if not stale:
            return ''

        previous = stale[0].supplier_order_reference or ''
        for row in stale:
            row.supplier_order_reference = cleaned
        session.flush()
        # The order-level data follows the order (072 D1), as update_order
        # carries it -- unless lines are still filed under the old number, in
        # which case it is still theirs, or the new number already has its
        # own, which is not this method's to discard.
        left_behind = session.query(Purchase.id).filter(
            Purchase.vendor == MCMASTER_VENDOR,
            Purchase.supplier_order_reference == previous,
        ).first()
        already_there = session.query(OrderDetails.id).filter(
            OrderDetails.vendor == MCMASTER_VENDOR,
            OrderDetails.order_number == cleaned,
        ).first()
        if previous and left_behind is None:
            if already_there is None:
                self._rename_order_details(session, MCMASTER_VENDOR, previous, cleaned)
            else:
                # The new number keeps its own; the old number's has no order left.
                self._drop_orphaned_order_details(session, MCMASTER_VENDOR, previous)
        logger.info(
            f"McMaster order {order.order_id} was renamed from {previous!r} "
            f"to {cleaned!r}; {len(stale)} purchase(s) refiled"
        )
        return previous

    def _claim_purchase(
        self, purchase: Purchase, line, order_fields: Dict[str, Any],
        order_date: Optional[datetime],
    ) -> None:
        """Make an existing purchase a line of this order (033 FR-012).

        The operator has said this row and this line are one physical purchase.
        What that means for the row is settled by a split
        :class:`~app.services.order_vendors.OrderVendor` already makes:

        * **Order-level fields are the order's.** The purchase is a line of it
          now, and every sibling row carries them. The reference and the line
          number are stamped unconditionally -- that is what makes a *second*
          capture of this order pair to it exactly and ask nothing.
        * **Line-level fields stay the operator's**, changed only through the
          "Update it?" tick the caller applies. They have had the box in their
          hands; the page has not.

        The remaining order fields are **gap-filled only**, the rule
        ``enrich_product`` already follows. Amazon's ``order_fields`` sets
        ``listing_url`` to the *order page* address, and overwriting a listing
        capture's ``/dp/...`` with it would destroy the one field that says where
        the item can be bought again.

        ``order_date`` is stamped so the order does not report two dates for
        itself -- ``find_captured_orders`` derives an order's date as the minimum
        across its rows, so a row left on the operator's typed date makes the
        order read as older than it is. **Except** where that would place the
        order after a recorded receipt: nothing arrives before it is ordered
        (``_validate_receipt_order``), and a claim must not create the row every
        other write path refuses.

        Never written: ``product_id`` (FR-015), ``received_date`` (FR-014),
        ``notes`` and ``listing_title``.

        The line number is read off the line rather than out of
        ``vendor.line_fields``, which also carries it. All three vendors derive
        it the same way, and ``line_fields`` computes the quantity and the unit
        price as well -- including running the operator's edited values through
        validation. Calling it here would let a quantity this claim is not
        writing refuse the claim.
        """
        purchase.supplier_order_reference = order_fields.get(
            'supplier_order_reference'
        )
        purchase.order_line_number = line.line_number

        if order_date is not None and not (
            purchase.received_date is not None
            and purchase.received_date < order_date
        ):
            purchase.order_date = order_date

        for field, value in order_fields.items():
            if field == 'supplier_order_reference' or value is None:
                continue
            if getattr(purchase, field, None) is None:
                setattr(purchase, field, value)

    def _apply_order_change(self, purchase: Purchase, line, decision, vendor) -> bool:
        """Bring a recorded purchase into line with what the order now says.

        The vendor's own line fields are used, so the operator's edited values
        win here exactly as they do on a fresh capture wherever that vendor
        offers an edit -- "apply this change" applies what the review displayed.

        Returns whether anything was actually written. **A field the vendor did
        not give is not applied**, there being nothing to apply, and the caller
        must not count that as an update or the flash reports "1 line(s)
        updated" for a write that was skipped. PR #123 review.

        One implementation since feature 029, and DigiKey's half gains that last
        paragraph by it: the fix landed on the McMaster copy and had never been
        applied back to the DigiKey one, which is the exact duplication cost the
        consolidation exists to remove.
        """
        fields = vendor.line_fields(self, line, decision)
        wrote = False

        quantity = fields.get('quantity')
        if quantity is not None and quantity != purchase.quantity:
            purchase.quantity = quantity
            wrote = True

        unit_price = fields.get('unit_price')
        if unit_price is not None and unit_price != purchase.unit_price:
            purchase.unit_price = unit_price
            wrote = True

        # 046. The pack moves with the numbers it explains. A re-capture that
        # updated the quantity and left a stale pack size behind would leave
        # the row stating a vendor line that is not the one it now records --
        # the one contradiction `contracts/purchase-pack-fields.md` forbids.
        #
        # Written whenever the vendor supplied the pair, **including when it
        # supplied NULLs**: a line the operator has stopped treating as a pack
        # must lose its pack, and `is not None` would pin the old value there
        # forever. Guarded on the key's presence instead, so a vendor that
        # names no pack at all (DigiKey) is untouched.
        if 'pack_size' in fields:
            for name in ('pack_size', 'pack_price'):
                if fields[name] != getattr(purchase, name):
                    setattr(purchase, name, fields[name])
                    wrote = True

        return wrote

    def _review_order_line(
        self, session, line, part, recorded: Dict[str, Purchase], vendor,
        candidates: Optional[Dict[str, CandidatePurchase]] = None,
    ) -> ReviewedLine:
        """Decide one line's state. Reads only.

        The four states are exclusive and tested in this order: already
        captured, then a contradicted item id, then an ordinary match, then new.
        CAPTURED comes first because a line already recorded is not a line to
        decide anything else about.

        ``part`` is the vendor's own detail for the item where it has any. Only
        DigiKey does; for the others the page *is* the detail and this is None,
        which is an ordinary state rather than an error.

        ``candidates`` is feature 033, and it is deliberately **not** a fifth
        state. A line whose candidate the operator calls a separate purchase is
        whatever it already was -- NEW, MATCHED or CONFLICT -- so folding the two
        into one value would throw that answer away and force a second question.
        The candidate rides alongside the state instead, and a line can carry
        both it and a CONFLICT: two questions, asked side by side, exactly as
        ``capture_order`` already asks its two.

        One implementation since feature 029.
        """
        suggested = vendor.suggested_description(line, part)[:MAX_DESCRIPTION_LENGTH]
        candidate = (candidates or {}).get(line.form_key)

        existing = recorded.get(line.form_key)
        if existing is not None:
            return ReviewedLine(
                line=line,
                state=OrderLineState.CAPTURED,
                part=part,
                suggested_description=suggested,
                product_id=existing.product_id,
                product_description=(
                    existing.product.description if existing.product else None
                ),
                purchase_id=existing.id,
                recorded_quantity=existing.quantity,
                recorded_unit_price=existing.unit_price,
            )

        product, by_own_item_id = vendor.find_product(self, session, line)
        if product is not None:
            # **A contradiction is only possible on a match found by the
            # vendor's own item id.** A distributor recycling a part number for
            # a different part is the most damaging failure in the feature,
            # because nothing looks wrong afterwards -- the price history of one
            # product quietly becomes the history of two. A product found *by*
            # its manufacturer part number cannot contradict that same number,
            # which is why the flag exists rather than checking unconditionally.
            contradicted = (
                by_own_item_id
                and line.manufacturer_part_number
                and product.manufacturer_part_number
                and line.manufacturer_part_number
                != product.manufacturer_part_number
            )
            return ReviewedLine(
                line=line,
                state=(OrderLineState.CONFLICT if contradicted
                       else OrderLineState.MATCHED),
                part=part,
                suggested_description=suggested,
                product_id=product.id,
                product_description=product.description,
                product_manufacturer_part_number=product.manufacturer_part_number,
                candidate=candidate,
            )

        return ReviewedLine(
            line=line,
            state=OrderLineState.NEW,
            part=part,
            suggested_description=suggested,
            candidate=candidate,
        )

    def _orphaned_order_purchases(
        self, session, order, vendor, paired, also_claimed=(),
    ) -> tuple:
        """Purchases recorded for this order that no line of it claims.

        **Reported and never deleted.** A purchase the operator can see and
        cancel is better than one that vanishes, and a line missing from a
        re-read order is at least as likely to be a selector that stopped
        matching as an order that changed.

        ``also_claimed`` is the ids written by the caller's own capture, and it
        is not optional decoration. A capture re-queries inside its open
        session, so rows its loop has just added and flushed come back from that
        query -- while ``paired`` was built *before* the loop and cannot name
        them. Without them, every line of a brand-new order is reported as
        orphaned by the capture that created it, and the flash tells the
        operator the lines they just captured are stale. The read-only review
        needs none of this, because nothing writes between its query and its
        pairing, and it passes nothing.

        One implementation since feature 029.
        """
        claimed = {purchase.id for purchase in paired.values()}
        claimed.update(also_claimed)
        return tuple(
            row.id
            for row in vendor.order_purchases(self, session, order)
            if row.id not in claimed
        )

    def _mcmaster_product_by_part_number(
        self, session, part_number: str,
    ) -> Optional[Product]:
        """The product a McMaster part number names, however it was recorded.

        **Both vendor-scoped identifier types are tried**, and that is not
        belt-and-braces. Order capture and, since 049, the product-page
        capture both write `DISTRIBUTOR` (028 FR-012); before 049 the
        product-page capture wrote `VENDOR`. Looking for only one of them would
        mean an order capture failed to recognize a part the operator had
        cataloged from its product page back then, and would create a second
        product for it -- the duplicate FR-007 exists to prevent.
        """
        for id_type in (IdentifierType.DISTRIBUTOR, IdentifierType.VENDOR):
            product = self._mcmaster_product_by_identifier(
                session, id_type, part_number, vendor=MCMASTER_VENDOR,
            )
            if product is not None:
                return product
        return None

    def _mcmaster_product_by_identifier(
        self, session, id_type: IdentifierType, value: str, vendor: str = '',
    ) -> Optional[Product]:
        """Find a product by one identifier, inside a session already open.

        ``find_product_by_identifier`` opens its own session, which is no use
        from inside a transaction that has to stay open across the whole order.
        """
        if not value:
            return None
        row = (
            session.query(ProductIdentifier)
            .filter(
                ProductIdentifier.id_type == id_type.value,
                ProductIdentifier.value == value.strip(),
                ProductIdentifier.vendor == vendor,
            )
            .first()
        )
        return row.product if row is not None else None

    def _create_mcmaster_product(
        self, session, line, decision, claim_distributor: bool = True,
    ) -> Product:
        """Create the product one order line names, inside the open session.

        Deliberately not ``create_product``: that opens its own session, and the
        whole point of this path is that the order writes as one transaction.
        """
        description = self._validate_description(
            (decision.get('description') or '').strip()
            or line.description
            or line.part_number
        )

        product = Product(
            description=description,
            # McMaster names no manufacturer on the great majority of its goods
            # (research.md §5). Left blank rather than filled with 'McMaster-
            # Carr', which would be a claim about who made the thing rather
            # than about who sold it -- and the vendor is on the purchase.
            manufacturer_part_number=_clean(line.manufacturer_part_number),
        )
        session.add(product)
        session.flush()

        session.add(ProductIdentifier(
            product_id=product.id,
            id_type=IdentifierType.INTERNAL.value,
            value=self._unique_internal_code(session),
            vendor='',
            validation_overridden=False,
        ))

        # FR-012, and it is the inverse of the DigiKey case. There the MPN is
        # the primary name; here it is written **only** where the page actually
        # stated one, because inventing an identifier McMaster never gave would
        # collide with a real MPN later and identifiers are unique.
        if line.manufacturer_part_number:
            self._add_mcmaster_identifier(
                session, product.id, IdentifierType.MPN,
                line.manufacturer_part_number,
            )
        if claim_distributor and line.part_number:
            self._add_mcmaster_identifier(
                session, product.id, IdentifierType.DISTRIBUTOR,
                line.part_number, vendor=MCMASTER_VENDOR,
            )

        return product

    def _amazon_product_by_asin(self, session, asin: str) -> Optional[Product]:
        """Find a product by its ASIN, scoped to Amazon, inside an open session."""
        if not asin:
            return None
        return self._digikey_product_by_identifier(
            session, IdentifierType.VENDOR, asin, vendor=AMAZON_VENDOR,
        )

    def _create_amazon_product(self, session, line, decision,
                               claim_distributor: bool = True) -> Product:
        """Create the product one Amazon order line names, inside the session.

        Deliberately not ``create_product``: that opens its own session, and the
        whole point of this path is that the order writes as one transaction.

        **What this creates is thin, and 029 FR-026 says so out loud.** An order
        page states a title, a quantity and a price; the gallery, the
        specification rows, the bullet points and the barcodes are all on the
        *listing* page, one page per line. The listing's details reach this
        product by one of two routes, neither of which records another purchase
        (044): the order capture reads each line's listing itself and the
        confirm route applies it after this transaction commits, or the operator
        captures the listing later and chooses "add the listing's details to it".
        Until 044 the second route promised that and could not deliver it.

        No manufacturer: Amazon's order page names a *seller*, which is a claim
        about who sold it rather than who made it, and the vendor is on the
        purchase already.
        """
        description = self._validate_description(
            (decision.get('description') or '').strip()
            or line.title
        )

        product = Product(description=description)
        session.add(product)
        session.flush()

        session.add(ProductIdentifier(
            product_id=product.id,
            id_type=IdentifierType.INTERNAL.value,
            value=self._unique_internal_code(session),
            vendor='',
            validation_overridden=False,
        ))

        # The ASIN, scoped to Amazon -- the same identifier a single-listing
        # Amazon capture writes, which is what lets FR-027's later enrichment
        # find this product instead of making another.
        if claim_distributor and line.asin:
            self._add_mcmaster_identifier(
                session, product.id, IdentifierType.VENDOR,
                line.asin, vendor=AMAZON_VENDOR,
            )

        return product

    def _add_mcmaster_identifier(
        self, session, product_id, id_type, value, vendor='',
    ):
        """Add one identifier, tolerating a value another product already holds.

        A product's identity is its own row. A vendor that reuses an identifier
        must not merge two products or mutate the first, so a clash leaves the
        identifier off and says so -- the same thing ``create_product`` does.
        """
        try:
            self._add_identifier(
                session, product_id, id_type.value, value, vendor=vendor,
            )
        except DuplicateItemError as clash:
            logger.warning(
                f"Identifier {value!r} already belongs to product "
                f"{clash.item_id}; product {product_id} was created without it"
            )

    def find_captured_orders(self) -> List[CapturedOrder]:
        """Every captured order, across every vendor, most recent first.

        029 FR-033. One aggregate over ``purchases`` grouped by vendor and order
        number -- **derived, not stored**, exactly as an individual order screen
        is. There is no orders table and this does not add one.

        A purchase carrying no supplier order reference belongs to no order and
        appears in none: that is a hand-recorded purchase or a single-listing
        capture, and it is reachable from its product.

        No index work and no caching: ``supplier_order_reference`` is already
        indexed, the table holds a few thousand rows at this application's scale,
        and Constitution I asks for a measurement before optimizing.
        """
        with self._session() as session:
            rows = (
                session.query(
                    Purchase.vendor,
                    Purchase.supplier_order_reference,
                    func.min(Purchase.order_date).label('order_date'),
                    func.count(Purchase.id).label('line_count'),
                    func.sum(
                        case((Purchase.received_date.is_(None), 1), else_=0)
                    ).label('outstanding'),
                )
                .filter(
                    Purchase.supplier_order_reference.isnot(None),
                    Purchase.supplier_order_reference != '',
                )
                .group_by(Purchase.vendor, Purchase.supplier_order_reference)
                .all()
            )

        orders = [
            CapturedOrder(
                vendor=row.vendor,
                order_number=row.supplier_order_reference,
                order_date=row.order_date,
                line_count=int(row.line_count or 0),
                outstanding_count=int(row.outstanding or 0),
            )
            for row in rows
        ]
        # Sorted in Python rather than by the query: order_date is nullable, and
        # the two backends disagree about where NULLs sort. An order with no date
        # goes last either way.
        orders.sort(
            key=lambda o: (o.order_date is not None, o.order_date or datetime.min),
            reverse=True,
        )
        return orders

    def find_outstanding_purchases(self) -> List[Purchase]:
        """Every purchase not yet received, from every order and none (062).

        The Outstanding Products page: one list to receive a delivery day's
        boxes from, whichever orders they came on. A purchase with no order
        number is outstanding too and is included -- leaving it out would make
        the page a wrong answer to "what is still on its way?".

        Lines of one order sit together, oldest order first: the one that has
        waited longest is likeliest to be in today's box. Undated orders follow
        dated ones and purchases on no order come last. Sorted in Python, as
        :meth:`find_captured_orders` is, because the backends disagree about
        where NULLs sort.
        """
        with self._session() as session:
            purchases = (
                session.query(Purchase)
                .options(selectinload(Purchase.product))
                .filter(Purchase.received_date.is_(None))
                .all()
            )

        def position(purchase: Purchase):
            reference = (purchase.supplier_order_reference or '').strip()
            return (
                not reference,
                purchase.order_date is None,
                purchase.order_date or datetime.min,
                purchase.vendor or '',
                reference,
                purchase.id,
            )

        return sorted(purchases, key=position)

    def plan_outstanding_receipts(
        self, before: datetime, vendor: Optional[str] = None,
    ) -> OutstandingReceiptPlan:
        """The outstanding purchases a backfill sweep would mark received (042 FR-001).

        Reads and decides; writes nothing. Its counterpart
        :meth:`apply_outstanding_receipts` takes what this returns, so the rows
        the operator was shown are the rows that get written.

        A purchase is a candidate when it is outstanding, carries an order date,
        and was ordered strictly before the cutoff -- "before" means before, so
        an order placed *on* ``before`` is not swept. **Provenance is not part of
        the predicate** (FR-007): a hand-recorded outstanding purchase from 2023
        is the same wrong state as a captured one.

        Args:
            before: The cutoff. Required, and required of the caller too: an
                unbounded sweep of every outstanding purchase in the database
                has no legitimate use, and this date is the whole safety rail.
            vendor: Restrict to one vendor, matched case-insensitively with
                surrounding whitespace stripped -- the operator typing it is
                recalling a name, not reading one. ``None`` means every vendor.

        Returns:
            The plan. Empty is the ordinary "nothing to do" answer, not an error.
        """
        cleaned_vendor = (vendor or '').strip()

        with self._session() as session:
            outstanding = session.query(Purchase).filter(
                Purchase.received_date.is_(None)
            )
            if cleaned_vendor:
                outstanding = outstanding.filter(
                    func.lower(func.trim(Purchase.vendor)) == cleaned_vendor.lower()
                )

            rows = (
                outstanding.options(selectinload(Purchase.product))
                .filter(
                    Purchase.order_date.isnot(None),
                    Purchase.order_date < before,
                )
                .order_by(Purchase.order_date, Purchase.id)
                .all()
            )

            # A second small query rather than a branch on the rows above: the
            # cutoff cannot apply to a row with no date to compare, so undated
            # purchases never appear there to be counted (FR-006).
            undated_count = outstanding.filter(
                Purchase.order_date.is_(None)
            ).count()

            receipts = tuple(
                OutstandingReceipt(
                    purchase_id=row.id,
                    vendor=row.vendor,
                    order_date=row.order_date,
                    order_number=row.supplier_order_reference,
                    product_description=(
                        row.product.description if row.product is not None else None
                    ),
                    quantity=row.quantity,
                )
                for row in rows
            )

        return OutstandingReceiptPlan(receipts=receipts, undated_count=undated_count)

    def apply_outstanding_receipts(self, plan: OutstandingReceiptPlan) -> int:
        """Mark a planned sweep's purchases received, dated from their own orders.

        The retroactive half of the capture-time "this order has already arrived"
        tick (031 FR-024). Each purchase's ``received_date`` becomes its own
        ``order_date`` (042 FR-008) -- the rule ``_resolve_arrival_date`` already
        settled for a backfilled arrival, reused rather than restated, because a
        delivery from 2023 recorded as arriving today is wrong in exactly the way
        backfilling exists to avoid. Equal dates pass
        ``_validate_receipt_order`` by construction.

        **This deliberately does not do what receive_purchase does**, and that is
        the whole design rather than an omission. Four things stay put:

        * **No tracked count moves** (FR-009). Goods delivered two years ago have
          been consumed; adding them now would inflate every counted quantity in
          the catalog by years of consumption, and nothing would say which
          numbers were wrong.
        * **No count's age moves** (FR-010). Nobody counted anything -- the
          operator is at a terminal, not at the shelf.
        * **No manual low flag clears** (FR-011). A flag set last month is a
          statement about today's shelf.
        * **No quantity, price, notes or description is amended** (FR-012).

        ``capture_order_lines`` takes the same position for a line captured as
        already-arrived (031 FR-028) and reaches it the same way: by writing the
        column rather than calling :meth:`receive_purchase`. There it holds *by
        construction* -- a purchase born with a ``received_date`` never passes
        through that method. **Here it does not.** This is the first code that
        receives an already-existing purchase without going through
        ``receive_purchase``, so nothing but ``tests/unit/test_bulk_receive.py``
        will notice if a later refactor routes it back.

        The whole sweep lands or none of it does (FR-020): ``_session`` commits
        on success and rolls back on any exception.

        Args:
            plan: What :meth:`plan_outstanding_receipts` returned and the
                operator confirmed.

        Returns:
            How many purchases were written.
        """
        written = 0

        with self._session() as session:
            for purchase_id in plan.purchase_ids:
                purchase = session.query(Purchase).filter(
                    Purchase.id == purchase_id
                ).first()
                # Re-checked rather than trusted: the plan was read in an earlier
                # session, and an existing receipt is never overwritten (FR-002).
                if purchase is None or purchase.received_date is not None:
                    continue
                if purchase.order_date is None:
                    continue

                purchase.received_date = purchase.order_date
                written += 1

        if written:
            logger.info(
                f"Backfill sweep received {written} outstanding purchase(s), "
                f"each dated from its own order date"
            )
        return written

    def find_order_lines_for(self, vendor_name: str, order_number: str) -> List[Purchase]:
        """The purchases that make up one order, for any vendor.

        This is the whole of "open a captured order": there is no order record
        to load, only the purchases carrying its number. Derived rather than
        stored, so it cannot fall out of step with them -- it has nothing of its
        own to drift.

        One implementation since feature 029. ``find_order_lines`` and
        ``find_mcmaster_order_lines`` remain as the vendor-named entry points
        their callers and the regression suites use.
        """
        cleaned = (order_number or '').strip()
        if not cleaned:
            return []

        with self._session() as session:
            return (
                session.query(Purchase)
                .options(selectinload(Purchase.product))
                .filter(
                    Purchase.vendor == vendor_name,
                    Purchase.supplier_order_reference == cleaned,
                )
                .order_by(Purchase.id)
                .all()
            )

    def find_mcmaster_order_lines(self, order_number: str) -> List[Purchase]:
        """The purchases that make up one McMaster order (028 FR-027).

        Keyed by the Purchase Order string, because that is the only order
        identifier the operator can recognize or type.

        See :meth:`find_order_lines_for`.
        """
        return self.find_order_lines_for(MCMASTER_VENDOR, order_number)

    def find_order_lines(self, sales_order_number: str) -> List[Purchase]:
        """The purchases that make up one DigiKey order (024 FR-017).

        See :meth:`find_order_lines_for`.
        """
        return self.find_order_lines_for(DIGIKEY_VENDOR, sales_order_number)

    def find_mcmaster_receivable(self, part_number: str) -> List[Purchase]:
        """The outstanding McMaster lines a scanned part number names (FR-032).

        **Outstanding only** -- and that is the one place this deliberately
        differs from ``find_receivable`` next door, which includes received
        rows on purpose so it can tell "you already received this" apart from
        "this order has no such line" for a label that names an order.

        A bare part number names no order, so there is no such distinction to
        draw. An already-received part is simply a part the catalog holds, and
        falling through to today's behaviour is the right answer for it
        (FR-032b).

        Returns:
            The outstanding purchases, oldest first, each with its product
            loaded. Normally a list of one; longer when the same part is
            outstanding on two orders, and the caller must then ask rather than
            pick (FR-032a).
        """
        cleaned = (part_number or '').strip()
        if not cleaned:
            return []

        with self._session() as session:
            return (
                session.query(Purchase)
                .options(selectinload(Purchase.product))
                .filter(
                    Purchase.vendor == MCMASTER_VENDOR,
                    Purchase.vendor_item_id == cleaned,
                    Purchase.received_date.is_(None),
                )
                .order_by(Purchase.id)
                .all()
            )

    def find_receivable(
        self, sales_order_number: str, digikey_part_number: str,
    ) -> List[Purchase]:
        """The purchases a scanned bag label names (FR-019).

        A label's ``1K`` and ``P`` together identify one line of one order, so
        this is normally a list of one. It can be longer when the same part was
        ordered twice on one order, and the caller must then ask rather than pick
        (FR-026).

        **Received purchases are included**, deliberately. The caller needs to
        tell "you already received this" (FR-023) apart from "this order has no
        such line" (FR-024), and an outstanding-only filter collapses the two.
        """
        order_number = (sales_order_number or '').strip()
        part_number = (digikey_part_number or '').strip()
        if not order_number or not part_number:
            return []

        with self._session() as session:
            return (
                session.query(Purchase)
                .options(selectinload(Purchase.product))
                .filter(
                    Purchase.vendor == DIGIKEY_VENDOR,
                    Purchase.supplier_order_reference == order_number,
                    Purchase.vendor_item_id == part_number,
                )
                .order_by(Purchase.id)
                .all()
            )

    # -- DigiKey internals -------------------------------------------------

    def _digikey_part(self, digikey_client, part_number: str):
        """DigiKey's detail for one part, or None.

        **None is an ordinary state** (FR-041). A part DigiKey will not answer
        for costs that line its manufacturer, category and parametric detail,
        and nothing else: the line still captures on everything the order gave.
        Only a failed *order* read refuses a capture.

        This is the same split ``store_listing_images`` already makes for an
        unreachable image host, and for the same reason.
        """
        if digikey_client is None or not part_number:
            return None
        try:
            return digikey_client.get_part(part_number)
        except Exception as e:
            # Deliberately broad. Anything the client can raise -- not found,
            # throttled, unreachable -- means the same thing here: this line has
            # no extra detail, and that must not cost the operator the capture.
            logger.info(f"No DigiKey detail for {part_number}: {e}")
            return None

    def _digikey_product_by_identifier(
        self, session, id_type: IdentifierType, value: str, vendor: str = '',
    ) -> Optional[Product]:
        """Find a product by one identifier, inside a session already open.

        ``find_product_by_identifier`` opens its own session, which is no use
        from inside a transaction that has to stay open across the whole order.
        """
        if not value:
            return None
        row = (
            session.query(ProductIdentifier)
            .filter(
                ProductIdentifier.id_type == id_type.value,
                ProductIdentifier.value == value.strip(),
                ProductIdentifier.vendor == vendor,
            )
            .first()
        )
        return row.product if row is not None else None

    def _create_digikey_product(
        self, session, line, part, decision, claim_distributor: bool = True,
    ) -> Product:
        """Create the product one order line names, inside the open session.

        Deliberately not ``create_product``: that opens its own session, and the
        whole point of this path is that the order writes as one transaction.
        """
        description = self._validate_description(
            (decision.get('description') or '').strip()
            or (part.description if part else '')
            or line.description
        )

        product = Product(
            description=description,
            # The order response has no manufacturer name; this is the only
            # place it can come from (FR-040).
            manufacturer=_clean(part.manufacturer) if part else None,
            manufacturer_part_number=_clean(line.manufacturer_part_number),
            # **DigiKey's category is deliberately not carried across** (040
            # FR-001). It used to be, on the reasoning that a suggestion the
            # operator can override beats a blank. That reasoning had a hole:
            # `category_path` is free-form and the browsable tree is built from
            # the distinct values in use, so a vendor category left unchanged
            # even once *becomes* a branch of this workshop's taxonomy -- paid
            # for on the categories page, not in the one record nobody
            # revisits (issue #138). Uncategorized is an ordinary state, and it
            # is the state every other capture path already produces
            # (018 FR-013).
        )
        session.add(product)
        session.flush()

        session.add(ProductIdentifier(
            product_id=product.id,
            id_type=IdentifierType.INTERNAL.value,
            value=self._unique_internal_code(session),
            vendor='',
            validation_overridden=False,
        ))

        if line.manufacturer_part_number:
            self._add_digikey_identifier(
                session, product.id, IdentifierType.MPN,
                line.manufacturer_part_number,
            )
        if claim_distributor:
            self._add_digikey_identifier(
                session, product.id, IdentifierType.DISTRIBUTOR,
                line.digikey_part_number, vendor=DIGIKEY_VENDOR,
            )

        self._enrich_digikey_product(session, product, part)
        return product

    def _add_digikey_identifier(self, session, product_id, id_type, value, vendor=''):
        """Add one identifier, tolerating a value another product already holds.

        FR-008: a product's identity is its own row. A vendor that reuses an
        identifier must not merge two products or mutate the first, so a clash
        leaves the identifier off and says so -- the same thing
        ``create_product`` does.
        """
        try:
            self._add_identifier(
                session, product_id, id_type.value, value, vendor=vendor,
            )
        except DuplicateItemError as clash:
            logger.warning(
                f"Identifier {value!r} already belongs to product {clash.item_id}; "
                f"product {product_id} was created without it"
            )

    def _enrich_digikey_product(self, session, product, part) -> None:
        """Write DigiKey's part detail onto a product, filling gaps only.

        **A value the operator has already set wins.** Enrichment fills what is
        blank; it does not overwrite a manufacturer someone corrected. The same
        rule a captured listing's specifications already follow.

        **The category is not one of the gaps it fills** (040 FR-002), and that
        is an exclusion rather than an oversight. A manufacturer is a fact about
        the part, and a specification row is DigiKey's own reading kept as
        theirs; a category is a statement about where this workshop keeps the
        thing, and the browsable tree is built from the values products carry.
        Filling a blank category from a vendor therefore does not fill a gap --
        it adds a branch (issue #138).
        """
        if product is None or part is None:
            return

        if part.manufacturer and not product.manufacturer:
            product.manufacturer = part.manufacturer

        if not part.parameters:
            return

        existing = {
            normalized_row_name(row.name)
            for row in session.query(ProductSpecification)
            .filter(ProductSpecification.product_id == product.id)
            .all()
        }
        order = len(existing)
        for name, value in part.parameters:
            if normalized_row_name(name) in existing:
                # The operator's row wins and is not examined (FR-030).
                continue
            session.add(ProductSpecification(
                product_id=product.id, name=name, value=value, display_order=order,
            ))
            existing.add(normalized_row_name(name))
            order += 1

    def scan(self, raw: str) -> ScanResolution:
        """Classify a raw scan and resolve it in one step.

        Args:
            raw: The text exactly as the scanner or the operator produced it.

        Returns:
            A ScanResolution. Every well-formed scan gets one; nothing 404s.
        """
        return self.resolve_scan(classify(raw))

    def resolve_scan(self, classification: ScanClassification) -> ScanResolution:
        """Turn "what kind of thing is this?" into "what should happen next?".

        Four outcomes: the scan is a product we hold, a line of a captured
        DigiKey order waiting to be received, an offer to create a product with
        what was scanned already attached, or a search carrying the raw text. A
        scan that matches nothing is answered, not refused (FR-018, SC-008).

        **This said "three outcomes and no fourth" until feature 024.** The
        requirements it cited say that nothing dead-ends, and the fourth answer
        does not weaken that: the free-text rule below still always matches. What
        changed is that a bag from a captured order has a better answer than
        "here is the product" -- see the ECIA branch.

        Args:
            classification: The pure classifier's structural answer.

        A scanned JA ID is the exception to "which product is it": it names an
        inventory item, and is answered 'item' without a lookup (feature 067).

        Returns:
            A ScanResolution with outcome 'product', 'receive', 'create',
            'search' or 'item'.
        """
        kind = classification.kind

        if kind is ScanKind.JA_ID:
            return ScanResolution('item', classification)

        if kind in (ScanKind.INTERNAL, ScanKind.GTIN):
            id_type = (
                IdentifierType.INTERNAL if kind is ScanKind.INTERNAL else IdentifierType.GTIN
            )
            product = self.find_product_by_identifier(
                classification.value, id_type=id_type.value
            )
            if product is not None:
                return ScanResolution('product', classification, product=product)

            if kind is ScanKind.INTERNAL:
                # The label of a deleted product (077 FR-007). Not 'create': the
                # form cannot store an internal code, so it would file this one
                # as a part number and the label would still not scan.
                return ScanResolution('search', classification)

            return ScanResolution('create', classification, prefill={
                'identifier': classification.value,
                'id_type': id_type.value,
                'raw_scan': classification.raw,
            })

        if kind is ScanKind.ECIA:
            fields = classification.ecia_fields
            manufacturer_part_number = fields.get('1P', '')

            # A bag from a captured DigiKey order: 1K names the order and P names
            # the line within it (024 FR-019).
            #
            # **This runs before the MPN lookup below, and the order is
            # load-bearing.** Capturing an order creates products carrying these
            # part numbers, so the MPN lookup would match happily -- and a bag
            # for a part you have bought before would open the product page
            # instead of its receipt. That would satisfy FR-019 only for parts
            # you have never bought, which is exactly backwards.
            #
            # Nothing matching falls through to the behaviour below unchanged
            # (FR-024, FR-025).
            receivable = self.find_receivable(
                fields.get('1K', ''), fields.get('P', '')
            )
            if receivable:
                return ScanResolution(
                    'receive', classification, purchases=receivable
                )

            if manufacturer_part_number:
                product = self.find_product_by_identifier(
                    manufacturer_part_number, id_type=IdentifierType.MPN.value
                )
                if product is not None:
                    return ScanResolution('product', classification, product=product)

            # Every extracted value goes into the draft, and every one of them
            # stays editable (FR-017) -- values were never coerced on the way in.
            prefill = {
                'identifier': manufacturer_part_number or fields.get('P', ''),
                'id_type': IdentifierType.MPN.value,
                'raw_scan': classification.raw,
            }
            for key, target in (
                ('1P', 'manufacturer_part_number'),
                ('P', 'distributor_part_number'),
                ('Q', 'quantity'),
                ('K', 'order_reference'),
                ('1K', 'supplier_order_reference'),
                ('9D', 'date_code'),
                ('10D', 'date_code_alt'),
            ):
                if fields.get(key):
                    prefill[target] = fields[key]

            return ScanResolution('create', classification, prefill=prefill)

        # FREE_TEXT.
        #
        # **This lookup comes first, and the precedence is load-bearing.** A
        # McMaster bag carries a bare part number and nothing else, and
        # capturing an order creates products carrying those part numbers as
        # vendor-scoped identifiers -- so the lookup below would match happily
        # and open the *product page* for a part you have bought before, while
        # working correctly only for parts you never had. That is exactly
        # backwards, and it is the trap the ECIA branch above already documents.
        receivable = self.find_mcmaster_receivable(classification.value)
        if receivable:
            return ScanResolution(
                'receive', classification, purchases=receivable
            )

        # Rule 4 lives here rather than in the classifier: a vendor
        # item id such as an ASIN has no distinguishing shape, so the only way to
        # recognize one is to look it up.
        for id_type in VENDOR_SCOPED_TYPES:
            product = self.find_product_by_identifier(
                classification.value, id_type=id_type.value
            )
            if product is not None:
                return ScanResolution(
                    'product',
                    ScanClassification(
                        kind=ScanKind.VENDOR,
                        value=classification.value.strip(),
                        raw=classification.raw,
                    ),
                    product=product,
                )

        return ScanResolution('search', classification)

    def _add_identifier(
        self,
        session,
        product_id: int,
        id_type: str,
        value: str,
        vendor: Optional[str] = None,
        override: bool = False,
    ) -> ProductIdentifier:
        """Validate, normalize and insert one identifier inside an open session."""
        identifier_type = self._validate_identifier_type(id_type)
        vendor = _clean(vendor) or ''

        if identifier_type in VENDOR_SCOPED_TYPES and not vendor:
            raise ValidationError(
                f"{identifier_type.value} identifiers require a vendor -- a vendor's "
                f"item id is only meaningful within that vendor",
                field='vendor'
            )

        normalized, overridden = self._normalize_identifier_value(
            identifier_type, value, override
        )

        existing = session.query(ProductIdentifier).filter(
            ProductIdentifier.id_type == identifier_type.value,
            ProductIdentifier.value == normalized,
            ProductIdentifier.vendor == vendor,
        ).first()
        if existing is not None:
            if existing.product_id == product_id:
                return existing
            # Not a ValidationError: the operator's input is fine, it is the
            # catalog that already has a claim on this value. Callers treat the
            # two cases differently.
            raise DuplicateItemError(
                f"Identifier {normalized} already belongs to product {existing.product_id}",
                item_id=str(existing.product_id),
                duplicate_field='value',
            )

        identifier = ProductIdentifier(
            product_id=product_id,
            id_type=identifier_type.value,
            value=normalized,
            vendor=vendor,
            validation_overridden=overridden,
        )
        session.add(identifier)
        return identifier

    def _normalize_identifier_value(
        self, identifier_type: IdentifierType, value: str, override: bool
    ) -> tuple:
        """Return the storable form of an identifier value and its override flag."""
        if not isinstance(value, str) or not value.strip():
            raise ValidationError("Identifier value is required", field='value')

        raw = value.strip()

        if identifier_type is IdentifierType.GTIN:
            # An all-zero key is what a wedge emits on a no-read. It is never a
            # trade item, so there is no override for it (FR-010).
            if gtin_utils.is_all_zero(raw):
                raise ValidationError(
                    "That barcode reads as all zeros, which is a scanner no-read "
                    "rather than a product. Rescan it.",
                    field='value', value=raw
                )

            key = gtin_utils.normalize_and_validate(raw)
            if key is not None:
                return key, False

            if not override:
                raise ValidationError(
                    f"{raw} is not a valid barcode (wrong length or bad check digit). "
                    f"Store it anyway only if you mean to.",
                    field='value', value=raw
                )

            # Keep the operator's value as they gave it, normalized to the
            # 14-digit key when the shape allows -- and record that they meant it.
            return gtin_utils.normalize(raw) or raw, True

        if identifier_type is IdentifierType.INTERNAL:
            if not internal_id_utils.is_internal_id(raw):
                raise ValidationError(
                    "Internal codes are generated by this system, not entered by hand",
                    field='value', value=raw
                )
            return internal_id_utils.normalize_internal_id(raw), False

        if len(raw) > 128:
            raise ValidationError(
                f"Identifier value is longer than 128 characters", field='value', value=raw
            )

        return raw, False

    def _unique_internal_code(self, session) -> str:
        """Generate an internal code that is not already in use."""
        for _ in range(10):
            candidate = internal_id_utils.generate_internal_id()
            clash = session.query(ProductIdentifier).filter(
                ProductIdentifier.id_type == IdentifierType.INTERNAL.value,
                ProductIdentifier.value == candidate,
            ).first()
            if clash is None:
                return candidate

        # 32^10 values and ten tries: reaching here means something is wrong with
        # the generator, and silently reusing a code would be worse than failing.
        raise ValidationError("Could not generate an unused internal product code")

    # -- Tags --------------------------------------------------------------

    def set_tags(self, product_id: int, names: List[str]) -> Product:
        """Replace a product's tags, creating any that are new (FR-031).

        Args:
            product_id: The product.
            names: The tag names it should end up with. Created inline the same
                way categories are -- there is no setup step.

        Returns:
            The updated Product.

        Raises:
            ItemNotFoundError: If the product does not exist.
        """
        with self._session() as session:
            product = session.query(Product).options(
                selectinload(Product.tags)
            ).filter(Product.id == product_id).first()
            if product is None:
                raise ItemNotFoundError(
                    f"Product {product_id} not found", item_id=str(product_id)
                )

            wanted = {
                _clean(name).lower() for name in (names or []) if _clean(name)
            }

            for tag in list(product.tags):
                if tag.name not in wanted:
                    product.tags.remove(tag)

            for name in wanted:
                self._attach_tag(session, product, name)

        return self.get_product(product_id)

    def list_tags(self, prefix: Optional[str] = None) -> List[str]:
        """Every tag name in use, for the filter and the inline-create datalist.

        Args:
            prefix: Optionally narrow to tags starting with this.

        Returns:
            Tag names, alphabetically.
        """
        with self._session() as session:
            query = session.query(Tag.name)
            cleaned = _clean(prefix)
            if cleaned:
                query = query.filter(Tag.name.like(f"{cleaned.lower()}%"))
            return [row[0] for row in query.order_by(Tag.name).all()]

    # -- Specification vocabulary -------------------------------------------

    def list_specification_names(self, prefix: Optional[str] = None) -> List[str]:
        """Every specification name in use, plus the keys the taxonomy pins.

        For the name datalists (FR-019). The keys are offered before any product
        carries them (025 SC-010) for a sharper reason than categories are:
        ``rename_category`` and ``rename_tag`` exist and there is no
        ``rename_specification``, so ``Thread`` beside ``Thread Size`` cannot be
        repaired in bulk once both are in use. Prevention at the point of typing
        is the only mechanism there is.

        The prefix is applied in Python because half the candidates are not
        rows. ``_dedupe_fold_case`` then keeps one spelling per folded name,
        and its sort makes that the record's spelling rather than a lowercase
        variant somebody typed -- which is the one worth keeping.

        Args:
            prefix: Optionally narrow to names starting with this,
                case-insensitively.

        Returns:
            The distinct names, sorted case-insensitively.
        """
        candidates = list(
            self._distinct_specification_column(ProductSpecification.name, None)
        ) + list(catalog_taxonomy.specification_keys())

        cleaned = _clean(prefix)
        if cleaned:
            lowered = cleaned.lower()
            candidates = [
                name for name in candidates if name.lower().startswith(lowered)
            ]

        return _dedupe_fold_case(candidates)

    def list_specification_values(
        self, name: str, prefix: Optional[str] = None
    ) -> List[str]:
        """Every value recorded under one specification name (FR-020).

        Args:
            name: The specification name, matched whole and case-insensitively --
                the same way the filter matches it.
            prefix: Optionally narrow the values.

        Returns:
            The distinct values, sorted case-insensitively. A blank or
            unrecorded name returns ``[]``: an unknown name is an ordinary
            state, because the operator is mid-word.
        """
        cleaned_name = _clean(name)
        if not cleaned_name:
            return []

        return self._distinct_specification_column(
            ProductSpecification.value,
            prefix,
            scope=func.lower(ProductSpecification.name) == cleaned_name.lower(),
        )

    def _distinct_specification_column(
        self, column, prefix: Optional[str], scope=None
    ) -> List[str]:
        """The distinct values of one specification column, for a datalist.

        Both vocabulary readers are this same shape -- open a session, narrow by
        an optional case-insensitive prefix, fold-case dedupe -- and differ only
        in the column and whether the rows are scoped to one name.

        Args:
            column: The ProductSpecification column to read.
            prefix: Optionally narrow to values starting with this.
            scope: An optional extra filter clause.

        Returns:
            The distinct values, sorted and deduplicated case-insensitively.
        """
        with self._session() as session:
            query = session.query(column)
            if scope is not None:
                query = query.filter(scope)

            cleaned = _clean(prefix)
            if cleaned:
                query = query.filter(func.lower(column).like(
                    f"{_escape_like(cleaned.lower())}%", escape='\\'
                ))

            return _dedupe_fold_case(row[0] for row in query.all())

    # -- Categories --------------------------------------------------------

    def list_categories(self, prefix: Optional[str] = None) -> List[str]:
        """Every category path in use, plus every branch the taxonomy names.

        There is still no categories table: a category is a string on a product,
        so an occupied category is the distinct set of those strings. What the
        taxonomy adds is the branches nobody has filed into yet (025 FR-012) --
        otherwise the first product into each of them gets typed by hand, which
        is where two spellings of one category come from.

        Listing a branch creates nothing, and a path in use that the taxonomy
        does not name is never dropped (025 FR-017). A path that is both offered
        and occupied appears once, because the union is a set (025 FR-018).

        The subtree filter is applied in Python rather than as a LIKE. Half the
        candidates are not rows, and ``is_descendant`` is the same
        segment-boundary rule the SQL encodes -- without the collation's
        case and accent folding, which ``rename_category`` documents as a source
        of false matches.

        Args:
            prefix: Optionally narrow to a subtree.

        Returns:
            Distinct category paths, alphabetically.
        """
        with self._session() as session:
            rows = session.query(Product.category_path).filter(
                Product.category_path.isnot(None)
            ).distinct().all()

        paths = {row[0] for row in rows} | set(catalog_taxonomy.category_paths())

        ancestor = category_utils.canonical(prefix)
        if ancestor is not None:
            paths = {
                path for path in paths
                if category_utils.is_descendant(path, ancestor)
            }

        return sorted(paths)

    def category_tree(self) -> List[Dict[str, Any]]:
        """Every category, with how many products sit directly in each.

        The union of the paths products carry and the branches the taxonomy
        names, so the page shows the tree rather than the subset of it that
        happens to be occupied.

        ``count`` is 0 for a branch on offer that nobody has filed into, which
        was previously an entry that could not exist. ``in_taxonomy`` is False
        for a path somebody typed that the record does not name -- legitimate
        (025 FR-015), and the only thing that makes that divergence visible
        (025 FR-019).

        ``subtree_count`` is what a caller must gate a rename control on, and
        it is deliberately not ``count``. ``rename_category`` rewrites every
        product at *or under* the path and refuses only when that whole set is
        empty -- so a parent branch holding nothing directly, with an occupied
        child, renames perfectly well and carries the child with it. Gating on
        ``count`` would hide the control for most of the parents a taxonomy
        adds, because filing happens at the leaves.

        Args:
            None.

        Returns:
            One entry per category path: its path, its depth, its name, its
            direct product count, the count at or under it, and whether the
            taxonomy names it.
        """
        with self._session() as session:
            rows = session.query(
                Product.category_path, func.count(Product.id)
            ).filter(
                Product.category_path.isnot(None)
            ).group_by(Product.category_path).all()

        counts = {path: count for path, count in rows}
        taxonomy = set(catalog_taxonomy.category_paths())

        def subtree_total(path: str) -> int:
            """Products at or under ``path`` -- the set a rename would move."""
            return sum(
                occupants for occupied, occupants in counts.items()
                if category_utils.is_descendant(occupied, path)
            )

        return [
            {
                'path': path,
                'depth': len(category_utils.segments(path)),
                'name': category_utils.segments(path)[-1],
                'count': counts.get(path, 0),
                'subtree_count': subtree_total(path),
                'in_taxonomy': path in taxonomy,
            }
            for path in sorted(set(counts) | taxonomy)
        ]

    def _subtree_clause(self, path: str):
        """The pair of conditions that select a category and everything under it.

        Equality plus the escaped LIKE, which is what makes the boundary the
        separator: ``elctronics-surplus`` is a different category from
        ``elctronics`` and neither condition matches it.
        """
        return or_(
            Product.category_path == path,
            Product.category_path.like(
                category_utils.descendant_like_pattern(path), escape='\\'
            ),
        )

    def rename_category(self, old_path: str, new_path: str) -> Dict[str, Any]:
        """Rename a category, carrying its sub-categories and their products.

        A category has no row of its own -- it is a materialized path on the
        product -- so a rename is a prefix rewrite across a set of products.
        Every check runs before any write, and a refusal raises, which the
        session context manager turns into a rollback: a refused rename leaves
        every product exactly as it was (FR-007).

        Args:
            old_path: The category to rename, as displayed. Canonicalized.
            new_path: What it becomes. Canonicalized.

        Returns:
            ``{'from', 'to', 'products', 'categories'}`` -- the canonical forms
            actually applied, the number of rows rewritten, and the number of
            distinct paths rewritten.

        Raises:
            ValidationError: On any refusal, naming the specific obstruction.
        """
        source = category_utils.canonical(old_path)
        target = category_utils.canonical(new_path)

        if source is None:
            raise ValidationError(
                "There is no category to rename -- the current name is blank.",
                field='category_path', value=old_path
            )
        if target is None:
            raise ValidationError(
                "A rename needs a new name; blank is not a category.",
                field='category_path', value=new_path
            )
        if source == target:
            raise ValidationError(
                f'Nothing to rename: "{old_path}" and "{new_path}" are already the '
                f'same category ("{source}") -- capitalization and spacing do not '
                f'distinguish two categories.',
                field='category_path', value=target
            )
        # Checked after equality purely so the equal case gets the clearer
        # message; self-nesting would otherwise subsume it.
        if category_utils.would_nest_within(target, source):
            raise ValidationError(
                f'"{target}" sits inside "{source}", so the rename would put the '
                f'category inside itself.',
                field='category_path', value=target
            )

        with self._session() as session:
            in_source = self._subtree_clause(source)

            # Rows the *database* puts in the source subtree. Its collation folds
            # case and accents (utf8mb4_unicode_ci resolves to ...uca1400_ai_ci on
            # MariaDB 11), so this can sweep in paths that are a different
            # category to us: "café" is not "cafe", however the server compares
            # them. Everything downstream works from the Python-side split.
            candidates = session.query(Product).filter(in_source).all()
            products = [
                product for product in candidates
                if category_utils.is_descendant(product.category_path, source)
            ]
            folded = [
                product for product in candidates
                if not category_utils.is_descendant(product.category_path, source)
            ]

            # A collision is a category at or under the target that is not part
            # of the subtree being moved. The exclusion is load-bearing:
            # renaming "a" to "b" when "a/b" exists must succeed, because "a/b"
            # is coming along and becomes "b/b".
            collision = session.query(Product.category_path).filter(
                self._subtree_clause(target),
                ~in_source,
            ).first()
            collision_path = collision[0] if collision is not None else None

            # The query above cannot see a folded row: `~in_source` excluded it,
            # because the database thinks it *is* the source. Renaming onto one
            # would merge two genuinely distinct categories, which FR-004 refuses.
            if collision_path is None:
                for product in folded:
                    if category_utils.is_descendant(product.category_path, target):
                        collision_path = product.category_path
                        break

            if collision_path is not None:
                raise ValidationError(
                    f'"{collision_path}" already exists. Renaming does not merge '
                    f'categories, so this rename is refused (FR-004).',
                    field='category_path', value=target
                )

            # The deepest descendant is the one at risk when a short parent gets
            # a long new name, and it is not the row the operator is looking at
            # -- so the limit is checked across the subtree, not at the renamed
            # level. Over-length is a rejection, never a truncation.
            rewritten = []
            for product in products:
                candidate = category_utils.rename_descendant(
                    product.category_path, source, target
                )
                if len(candidate) > MAX_CATEGORY_PATH_LENGTH:
                    raise ValidationError(
                        f'"{candidate}" would be longer than '
                        f'{MAX_CATEGORY_PATH_LENGTH} characters.',
                        field='category_path', value=candidate
                    )
                rewritten.append((product, candidate))

            if not products:
                raise ValidationError(
                    f'There is no category "{source}" to rename.',
                    field='category_path', value=source
                )

            distinct_paths = {product.category_path for product, _ in rewritten}
            for product, candidate in rewritten:
                product.category_path = candidate

            report = {
                'from': source,
                'to': target,
                'products': len(rewritten),
                'categories': len(distinct_paths),
            }

        logger.info(
            f"Renamed category {source!r} to {target!r}: "
            f"{report['products']} products across {report['categories']} categories"
        )
        return report

    def rename_tag(self, old_name: str, new_name: str) -> Dict[str, Any]:
        """Rename a tag, merging into the target when the target already exists.

        Args:
            old_name: The tag to rename. Trimmed and lowercased, as
                ``_attach_tag`` already does.
            new_name: What it becomes, or the tag to merge into.

        Returns:
            ``{'from', 'to', 'merged', 'products'}``. ``products`` counts the
            products that gained the survivor because of this call, which for a
            merge excludes those that already carried both.

        Raises:
            ValidationError: On any refusal.
        """
        source = (_clean(old_name) or '').lower()
        target = (_clean(new_name) or '').lower()

        if not source:
            raise ValidationError(
                "There is no tag to rename -- the current name is blank.",
                field='tag', value=old_name
            )
        if not target:
            raise ValidationError(
                "A rename needs a new name; a tag cannot be blank.",
                field='tag', value=new_name
            )
        if source == target:
            raise ValidationError(
                f'Nothing to rename: tags are stored lowercase, so "{old_name}" and '
                f'"{new_name}" are already the same tag ("{source}").',
                field='tag', value=target
            )
        if len(target) > MAX_TAG_LENGTH:
            raise ValidationError(
                f"Tag is longer than {MAX_TAG_LENGTH} characters",
                field='tag', value=target
            )

        with self._session() as session:
            # Load each product's own tags alongside the source's products: the
            # merge branch asks every one of them whether it already carries the
            # survivor, and Product.tags is lazy, so without this the membership
            # check costs a SELECT per product.
            tag = session.query(Tag).options(
                selectinload(Tag.products).selectinload(Product.tags)
            ).filter(Tag.name == source).first()
            if tag is None:
                raise ValidationError(
                    f'There is no tag "{source}" to rename.',
                    field='tag', value=source
                )

            # The stored name can differ from what was typed: the lookup above
            # matched under the database's collation, which folds case *and*
            # accents (utf8mb4_unicode_ci resolves to ...uca1400_ai_ci on
            # MariaDB 11). Compare the stored name to decide "nothing to do",
            # because "würth" -> "wurth" is a real rename that Python sees and
            # SQL does not.
            if tag.name == target:
                raise ValidationError(
                    f'Nothing to rename: the tag is already "{target}".',
                    field='tag', value=target
                )

            survivor = session.query(Tag).options(
                selectinload(Tag.products)
            ).filter(Tag.name == target).first()

            # Same folding, one step further: a lookup for "wurth" comes back
            # with the "würth" row itself. That is not a second tag to merge
            # into -- treating it as one would move nothing and then delete the
            # only row, taking every association with it.
            if survivor is not None and survivor.id == tag.id:
                survivor = None

            if survivor is None:
                # A free name: the associations are already right, only the
                # label is wrong.
                moved = len(tag.products)
                tag.name = target
                merged = False
            else:
                # product_tags' composite primary key makes a duplicate
                # association impossible, but inserting one raises rather than
                # succeeding -- so a product already carrying both has to be
                # skipped, which is the no-op FR-010 requires. Deleting the
                # source takes its remaining associations with it via cascade.
                moved = 0
                for product in list(tag.products):
                    if survivor not in product.tags:
                        product.tags.append(survivor)
                        moved += 1
                session.delete(tag)
                merged = True

        logger.info(
            f"{'Merged' if merged else 'Renamed'} tag {source!r} "
            f"{'into' if merged else 'to'} {target!r}: {moved} products"
        )
        return {'from': source, 'to': target, 'merged': merged, 'products': moved}

    def tag_list_with_counts(self) -> List[Dict[str, Any]]:
        """Every tag with how many products carry it, for the tags page.

        Args:
            None.

        Returns:
            ``[{'id', 'name', 'count'}]``, alphabetically by name. A tag carried
            by nothing is included with a count of 0 -- an orphaned tag is
            exactly the debris the page exists to reveal.
        """
        with self._session() as session:
            rows = (
                session.query(Tag.id, Tag.name, func.count(ProductTag.product_id))
                .outerjoin(ProductTag, ProductTag.tag_id == Tag.id)
                .group_by(Tag.id, Tag.name)
                .order_by(Tag.name)
                .all()
            )

        return [
            {'id': tag_id, 'name': name, 'count': count}
            for tag_id, name, count in rows
        ]

    def _attach_tag(self, session, product: Product, name: str) -> Optional[Tag]:
        """Attach a tag to a product, creating the tag if it is new."""
        cleaned = _clean(name)
        if not cleaned:
            return None

        normalized = cleaned.lower()
        if len(normalized) > MAX_TAG_LENGTH:
            raise ValidationError(
                f"Tag is longer than {MAX_TAG_LENGTH} characters",
                field='tag', value=normalized
            )

        tag = session.query(Tag).filter(Tag.name == normalized).first()
        if tag is None:
            tag = Tag(name=normalized)
            session.add(tag)
            session.flush()

        if tag not in product.tags:
            product.tags.append(tag)

        return tag

    # -- Validation --------------------------------------------------------

    def _validate_description(self, description: Any) -> str:
        """A product with no description cannot be identified, which is the point"""
        if not isinstance(description, str) or not description.strip():
            raise ValidationError("Description is required", field='description')

        cleaned = description.strip()
        if len(cleaned) > MAX_DESCRIPTION_LENGTH:
            raise ValidationError(
                f"Description is longer than {MAX_DESCRIPTION_LENGTH} characters",
                field='description'
            )
        return cleaned

    def _validate_specifications(
        self, entries: Optional[List[Dict[str, str]]]
    ) -> List[Dict[str, str]]:
        """The one definition of a valid specification list (FR-004..FR-009).

        Called by both ``create_product`` and ``update_product`` so the two
        cannot drift.

        Args:
            entries: The submitted list of ``{'name', 'value'}`` dicts, or None.

        Returns:
            The surviving entries, trimmed, in the order given. The caller
            assigns ``display_order`` from the index, so a dropped blank row
            leaves no gap.

        Raises:
            ValidationError: For a half-filled entry, an over-long name, or a
                duplicate name within the submitted list.
        """
        if entries is None:
            entries = []
        # A str is iterable, so without this the old contract -- specifications
        # as one block of text -- would be walked character by character and
        # crash on the first one. POST /api/products passes whatever a client
        # sends straight through, and that client has no way to know the shape
        # changed, so it has to be refused as a ValidationError (a 400) rather
        # than an AttributeError (a 500).
        if isinstance(entries, (str, bytes)) or not isinstance(entries, (list, tuple)):
            raise ValidationError(
                "Specifications must be a list of {name, value} entries",
                field='specifications', value=str(entries)[:100]
            )

        surviving: List[Dict[str, str]] = []
        seen: Dict[str, str] = {}

        for entry in entries:
            if not isinstance(entry, dict):
                raise ValidationError(
                    "Each specification must be an object with a name and a "
                    f"value; got {type(entry).__name__}",
                    field='specifications', value=str(entry)[:100]
                )

            name = _clean(entry.get('name')) or ''
            value = _clean(entry.get('value')) or ''

            if not name and not value:
                # An untouched row on the form is not an error (FR-009).
                continue

            if not name:
                raise ValidationError(
                    f'Specification value "{value}" has no name.',
                    field='specifications', value=value
                )
            if not value:
                raise ValidationError(
                    f'Specification "{name}" has no value.',
                    field='specifications', value=name
                )
            if len(name) > MAX_SPECIFICATION_NAME_LENGTH:
                raise ValidationError(
                    f"Specification name is longer than "
                    f"{MAX_SPECIFICATION_NAME_LENGTH} characters",
                    field='specifications', value=name
                )

            # Compared in Python, never in SQL: the deployed collation also folds
            # accents and would call "Volt" and "Vôlt" one name, where FR-004
            # speaks only of case and whitespace.
            key = name.lower()
            if key in seen:
                raise ValidationError(
                    f'Specification "{name}" is recorded twice -- '
                    f'"{seen[key]}" is already used on this product.',
                    field='specifications', value=name
                )
            seen[key] = name

            surviving.append({'name': name, 'value': value})

        return surviving

    def _validate_category_path(self, category_path: Any) -> Optional[str]:
        """Normalize a category path; over-length is a rejection, not a truncation"""
        normalized = category_utils.canonical(category_path)
        if normalized is not None and len(normalized) > MAX_CATEGORY_PATH_LENGTH:
            raise ValidationError(
                f"Category path is longer than {MAX_CATEGORY_PATH_LENGTH} characters",
                field='category_path', value=normalized
            )
        return normalized

    def _validate_quantity(self, quantity: Any) -> Optional[int]:
        """None means not tracked, which is the default and not an error"""
        if quantity is None or quantity == '':
            return None

        try:
            value = whole_number(quantity)
        except (TypeError, ValueError):
            raise ValidationError(
                f"Quantity must be a whole number: {quantity!r}", field='quantity'
            )

        if value < 0:
            raise ValidationError("Quantity cannot be negative", field='quantity')
        return value

    def _validate_reorder_threshold(
        self, threshold: Any, quantity: Optional[int]
    ) -> Optional[int]:
        """A threshold with nothing to compare against is meaningless (FR-026)"""
        if threshold is None or threshold == '':
            return None

        try:
            value = whole_number(threshold)
        except (TypeError, ValueError):
            raise ValidationError(
                f"Reorder threshold must be a whole number: {threshold!r}",
                field='reorder_threshold'
            )

        if value < 0:
            raise ValidationError("Reorder threshold cannot be negative", field='reorder_threshold')
        if quantity is None:
            raise ValidationError(
                "A reorder threshold only means something for a product whose "
                "quantity is tracked",
                field='reorder_threshold'
            )
        return value

    def _validate_identifier_type(self, id_type: Any) -> IdentifierType:
        """Map a string onto the enum, or say what the valid values are"""
        if isinstance(id_type, IdentifierType):
            return id_type
        try:
            return IdentifierType(str(id_type).upper())
        except ValueError:
            valid = ', '.join(t.value for t in IdentifierType)
            raise ValidationError(
                f"Unknown identifier type {id_type!r}. Valid types: {valid}",
                field='id_type', value=str(id_type)
            )


def _parse_datetime(value: Any, field: str) -> Optional[datetime]:
    """Accept a datetime, an ISO string or a date input's YYYY-MM-DD.

    Order and receipt dates are the operator's wall clock, stored naive (see
    ``app/utils/clock.py``), so a value carrying an offset (``Z``, ``+02:00``)
    is converted to local time and its offset dropped.
    """
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return _local_naive(value)

    text = str(value).strip()
    for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue

    try:
        return _local_naive(datetime.fromisoformat(text))
    except ValueError:
        raise ValidationError(f"Not a date: {value!r}", field=field)


def _refuse_slash_in_order_number(number: Optional[str], field: str) -> None:
    """Refuse an order number holding ``/``.

    Orders are addressed as ``/api/orders/<vendor>/<number>``, and ``%2F`` is
    decoded before routing, so such an order could never be addressed again.
    """
    if number and '/' in number:
        raise ValidationError(
            f"An order number cannot contain '/': {number!r}", field=field
        )


def _local_naive(value: datetime) -> datetime:
    """``value`` on the local wall clock without an offset; naive values as given."""
    if value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)


def _keep_time_if_same_day(
    new: Optional[datetime], stored: Optional[datetime]
) -> Optional[datetime]:
    """A date typed into a date field, without losing the stored time of day.

    The edit screens offer a date, and a capture may have stored a time. Saving
    a form whose date was left alone must not truncate it -- which could also
    make an untouched same-day receipt appear to precede its order (061 R7).
    Only a bare date is read that way; a value carrying its own time is meant.
    """
    if (
        new is not None and stored is not None
        and new.date() == stored.date() and new.time() == datetime.min.time()
    ):
        return stored
    return new


def _clean(value: Any) -> Optional[str]:
    """Strip a free-text field, turning blank into None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# "Not given", where None is a value a caller may give on purpose.
_ABSENT = object()


def _receipt_lines(purchase_ids: Iterable[Any]) -> List[Dict[str, int]]:
    """The web pages' ticked ids as receipt lines with no options.

    One line per distinct id, in id order, as the pages have always been
    received; an id that is not a number is refused with their message.
    """
    try:
        ids = {int(pid) for pid in purchase_ids}
    except (TypeError, ValueError):
        raise ValidationError("Not a purchase id", field='purchase_id')
    return [{'purchase_id': pid} for pid in sorted(ids)]


def _line_refusal(
    index: int, refusal: ValidationError, field: Optional[str] = None
) -> ValidationError:
    """A line's refusal, addressed to the line (072 R5).

    ``"Line N: <message>"`` with field ``lines[i].<field>``: N is the line's
    1-based position in the request, i its 0-based index. The message after
    the prefix is the service's own, so it is the web form's wording.
    """
    named = field if field is not None else refusal.field
    return ValidationError(
        f"Line {index + 1}: {refusal.message}",
        field=f"lines[{index}].{named}" if named else f"lines[{index}]",
        value=refusal.value,
    )


def _refuse_unknown_keys(given: Dict[str, Any], allowed: Iterable[str], what: str,
                         prefix: str = '') -> None:
    """Refuse keys a caller's dict should not carry, naming them (072).

    The API and MCP pass request dictionaries straight through; a misspelt
    key silently ignored would be a value the caller believes was stored.
    """
    unknown = sorted(set(given) - set(allowed))
    if unknown:
        raise ValidationError(
            f"Unknown {what} field(s): {', '.join(unknown)}", field=f'{prefix}{unknown[0]}'
        )


def purchase_line(purchase: Purchase, attachment_count: int = 0) -> Dict[str, Any]:
    """One purchase as an OrderLine (072 data-model.md).

    Read inside the session that loaded the purchase with its product and the
    product's identifiers. Money is Decimal and dates are datetime; the API
    and MCP layers render them.

    Returns:
        ``{purchase_id, line_number, product: {product_id, code, description},
        quantity, unit_price, pack_size, pack_price, bundle_label, vendor,
        order_number, order_reference, vendor_item_id, listing_title,
        listing_url, notes, order_date, received_date, attachment_count}``.
    """
    product = purchase.product
    return {
        'purchase_id': purchase.id,
        'line_number': purchase.order_line_number,
        'product': {
            'product_id': product.id,
            'code': product.internal_code,
            'description': product.description,
        } if product is not None else None,
        'quantity': purchase.quantity,
        'unit_price': purchase.unit_price,
        'pack_size': purchase.pack_size,
        'pack_price': purchase.pack_price,
        'bundle_label': purchase.bundle_label,
        'vendor': purchase.vendor,
        'order_number': purchase.supplier_order_reference,
        'order_reference': purchase.order_reference,
        'vendor_item_id': purchase.vendor_item_id,
        'listing_title': purchase.listing_title,
        'listing_url': purchase.listing_url,
        'notes': purchase.notes,
        'order_date': purchase.order_date,
        'received_date': purchase.received_date,
        'attachment_count': attachment_count,
    }


def _order_details_dict(row: Optional[OrderDetails]) -> Optional[Dict[str, Any]]:
    """An order's order-level data, or None when it has none (072 D1)."""
    if row is None:
        return None
    return {
        'total': row.total,
        'shipping': row.shipping,
        'tax': row.tax,
        'fees': row.fees,
        'notes': row.notes,
        'bundles': [{'label': bundle.label, 'price': bundle.price} for bundle in row.bundles],
    }


def _as_int(value: Any) -> Optional[int]:
    """Read an id off a form field, treating anything unreadable as absent.

    A decision field carries an id the page itself put there. If it comes back
    as something else, the safe reading is that no decision was made -- which
    re-asks the question rather than acting on a value nobody chose.
    """
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fold(value: Optional[str]) -> str:
    """Case-fold and trim, for comparisons that must mean one thing everywhere."""
    return (value or '').strip().casefold()


def _is_barcode_row_name(name: Optional[str]) -> bool:
    """Whether a specification row's name means "this value is a barcode".

    016 FR-001: case and whitespace are folded, so ``upc``, ``UPC `` and ``Upc``
    are one name. The comparison is against the **whole** folded name and not a
    substring: ``Manufacturer UPC`` and ``UPC Code`` are not ``UPC`` rows. A
    feature that promised six names should promote six names, and this runs with
    nobody watching.

    The fold itself lives in ``models.normalized_row_name``, shared with 019's
    part-number names so the two lists cannot drift apart.
    """
    return normalized_row_name(name) in BARCODE_ROW_NAMES


def _corroborates(product: Product, manufacturer: Any, part_number: Any) -> bool:
    """Whether a capture's own evidence agrees with the product it matched.

    Both values are required (FR-019). A manufacturer name matches across a
    vendor's entire catalog and a bare part number collides between
    manufacturers, so only the pair is evidence. A matched product carrying no
    manufacturer can never corroborate, which falls out: a truthy manufacturer
    cannot fold to the empty string.

    **Compared in Python, deliberately.** This is the one comparison in capture
    that acts without asking the operator, and the deployed collation folds
    accents where SQLite folds nothing -- so as a WHERE clause it would mean two
    different things to the two test suites, and the suite that could not see the
    difference is the one that runs on every commit. Case folding only: `Wurth`
    and `Wuerth` are not reliably one manufacturer.
    """
    made_by = _clean(manufacturer)
    number = _clean(part_number)
    if not made_by or not number:
        return False

    return (
        _fold(made_by) == _fold(product.manufacturer)
        and _fold(number) == _fold(product.manufacturer_part_number)
    )


def _dedupe_fold_case(values: Any) -> List[str]:
    """Sort case-insensitively, keeping one spelling of each folded value.

    Done here rather than with ``SELECT DISTINCT`` because DISTINCT folds under
    the deployed collation and does not under SQLite, so the two backends would
    disagree about whether ``Voltage`` and ``voltage`` are one suggestion or two.
    ``VocabularyService._rank_and_dedupe`` deduplicates in Python for the same
    reason. The first spelling in sort order wins.
    """
    kept: Dict[str, str] = {}
    for value in sorted(values, key=lambda v: (v.lower(), v)):
        kept.setdefault(value.lower(), value)
    return list(kept.values())




# -- The order-capture vendors (feature 029) --------------------------------
#
# What differs between one vendor's order capture and another's, as measured in
# 029 research.md §9 rather than anticipated. The shape lives in
# app/services/order_vendors.py; the behaviour lives here, because every one of
# these needs the service's leaf helpers and moving those would drag half the
# service with them.
#
# Registered at import time. `tests/unit/test_order_vendors.py` asserts that the
# two differ only where the vendors genuinely differ.


def _digikey_order_purchases(service, session, order):
    """Every purchase already recorded against this sales order."""
    cleaned = (order.sales_order_number or '').strip()
    if not cleaned:
        return []
    return (
        session.query(Purchase)
        .filter(
            Purchase.vendor == DIGIKEY_VENDOR,
            Purchase.supplier_order_reference == cleaned,
        )
        .order_by(Purchase.id)
        .all()
    )


def _digikey_order_fields(order) -> Dict[str, Any]:
    """The Purchase fields a DigiKey *order* supplies."""
    return {
        'supplier_order_reference': order.sales_order_number,
        'order_reference': order.purchase_order or None,
    }


def _digikey_line_fields(service, line, decision) -> Dict[str, Any]:
    """The Purchase fields a DigiKey *line* supplies.

    ``decision`` is unused: DigiKey's review offers no quantity or price
    override, because the fetched order is the authority and can be re-read.
    """
    return {
        'vendor_item_id': line.digikey_part_number,
        # DigiKey's own words, kept as an Amazon listing title is.
        'listing_title': line.description or None,
        'order_line_number': line.line_number,
        'quantity': line.quantity,
        # Through _validate_price so a DigiKey sub-cent quote is rounded
        # deliberately rather than by the column.
        'unit_price': service._validate_price(line.unit_price),
    }


def _digikey_find_product(service, session, line):
    """A DigiKey line's product: by DigiKey part number, then by MPN."""
    product = service._digikey_product_by_identifier(
        session, IdentifierType.DISTRIBUTOR, line.digikey_part_number,
        vendor=DIGIKEY_VENDOR,
    )
    if product is not None:
        # Found by DigiKey's own number, so a contradicting MPN means the
        # number has been recycled for a different part.
        return product, True

    if line.manufacturer_part_number:
        product = service._digikey_product_by_identifier(
            session, IdentifierType.MPN, line.manufacturer_part_number,
        )
        if product is not None:
            # Found *by* the manufacturer part number, which therefore cannot
            # contradict it.
            return product, False

    return None, False


def _digikey_suggested_description(line, part) -> str:
    """DigiKey's part detail if the lookup answered, else the order line's."""
    return (part.description if part else '') or line.description or ''


def _digikey_incomplete_label(line, part) -> Optional[str]:
    """Names a line DigiKey's part lookup would not answer for (024 FR-041)."""
    return line.digikey_part_number if part is None else None


def _mcmaster_order_fields(order) -> Dict[str, Any]:
    """The Purchase fields a McMaster *order* supplies."""
    return {
        # McMaster shows no order number; this is the customer's Purchase Order
        # string, the only order identifier on the page (028 research.md §5).
        'supplier_order_reference': order.order_number,
        # The stable id out of the order's URL. Never displayed -- it is what
        # lets a re-capture still recognize this order after the Purchase Order
        # string has been renamed.
        'vendor_order_id': order.order_id or None,
        'listing_url': order.source_url or None,
    }


def _mcmaster_line_fields(service, line, decision) -> Dict[str, Any]:
    """The Purchase fields a McMaster *line* supplies.

    Unlike DigiKey's, these consult the decision: the page cannot be re-read, so
    the operator is allowed to overrule the computed quantity and unit price
    (028 FR-020a).

    **The conversion is unchanged** (046 FR-039); what is new is that the pack
    it converted from is now kept rather than discarded, so a McMaster order
    reconciles against its invoice the same way an Amazon one does. The pack
    comes straight off the line -- McMaster's page states it and this code does
    not have to ask.

    ``line.pack_size`` is None for "Each" and, importantly, for **"Pairs"**:
    McMaster states no count there, and inventing a silent 2 would be inventing
    data. A NULL pack is the honest record of that.
    """
    return {
        'vendor_item_id': line.part_number or None,
        # McMaster's own wording, kept distinct from the operator's product
        # description (028 FR-023).
        'listing_title': line.description or None,
        'order_line_number': line.line_number,
        'quantity': service._mcmaster_quantity(line, decision),
        'unit_price': service._mcmaster_unit_price(line, decision),
        **_pack_fields(service, line.pack_size, line.pack_price),
    }


def _mcmaster_find_product(service, session, line):
    """A McMaster line's product: by McMaster part number, then by MPN.

    The same two stages DigiKey uses. The second almost never fires -- McMaster
    states no manufacturer part number on the great majority of its goods, so
    ``line.manufacturer_part_number`` is usually '' -- but it is there, and
    dropping it in the consolidation would have been a silent behaviour change.
    """
    product = service._mcmaster_product_by_part_number(session, line.part_number)
    if product is not None:
        return product, True

    if line.manufacturer_part_number:
        product = service._mcmaster_product_by_identifier(
            session, IdentifierType.MPN, line.manufacturer_part_number,
        )
        if product is not None:
            return product, False

    return None, False


def _mcmaster_suggested_description(line, part) -> str:
    """The page's description. ``part`` is always None -- McMaster has no lookup."""
    return line.description or ''


def _mcmaster_incomplete_label(line, part) -> Optional[str]:
    """Names a line the *page* did not fully give up (028 FR-037)."""
    if not line.missing_fields:
        return None
    return line.description or line.part_number or line.form_key


def _mcmaster_listing_url(part_number: str) -> str:
    """A McMaster part's own product page -- where its details are captured by hand.

    Only a link for the operator to open: McMaster renders the page client-side,
    so fetching this address returns an empty shell (028 research.md section 6).
    That is why a McMaster order gets the details checklist but not Amazon's
    automatic per-line listing read (044 US4).
    """
    return f'https://www.mcmaster.com/{quote(part_number, safe="")}/'


DIGIKEY_ORDER_VENDOR = order_vendors.register(order_vendors.OrderVendor(
    name=DIGIKEY_VENDOR,
    item_id_of=lambda line: line.digikey_part_number,
    order_purchases=_digikey_order_purchases,
    order_fields=_digikey_order_fields,
    line_fields=_digikey_line_fields,
    find_product=_digikey_find_product,
    create_product=lambda service, session, line, part, decision, claim_distributor=True: (
        service._create_digikey_product(
            session, line, part, decision, claim_distributor=claim_distributor
        )
    ),
    suggested_description=_digikey_suggested_description,
    # A DigiKey bag label names its sales order *and* its part, so every
    # candidate a scan turns up is a line of one order -- and that order's
    # screen shows them all.
    receive_landing=order_vendors.LANDING_ORDER_SCREEN,
    enrich=lambda service, client, lines: {
        line.digikey_part_number: service._digikey_part(
            client, line.digikey_part_number
        )
        for line in lines
    },
    incomplete_label=_digikey_incomplete_label,
    enrich_product=lambda service, session, product, part: (
        service._enrich_digikey_product(session, product, part)
    ),
    review_columns=('shipped', 'backorder'),
    confirm_endpoint='product.digikey_order_confirm',
))


MCMASTER_ORDER_VENDOR = order_vendors.register(order_vendors.OrderVendor(
    name=MCMASTER_VENDOR,
    item_id_of=lambda line: line.part_number,
    order_purchases=lambda service, session, order: (
        service._mcmaster_order_purchases(session, order)
    ),
    order_fields=_mcmaster_order_fields,
    line_fields=_mcmaster_line_fields,
    find_product=_mcmaster_find_product,
    create_product=lambda service, session, line, part, decision, claim_distributor=True: (
        service._create_mcmaster_product(
            session, line, decision, claim_distributor=claim_distributor
        )
    ),
    suggested_description=_mcmaster_suggested_description,
    # A McMaster bag names only the part, and the same part can be outstanding
    # on two orders placed weeks apart -- so no single order screen shows the
    # candidates and the operator has to choose.
    receive_landing=order_vendors.LANDING_CHOICE_PAGE,
    incomplete_label=_mcmaster_incomplete_label,
    review_columns=('packs', 'pack_size', 'pack_price'),
    confirm_endpoint='product.mcmaster_order_confirm',
    carries_payload=True,
    # The order "number" is the customer's editable Purchase Order string.
    adopts_renames=True,
    listing_url=_mcmaster_listing_url,
))


def _amazon_order_purchases(service, session, order):
    """Every purchase already recorded against this Amazon order.

    One pass, unlike McMaster's two: an Amazon order number is stable and printed
    on the page, so there is no renamed-order problem and ``vendor_order_id``
    stays NULL.
    """
    cleaned = (order.order_number or '').strip()
    if not cleaned:
        return []
    return (
        session.query(Purchase)
        .filter(
            Purchase.vendor == AMAZON_VENDOR,
            Purchase.supplier_order_reference == cleaned,
        )
        .order_by(Purchase.id)
        .all()
    )


def _amazon_order_fields(order) -> Dict[str, Any]:
    """The Purchase fields an Amazon *order* supplies."""
    return {
        'supplier_order_reference': order.order_number,
        'listing_url': order.source_url or None,
    }


def _amazon_line_fields(service, line, decision) -> Dict[str, Any]:
    """The Purchase fields an Amazon *line* supplies.

    Consults the decision, as McMaster's does and DigiKey's does not: the page
    cannot be re-read, so the operator is allowed to overrule what was read.

    **The quantity and price are converted from the pack** (046). Amazon's
    order page counts listings, and a listing can be a pack of 100 screws; what
    the catalog records is items. The pack size comes from the review, because
    the order page is the one place that cannot state it.

    ``pack_size`` and ``pack_price`` record *what the vendor charged*, so a
    captured order can be reconciled against the invoice -- the rounding this
    function performs destroys that figure, and $0.13 x 100 is $13.00, not the
    $13.23 that was paid. They are **not** a derivation of the row and are
    never recomputed from it (``contracts/purchase-pack-fields.md`` §1).
    """
    pack_size = service._pack_size_for_line(line, decision)
    return {
        'vendor_item_id': line.asin or None,
        # Amazon's own words, kept distinct from the operator's product
        # description.
        'listing_title': line.title or None,
        'order_line_number': line.line_number,
        'quantity': service._converted_quantity(line, decision),
        'unit_price': service._converted_unit_price(line, decision),
        # Both or neither, and never 1: a pack of one is no pack, and storing
        # 1 would make every purchase in the catalog claim to be a pack
        # (FR-031, invariant P2).
        **_pack_fields(service, pack_size, line.pack_price),
    }


def _pack_fields(service, pack_size, pack_price) -> Dict[str, Any]:
    """The two stored pack columns, or both empty (046 FR-028, FR-031).

    One implementation for all three capture paths, because "both or neither,
    and never 1" is an invariant rather than three similar conditions.
    """
    if not pack_size or pack_size < 2 or pack_price is None:
        return {'pack_size': None, 'pack_price': None}
    return {
        'pack_size': pack_size,
        'pack_price': service._validate_price(pack_price),
    }


def _amazon_find_product(service, session, line):
    """An Amazon line's product: by ASIN, scoped to Amazon.

    One stage, not two. Amazon states no manufacturer part number on an order
    page, so there is no MPN fallback to make -- unlike both other vendors.
    """
    product = service._amazon_product_by_asin(session, line.asin)
    return (product, True) if product is not None else (None, False)


def _amazon_suggested_description(line, part) -> str:
    """Amazon's title. ``part`` is always None -- there is no lookup."""
    return line.title or ''


def _amazon_incomplete_label(line, part) -> Optional[str]:
    """Names a line the *page* did not fully give up (FR-022)."""
    if not line.missing_fields:
        return None
    return line.title or line.asin or line.form_key


def _amazon_listing_url(asin: str) -> str:
    """An Amazon item's own listing page -- where the capture extension reads details.

    Built from the ASIN rather than read off a purchase: an order-captured
    purchase's ``listing_url`` is the *order* page (``_amazon_line_fields``), not
    the listing, and linking to it would send the operator to the wrong place.
    """
    return f'https://www.amazon.com/dp/{quote(asin, safe="")}'


AMAZON_ORDER_VENDOR = order_vendors.register(order_vendors.OrderVendor(
    name=AMAZON_VENDOR,
    item_id_of=lambda line: line.asin,
    order_purchases=_amazon_order_purchases,
    order_fields=_amazon_order_fields,
    line_fields=_amazon_line_fields,
    find_product=_amazon_find_product,
    create_product=lambda service, session, line, part, decision, claim_distributor=True: (
        service._create_amazon_product(
            session, line, decision, claim_distributor=claim_distributor
        )
    ),
    suggested_description=_amazon_suggested_description,
    # An Amazon package names neither the order nor the line, and a product
    # created from an order line carries no barcode -- so a scan only ever
    # reaches a line through the product's own barcode, and that can name lines
    # on more than one order. The operator chooses.
    receive_landing=order_vendors.LANDING_CHOICE_PAGE,
    incomplete_label=_amazon_incomplete_label,
    # No shipped/backorder counts, and no pack arithmetic *read off the page*
    # -- but a pack size the operator states, because Amazon's order page
    # counts listings and a listing can be a pack (046, issue #137). This is
    # the one column whose value comes from the review rather than the vendor,
    # which is why it is 'pack_entry' and not McMaster's 'packs'.
    review_columns=('pack_entry',),
    confirm_endpoint='product.amazon_order_confirm',
    carries_payload=True,
    listing_url=_amazon_listing_url,
))


def _digikey_search_url(part_number: str) -> str:
    """DigiKey's keyword search for a part number, which redirects to the part's page.

    Not registered as the DigiKey order vendor's ``listing_url``: that field's
    presence puts the details checklist on the order screen (044 US3), and a
    DigiKey order arrives with its details already filled in. DigiKey's own
    product address is returned by its lookup but never stored, so the search is
    what can be built from an identifier alone (054 research R4).
    """
    return f'https://www.digikey.com/en/products/result?keywords={quote(part_number, safe="")}'


# The vendor page each supported vendor's item id leads to, for the product
# page's Details panel (054). Keyed by the vendor names identifiers are filed
# under; a legacy spelling such as 'Digi-Key' is deliberately not a key.
VENDOR_PAGE_URLS = {
    AMAZON_VENDOR: _amazon_listing_url,
    MCMASTER_VENDOR: _mcmaster_listing_url,
    DIGIKEY_VENDOR: _digikey_search_url,
}


def vendor_page_links(identifiers: Iterable[ProductIdentifier]) -> List[Tuple[str, str, str]]:
    """``(vendor, value, url)`` for each supported vendor item id a product carries.

    **Either vendor-scoped type counts.** McMaster part numbers were recorded as
    ``VENDOR`` before 049 and ``DISTRIBUTOR`` since, and a DigiKey part captured
    from its product page is ``VENDOR`` while one from an order is
    ``DISTRIBUTOR``. The vendor scope says whose id it is; the type does not, so
    the same value under both types is one link, not two.
    """
    scoped = {id_type.value for id_type in VENDOR_SCOPED_TYPES}
    links = {
        (identifier.vendor, identifier.value)
        for identifier in identifiers
        if identifier.id_type in scoped and identifier.vendor in VENDOR_PAGE_URLS
    }
    return [
        (vendor, value, VENDOR_PAGE_URLS[vendor](value))
        for vendor, value in sorted(links)
    ]
