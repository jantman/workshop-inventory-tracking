"""The file size limit against a real MariaDB server (074, issue #232).

No browser: what is under test is what the database accepts, and that the
application's arithmetic about it is right. SQLite, which the unit suite runs
on, has neither a packet size nor a column cap, so none of this can be shown
there.

Two things failed before this feature and are pinned here:

* a file over 16 MiB could not be stored at any ``max_allowed_packet``,
  because ``photos.original_data`` was a MEDIUMBLOB;
* a file too large for the server's packet size reached it anyway and came
  back as "MySQL server has gone away".

Author: Jason Antman, 2026.
"""

import hashlib
import io
import os
import random
from typing import Any, Iterator

import pytest
import requests
from PIL import Image

from app.catalog_service import CatalogService
from app.database import Photo
from app.mariadb_storage import MariaDBStorage
from app.photo_service import MIB, PhotoService, _STATEMENT_ALLOWANCE, _statement_size
from config import TestConfig
from tests.test_database import DOCUMENTED_MAX_ALLOWED_PACKET, set_max_allowed_packet

pytestmark = pytest.mark.e2e

SMALL_PACKET = 4 * MIB


def png(padding: bytes) -> bytes:
    """A valid PNG of ``padding`` extra bytes: decoders stop at the image's
    end, so the bytes after it only make the file larger."""
    buffer = io.BytesIO()
    Image.new('RGB', (64, 48), (10, 120, 200)).save(buffer, format='PNG')
    return buffer.getvalue() + padding


def test_an_18_mb_file_is_stored_and_reads_back_identical(live_server: Any) -> None:
    """Over the old column's 16 MiB cap, on a server at the documented 64M.

    Random padding, so the bytes grow when sent the way a real PDF's do.
    """
    product = live_server.add_test_products([{'description': 'Has a large datasheet'}])[0]
    data = png(random.Random(232).randbytes(18 * MIB))

    response = requests.post(
        f'{live_server.url}/api/products/{product.id}/attachments',
        files={'file': ('large.png', data, 'image/png')},
        timeout=120,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body['results'][0]['outcome'] == 'stored'
    photo_id = body['attachments'][0]['photo_id']
    download = requests.get(f'{live_server.url}/api/photos/{photo_id}/download', timeout=120)
    assert download.status_code == 200
    assert len(download.content) == len(data)
    assert hashlib.sha256(download.content).hexdigest() == hashlib.sha256(data).hexdigest()


@pytest.fixture
def small_packet_storage(live_server: Any) -> Iterator[MariaDBStorage]:
    """Storage on connections opened under a 4M ``max_allowed_packet``.

    The live server shares this process, and with it PhotoService's record of
    the packet size, so both the server setting and that record are put back.
    """
    uri = os.environ.get('SQLALCHEMY_DATABASE_URI') or TestConfig.SQLALCHEMY_DATABASE_URI
    set_max_allowed_packet(SMALL_PACKET)
    storage = MariaDBStorage(database_url=uri)
    try:
        assert storage.connect().success
        PhotoService.read_server_limit(storage.engine)
        yield storage
    finally:
        storage.close()
        set_max_allowed_packet(DOCUMENTED_MAX_ALLOWED_PACKET)
        live_server.engine.dispose()
        live_server.storage.engine.dispose()
        PhotoService.read_server_limit(live_server.engine)


def test_the_limit_follows_a_small_packet_size(small_packet_storage: MariaDBStorage) -> None:
    assert PhotoService.max_allowed_packet == SMALL_PACKET
    assert PhotoService.effective_max_file_size() == 3 * MIB * 100 // 103


def test_a_file_over_the_limit_never_reaches_the_server(
        small_packet_storage: MariaDBStorage) -> None:
    """Between what this server takes and the 20 MB limit: the issue's case."""
    product = CatalogService(small_packet_storage).create_product(description='Small server')

    with PhotoService(small_packet_storage) as photos:
        with pytest.raises(ValueError) as refusal:
            photos.upload_product_attachment(
                product.id, png(b'x' * (5 * MIB)), 'big.png', 'image/png')
        assert str(refusal.value).startswith(
            'File is 5.1 MB; the largest file this server can store is 2.9 MB.')
        assert 'max_allowed_packet (4M)' in str(refusal.value)
        # The refusal came before anything was sent, so the session is intact.
        assert photos.session.query(Photo).count() == 0


def test_the_statement_check_agrees_with_the_server(
        small_packet_storage: MariaDBStorage) -> None:
    """The exact check is on the safe side of the server, and not by much.

    Zero bytes are sent as two bytes each, so the padding decides the
    statement's size precisely. A file the check puts exactly at the packet
    size must store. One whose blobs alone are over it must really be refused
    by the server -- otherwise the check is refusing files that would fit --
    and the connection it costs must not break the next request.
    """
    product = CatalogService(small_packet_storage).create_product(description='Boundary')

    with PhotoService(small_packet_storage) as photos:
        thumbnail, medium, bare = photos._process_photo(png(b''), 'image/png')
        room = SMALL_PACKET - _statement_size(thumbnail, medium, bare)
        fits = png(b'\x00' * (room // 2) + b'a' * (room % 2))
        assert _statement_size(thumbnail, medium, fits) == SMALL_PACKET
        assert len(fits) < PhotoService.effective_max_file_size()

        stored = photos.upload_product_attachment(product.id, fits, 'fits.png', 'image/png')
        assert photos.get_photo_file(stored.photo_id)[0] == fits

        too_big = fits + b'\x00' * (_STATEMENT_ALLOWANCE // 2 + 1024)
        with pytest.raises(ValueError, match='File cannot be stored: it needs'):
            photos.upload_product_attachment(product.id, too_big, 'over.png', 'image/png')

        # Now without the check, to see what the server itself says.
        photos._check_statement_size = lambda *blobs: None  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match='Attachment upload failed'):
            photos.upload_product_attachment(product.id, too_big, 'over.png', 'image/png')

    # issue #232 asked: is a broken connection left in the pool? It is not.
    with PhotoService(small_packet_storage) as photos:
        assert len(photos.get_product_attachments(product.id)) == 1
