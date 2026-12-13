"""The file size limit follows what the database server can store (074, issue #232).

A file under the application's 20 MB limit used to reach the database and fail
there with a raw driver error when the server's ``max_allowed_packet`` was
smaller. These tests give PhotoService a small packet size and check that such
a file is refused with a validation message through every way in.

The arithmetic is pinned to a real MariaDB server in
``tests/e2e/test_file_size_limit.py``.

Author: Jason Antman, 2026.
"""

import base64
import io
import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from flask import Flask

from app import _read_database_file_limit
from app.catalog_service import CatalogService
from app.database import InventoryItem, Photo
from app.photo_service import MIB, PhotoService, _mb_down, _mb_up, _statement_size
from tests.unit.mcp_helpers import fails

SMALL_PACKET = MIB
# With a 1 MiB packet the limit is a quarter of it (the formula's floor).
SMALL_LIMIT = MIB // 4
# Over that limit and far under the application's 20 MB: the issue's case.
BETWEEN = b'\xff' * 300_000


@pytest.fixture
def small_packet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PhotoService, 'max_allowed_packet', SMALL_PACKET)


@pytest.fixture
def product(test_storage: Any) -> Any:
    return CatalogService(test_storage).create_product(description='Spec-sheet part')


@pytest.fixture
def item(test_storage: Any) -> str:
    session = test_storage._get_session()
    try:
        session.add(InventoryItem(
            ja_id='JA000001', active=True, item_type='Bar', shape='Round',
            material='Steel', location='Bin A',
        ))
        session.commit()
    finally:
        session.close()
    return 'JA000001'


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def stored_photos(test_storage: Any) -> int:
    session = test_storage._get_session()
    try:
        return session.query(Photo).count()
    finally:
        session.close()


def fake_engine(packet: Any = None, error: Exception | None = None) -> MagicMock:
    """An engine that claims to be MariaDB and answers the packet query."""
    engine = MagicMock()
    engine.dialect.name = 'mysql'
    if error is not None:
        engine.connect.side_effect = error
    else:
        engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = packet
    return engine


class TestEffectiveLimit:
    @pytest.mark.parametrize('packet, expected', [
        (None, 20 * MIB),                       # unknown: the application limit
        (16 * MIB, 15 * MIB * 100 // 103),      # MariaDB's default: about 14.5 MB
        (64 * MIB, 20 * MIB),                   # the documented setting: all of it
        (MIB, MIB // 4),                        # tiny: the floor, never zero
        (1024, 256),
    ])
    def test_formula(self, monkeypatch: pytest.MonkeyPatch, packet: Any, expected: int) -> None:
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', packet)
        assert PhotoService.effective_max_file_size() == expected

    def test_a_default_server_still_takes_what_it_took_before(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        """FR-005: the 11.4 MB PDF in the issue stored on a default server."""
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', 16 * MIB)
        assert PhotoService.effective_max_file_size() > int(11.4 * MIB)

    def test_rounding_never_makes_a_refused_file_look_allowed(self) -> None:
        assert _mb_down(15 * MIB * 100 // 103) == '14.5'
        assert _mb_up(15 * MIB * 100 // 103 + 1) == '14.6'
        assert _mb_down(20 * MIB) == '20.0'
        assert _mb_up(20 * MIB + 1) == '20.1'


class TestMessages:
    def test_over_the_application_limit(self, test_storage: Any) -> None:
        with PhotoService(test_storage) as photos:
            with pytest.raises(ValueError) as refusal:
                photos._check_file_size(b'x' * (20 * MIB + 1))
        assert str(refusal.value) == 'File is 20.1 MB; the largest file allowed is 20.0 MB.'

    def test_over_a_limit_the_server_lowered(
            self, test_storage: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', 16 * MIB)
        with PhotoService(test_storage) as photos:
            with pytest.raises(ValueError) as refusal:
                photos._check_file_size(b'x' * (18 * MIB))
        assert str(refusal.value) == (
            "File is 18.0 MB; the largest file this server can store is 14.5 MB. "
            "The database server's max_allowed_packet (16M) is what limits it: set it "
            "to 64M and restart the application to allow 20.0 MB."
        )

    def test_the_boundary(self, test_storage: Any, small_packet: None) -> None:
        with PhotoService(test_storage) as photos:
            photos._check_file_size(b'x' * SMALL_LIMIT)
            with pytest.raises(ValueError):
                photos._check_file_size(b'x' * (SMALL_LIMIT + 1))


class TestStatementSize:
    def test_escaped_bytes_count_twice(self) -> None:
        plain = _statement_size(b'a' * 1000)
        assert _statement_size(b'\x00' * 1000) == plain + 1000
        assert _statement_size(b'\x00\n\r\x1a"\'\\') == _statement_size(b'a' * 7) + 7

    def test_every_blob_counts(self) -> None:
        assert _statement_size(b'a' * 10, b'b' * 20) == _statement_size(b'') + 30

    def test_a_file_under_the_limit_that_does_not_fit_is_refused(
            self, test_storage: Any, small_packet: None) -> None:
        """Zero bytes double when sent, so this fits the limit and not the packet."""
        zeros = b'\x00' * 200_000
        assert len(zeros) < SMALL_LIMIT
        with PhotoService(test_storage) as photos:
            with pytest.raises(ValueError) as refusal:
                photos._check_statement_size(zeros, zeros, zeros)
        assert 'needs 1.3 MB in one database statement' in str(refusal.value)
        assert 'max_allowed_packet is 1M' in str(refusal.value)

    def test_at_the_documented_setting_it_does_not_say_to_set_it(
            self, test_storage: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', 64 * MIB)
        with PhotoService(test_storage) as photos:
            with pytest.raises(ValueError) as refusal:
                photos._check_statement_size(b'\x00' * (33 * MIB))
        assert str(refusal.value).endswith(
            "max_allowed_packet is 64M. Raise it and restart the application.")

    def test_unknown_packet_checks_nothing(self, test_storage: Any) -> None:
        with PhotoService(test_storage) as photos:
            photos._check_statement_size(b'\x00' * (30 * MIB))

    def test_it_is_a_refusal_on_the_way_in_not_an_upload_failure(
            self, client: Any, product: Any, test_storage: Any,
            monkeypatch: pytest.MonkeyPatch) -> None:
        """Without PDF rendering all three renditions are the original, so a
        PDF under the limit can still be too large for one statement."""
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', 2 * MIB)
        monkeypatch.setattr('app.photo_service.PDF_SUPPORT', False)
        pdf = b'\x00' * 800_000
        assert len(pdf) < PhotoService.effective_max_file_size()

        response = client.post(f'/api/products/{product.id}/attachments', json={
            'files': [{'filename': 'sheet.pdf', 'content_base64': b64(pdf)}]})

        assert response.status_code == 400
        reason = response.get_json()['results'][0]['reason']
        assert reason.startswith('File cannot be stored: it needs')
        assert 'upload failed' not in reason
        assert stored_photos(test_storage) == 0


class TestEveryWayIn:
    """A file between what the server takes and 20 MB (issue #232's case)."""

    def assert_refusal(self, reason: str) -> None:
        assert reason.startswith('File is 0.3 MB; the largest file this server can store is 0.2 MB.')
        assert 'max_allowed_packet (1M)' in reason
        assert 'pymysql' not in reason and 'gone away' not in reason

    def test_json_api(self, client: Any, product: Any, test_storage: Any,
                      small_packet: None) -> None:
        response = client.post(f'/api/products/{product.id}/attachments', json={
            'files': [{'filename': 'big.png', 'content_base64': b64(BETWEEN)}]})

        assert response.status_code == 400
        body = response.get_json()
        assert body['results'][0]['outcome'] == 'refused'
        self.assert_refusal(body['results'][0]['reason'])
        self.assert_refusal(body['error'])
        assert stored_photos(test_storage) == 0

    def test_web_upload(self, client: Any, product: Any, test_storage: Any,
                        small_packet: None) -> None:
        response = client.post(
            f'/api/products/{product.id}/attachments',
            data={'file': [(io.BytesIO(BETWEEN), 'big.png')]},
            content_type='multipart/form-data',
        )

        assert response.status_code == 400
        self.assert_refusal(response.get_json()['error'])
        assert stored_photos(test_storage) == 0

    def test_mcp_add_attachments(self, client: Any, product: Any, test_storage: Any,
                                 small_packet: None) -> None:
        failure = fails(client, 'add_attachments', {'product_id': product.id, 'files': [
            {'filename': 'big.png', 'content_base64': b64(BETWEEN)}]})

        self.assert_refusal(failure['details']['results'][0]['reason'])
        assert stored_photos(test_storage) == 0

    def test_item_photo_json(self, client: Any, item: str, test_storage: Any,
                             small_packet: None) -> None:
        response = client.post(f'/api/items/{item}/photos', json={
            'files': [{'filename': 'big.png', 'content_base64': b64(BETWEEN)}]})

        assert response.status_code == 400
        self.assert_refusal(response.get_json()['results'][0]['reason'])
        assert stored_photos(test_storage) == 0

    def test_item_photo_web_upload(self, client: Any, item: str, test_storage: Any,
                                   small_packet: None) -> None:
        response = client.post(
            f'/api/items/{item}/photos',
            data={'photo': (io.BytesIO(BETWEEN), 'big.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 400
        self.assert_refusal(response.get_json()['error'])
        assert stored_photos(test_storage) == 0

    def test_a_file_under_the_limit_is_still_stored(
            self, client: Any, product: Any, small_packet: None) -> None:
        from PIL import Image
        buffer = io.BytesIO()
        Image.new('RGB', (8, 8), (10, 120, 200)).save(buffer, format='PNG')

        response = client.post(f'/api/products/{product.id}/attachments', json={
            'files': [{'filename': 'small.png', 'content_base64': b64(buffer.getvalue())}]})

        assert response.status_code == 201


class TestReadingTheSetting:
    @pytest.fixture(autouse=True)
    def unread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # monkeypatch restores the class attribute after each test.
        monkeypatch.setattr(PhotoService, 'max_allowed_packet', None)

    def test_a_low_value_is_stored_and_warned_about(
            self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.INFO, logger='app.photo_service'):
            PhotoService.read_server_limit(fake_engine(16 * MIB))

        assert PhotoService.max_allowed_packet == 16 * MIB
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert [r.getMessage() for r in warnings] == [
            'Database max_allowed_packet is 16M: files larger than 14.5 MB will be '
            'refused. Set max_allowed_packet=64M on the database server and restart '
            'to allow 20.0 MB.'
        ]

    def test_the_documented_value_is_quiet(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.INFO, logger='app.photo_service'):
            PhotoService.read_server_limit(fake_engine(64 * MIB))

        assert PhotoService.max_allowed_packet == 64 * MIB
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_an_unreadable_value_leaves_the_application_limit(self) -> None:
        PhotoService.read_server_limit(fake_engine(error=RuntimeError('database is down')))

        assert PhotoService.max_allowed_packet is None
        assert PhotoService.effective_max_file_size() == PhotoService.MAX_FILE_SIZE

    def test_sqlite_has_no_such_setting(self, test_storage: Any) -> None:
        PhotoService.read_server_limit(test_storage.engine)
        assert PhotoService.max_allowed_packet is None

    def test_the_service_asks_if_startup_could_not(self, test_storage: Any) -> None:
        test_storage.engine = fake_engine(16 * MIB)
        try:
            PhotoService(test_storage)
        except Exception:
            pass  # the fake engine cannot back a session; the read is what matters
        assert PhotoService.max_allowed_packet == 16 * MIB

    def test_the_application_asks_when_it_starts(
            self, test_storage: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        from app import create_app
        from config import TestConfig

        class NotTesting(TestConfig):
            TESTING = False
            SQLALCHEMY_DATABASE_URI = 'sqlite://'

        asked = MagicMock()
        monkeypatch.setattr(PhotoService, 'read_server_limit', asked)
        create_app(NotTesting, storage_backend=test_storage)
        asked.assert_called_once()

    def test_startup_survives_a_database_it_cannot_reach(self) -> None:
        app = Flask(__name__)
        app.config.update(TESTING=False,
                          SQLALCHEMY_DATABASE_URI='mysql+pymysql://u:p@127.0.0.1:1/nothing')
        _read_database_file_limit(app)
        assert PhotoService.max_allowed_packet is None


class TestThePageSaysTheLimit:
    def test_full_limit(self, client: Any) -> None:
        assert b'<meta name="max-upload-bytes" content="20971520">' in client.get('/').data

    def test_lowered_limit(self, client: Any, small_packet: None) -> None:
        expected = f'<meta name="max-upload-bytes" content="{SMALL_LIMIT}">'.encode()
        assert expected in client.get('/').data
