"""
Retrieve the images a capture named, and attach them to the product.

The only place in ``app/`` that makes an outbound HTTP request to a third party,
and the reason the capture write is split in two. ``CatalogService.capture_order``
does the fast transactional half -- product, purchase, specification rows -- and
this does the slow, partially-failing half. Putting these seconds of network I/O
inside that transaction would mean one refused image rolling back a purchase,
which is the opposite of FR-020.

**Nothing here raises for a per-image problem.** Every failure mode is a counter
on ``ImageCaptureResult``. That is what allows the capture to have already
succeeded before the first image is even attempted: the specifications and the
description are the point too, and an unreachable CDN must not cost the operator
the purchase they just made.

Not a class -- there is no state to hold. Not a retry loop -- a failed image is
reported, and the operator can add it by hand or capture again. Not concurrent;
see research.md, "Why image retrieval is synchronous".

**No URL allow-list, no host validation, no SSRF mitigation.** The addresses come
from a page the operator is looking at, submitted by the operator, on a machine
only the operator can reach. There is no adversary in this system to build a wall
against. What bounds are here -- a timeout, the existing file size limit, the
existing MIME allow-list, the per-product cap -- are there because bad data
breaks the inventory, which is the constitution's stated reason to validate.
"""

import base64
import binascii
import logging
import mimetypes
import os
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import requests

from app.models import PDF_DATA_PREFIX, ImageCaptureResult
from app.photo_service import PhotoService

logger = logging.getLogger(__name__)

# Amazon's own image filenames are opaque hashes, so the stored name is derived.
# The attachment card shows filenames today; FR-013 makes it a thumbnail grid,
# but the filename is still what a download is called.
_DEFAULT_EXTENSION = '.jpg'
_KNOWN_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.pdf'}


def _extension_of(url: str) -> str:
    """The address's file extension, when it has a plausible one."""
    path = unquote(urlparse(url).path)
    extension = os.path.splitext(path)[1].lower()
    return extension if extension in _KNOWN_EXTENSIONS else _DEFAULT_EXTENSION


# The extension a derived filename takes, by content type (072 R7).
_EXTENSION_FOR_TYPE = {
    'image/jpeg': '.jpg',
    'image/png': '.png',
    'image/webp': '.webp',
    'application/pdf': '.pdf',
}


class FetchRefused(Exception):
    """An address that could not be retrieved; the message is the reason."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def fetch_file(url: str, timeout: float = 10.0) -> Tuple[bytes, str]:
    """Retrieve one address: the one fetcher (072 FR-004).

    Shared by :func:`store_listing_images` and :func:`add_files`, so a listing
    capture and the attachment API retrieve files exactly the same way. An
    inline PDF (``PDF_DATA_PREFIX``) is decoded rather than requested.

    Args:
        url: The address, or an inline PDF.
        timeout: Per request.

    Returns:
        ``(bytes, content_type)``. The content type is the response's, without
        parameters; it is not checked here.

    Raises:
        FetchRefused: Unreachable, not HTTP 200, or an undecodable inline PDF.
    """
    label = _label(url)
    if url.startswith(PDF_DATA_PREFIX):
        # 051: bytes the agent fetched in the page, because the vendor
        # refuses them to anything without the operator's session.
        # Nothing to request -- decode, then the same checks as a fetch.
        try:
            data = base64.b64decode(url[len(PDF_DATA_PREFIX):], validate=True)
        except (binascii.Error, ValueError) as e:
            logger.info(f"Could not decode {label}: {e}")
            raise FetchRefused(f"Could not decode the inline PDF: {e}")
        return data, 'application/pdf'

    try:
        response = requests.get(url, timeout=timeout)
    except requests.RequestException as e:
        logger.info(f"Could not retrieve {label}: {e}")
        raise FetchRefused(f"Could not retrieve {url}: {e}")

    if response.status_code != 200:
        logger.info(f"Could not retrieve {label}: HTTP {response.status_code}")
        raise FetchRefused(f"Could not retrieve {url}: HTTP {response.status_code}")

    content_type = (response.headers.get('Content-Type') or '').split(';')[0].strip()
    return response.content, content_type


def _url_filename(url: str, content_type: str, index: int) -> str:
    """What a fetched file is called: its own name if it has one (072 R7).

    The address's last path segment when that has a known extension,
    otherwise ``attachment-NN`` with the extension its content type implies.
    """
    path = unquote(urlparse(url).path)
    name = os.path.basename(path)
    if name and os.path.splitext(name)[1].lower() in _KNOWN_EXTENSIONS:
        return name
    extension = _EXTENSION_FOR_TYPE.get(content_type, _DEFAULT_EXTENSION)
    return f"attachment-{index:02d}{extension}"


def add_files(
    entries: List[Any],
    store: Callable[[bytes, str, str], Any],
    timeout: float = 10.0,
) -> List[Dict[str, Any]]:
    """Fetch or decode each entry and hand it to ``store``, one outcome each (072 R7).

    **One entry's failure never stops the others** (FR-002): each is reported
    as stored, duplicate or refused with the reason. The exception is the
    owner's cap: once ``store`` refuses for it, every remaining entry is
    refused with the same reason rather than attempted.

    Args:
        entries: Each one of

            * ``{'url': ...}`` -- fetched with :func:`fetch_file`;
            * ``{'filename', 'content_base64', 'content_type'?}`` -- decoded;
              the content type defaults to the filename's;
            * ``{'filename', 'data': bytes, 'content_type'}`` -- a multipart
              upload, already read.
        store: ``store(data, filename, content_type)``, which validates and
            stores one file. Returns what it stored, or None for a duplicate;
            raises ValueError for a refusal (type, size, cap, missing owner)
            and RuntimeError for bytes that would not process.
            ``PhotoService.upload_product_attachment_if_new`` and its purchase
            and item-photo counterparts fit as they are, bound to an owner.
        timeout: Per URL request.

    Returns:
        One dict per entry, in order: ``{index, source, outcome}`` where
        ``source`` is the URL or the filename and ``outcome`` is ``'stored'``
        (with ``stored``: what ``store`` returned), ``'duplicate'``, or
        ``'refused'`` (with ``reason``).
    """
    outcomes: List[Dict[str, Any]] = []
    cap_reason: Optional[str] = None

    for index, entry in enumerate(entries):
        source = _entry_source(entry)

        def refused(reason: str) -> Dict[str, Any]:
            return {'index': index, 'source': source, 'outcome': 'refused', 'reason': reason}

        if cap_reason is not None:
            outcomes.append(refused(cap_reason))
            continue

        try:
            data, filename, content_type = _entry_file(entry, index, timeout)
        except FetchRefused as e:
            outcomes.append(refused(e.reason))
            continue

        try:
            stored = store(data, filename, content_type)
        except ValueError as e:
            reason = str(e)
            if reason.startswith('Maximum ') and 'allowed' in reason:
                cap_reason = reason
            outcomes.append(refused(reason))
            continue
        except RuntimeError as e:
            outcomes.append(refused(str(e)))
            continue

        if stored is None:
            outcomes.append({'index': index, 'source': source, 'outcome': 'duplicate'})
        else:
            outcomes.append({
                'index': index, 'source': source, 'outcome': 'stored', 'stored': stored,
            })

    logger.info(
        "Added files: " + ', '.join(
            f"{outcome} {sum(1 for o in outcomes if o['outcome'] == outcome)}"
            for outcome in ('stored', 'duplicate', 'refused')
        )
    )
    return outcomes


def _entry_source(entry: Any) -> Optional[str]:
    """How an entry is named in its outcome: its URL, else its filename."""
    if not isinstance(entry, dict):
        return None
    if entry.get('url'):
        return _label(str(entry['url']))
    return entry.get('filename')


def _entry_file(entry: Any, index: int, timeout: float) -> Tuple[bytes, str, str]:
    """An entry's ``(bytes, filename, content_type)``.

    Raises:
        FetchRefused: The entry is malformed, its URL could not be
            retrieved, or its base64 does not decode.
    """
    if not isinstance(entry, dict):
        raise FetchRefused("An entry must be an object")

    url = entry.get('url')
    if url:
        if not isinstance(url, str):
            raise FetchRefused("A url must be text")
        data, content_type = fetch_file(url, timeout)
        return data, _url_filename(url, content_type, index), content_type

    filename = entry.get('filename')
    if not isinstance(filename, str) or not filename.strip():
        raise FetchRefused("An entry needs a url, or a filename with its content")
    filename = filename.strip()

    if 'data' in entry:
        data = entry['data']
        if not isinstance(data, (bytes, bytearray)):
            raise FetchRefused("An uploaded file's data must be bytes")
        data = bytes(data)
    elif 'content_base64' in entry:
        encoded = entry['content_base64']
        if not isinstance(encoded, str):
            raise FetchRefused("content_base64 must be text")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as e:
            raise FetchRefused(f"content_base64 is not valid base64: {e}")
    else:
        raise FetchRefused("An entry needs a url, or a filename with its content")

    given_type = entry.get('content_type')
    if given_type is not None and not isinstance(given_type, str):
        raise FetchRefused("content_type must be text")
    content_type = given_type or mimetypes.guess_type(filename)[0]
    if not content_type:
        raise FetchRefused(
            f"Cannot tell the content type of {filename} -- give content_type"
        )
    return data, filename, content_type


def _label(url: str) -> str:
    """How an address is named in the log.

    An inline PDF is the whole file, a hundred-odd kilobytes of base64; logging
    it would bury every line around it.
    """
    if url.startswith(PDF_DATA_PREFIX):
        return f"an inline PDF ({len(url) - len(PDF_DATA_PREFIX)} base64 characters)"
    return url


def store_listing_images(
    product_id: int,
    urls: List[str],
    storage_backend,
    timeout: float = 10.0,
    vendor_item_id: Optional[str] = None,
) -> ImageCaptureResult:
    """Retrieve captured image addresses and attach them to a product.

    Args:
        product_id: The product the images belong to.
        urls: Addresses in the order the agent found them, gallery first. An
            entry may instead be an inline PDF (``PDF_DATA_PREFIX``), which is
            decoded rather than requested.
        storage_backend: Passed to PhotoService rather than constructed here,
            matching how the routes already build it.
        timeout: Per-request, so one unresponsive address cannot hold the
            confirmation POST open indefinitely. A parameter with a default
            rather than a configuration setting -- a knob for a value nobody
            will change is speculative generality. It is a parameter at all so
            the tests can assert it reaches requests.get.
        vendor_item_id: Used to name the stored files.

    Returns:
        Counts of what happened. See data-model.md, "Image storage path".
    """
    result = ImageCaptureResult()
    if not urls:
        return result

    stem = vendor_item_id or 'listing'
    # What each address came to the first time it was named. An address named
    # twice is fetched once -- that is a network optimization -- but it must
    # still be *counted* as whatever it actually came to, or the tally reports
    # something that did not happen. A second mention of an unreachable address
    # is a second failure, not a duplicate of anything.
    outcomes = {}

    photo_service = PhotoService(storage_backend)
    try:
        for index, url in enumerate(urls):
            previous = outcomes.get(url)
            if previous is not None:
                # A second copy of something stored is a duplicate; a second
                # mention of anything else repeats that outcome.
                repeat = 'duplicates' if previous == 'stored' else previous
                setattr(result, repeat, getattr(result, repeat) + 1)
                continue

            label = _label(url)

            try:
                data, content_type = fetch_file(url, timeout)
            except FetchRefused:
                # Logged by fetch_file.
                result.failed += 1
                outcomes[url] = 'failed'
                continue

            if content_type not in PhotoService.SUPPORTED_TYPES:
                logger.info(f"Skipping {label}: content type {content_type!r} is not supported")
                result.skipped += 1
                outcomes[url] = 'skipped'
                continue

            if len(data) > PhotoService.effective_max_file_size():
                logger.info(f"Skipping {label}: {len(data)} bytes is over the file size limit")
                result.skipped += 1
                outcomes[url] = 'skipped'
                continue

            # A PDF is named for what it is: an inline one has no path to read an
            # extension from, and a vendor's address need not end in .pdf.
            extension = '.pdf' if content_type == 'application/pdf' else _extension_of(url)
            filename = f"{stem}-{index:02d}{extension}"
            try:
                attachment = photo_service.upload_product_attachment_if_new(
                    product_id, data, filename, content_type
                )
            except ValueError as e:
                if 'attachments allowed' in str(e):
                    # FR-022: stop cleanly and say so rather than grinding
                    # through the rest of the gallery refusing each one.
                    logger.info(f"Attachment cap reached on product {product_id}; stopping")
                    result.cap_reached = True
                    break
                logger.info(f"Skipping {label}: {e}")
                result.skipped += 1
                outcomes[url] = 'skipped'
                continue
            except RuntimeError as e:
                # Bytes that fetched cleanly but would not decode. Reported as a
                # failure for the same reason as a 404: the operator's next
                # action is identical either way.
                logger.info(f"Could not store {label}: {e}")
                result.failed += 1
                outcomes[url] = 'failed'
                continue

            outcomes[url] = 'duplicates' if attachment is None else 'stored'
            if attachment is None:
                result.duplicates += 1
            else:
                result.stored += 1
                if content_type == 'application/pdf':
                    result.pdfs += 1
    finally:
        photo_service.close()

    logger.info(
        f"Listing images for product {product_id}: stored {result.stored} "
        f"({result.pdfs} PDF), "
        f"duplicates {result.duplicates}, skipped {result.skipped}, "
        f"failed {result.failed}, cap reached {result.cap_reached}"
    )
    return result
