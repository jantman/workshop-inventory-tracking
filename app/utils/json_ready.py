"""Turn service results into plain JSON values (072).

The order, purchase and receive services return dicts holding ``Decimal`` and
``datetime`` values. The JSON routes and the MCP tools both need them as exact
decimal strings and ISO 8601 text -- Flask's own encoder would write a datetime
as an HTTP date -- so the conversion lives here once rather than in each.

Author: Jason Antman, 2026.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any


def json_ready(value: Any) -> Any:
    """``value`` with every Decimal as its string and every date as ISO 8601.

    Dicts, lists and tuples are converted recursively; anything else is
    returned unchanged.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_ready(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(entry) for entry in value]
    return value


def attachment_json(attachment: Any) -> dict:
    """A product or purchase attachment as the API and MCP describe it (072).

    Needs ``attachment.photo`` loadable, so call it while the PhotoService
    session that produced the row is still open.
    """
    photo = attachment.photo
    return {
        'attachment_id': attachment.id,
        'photo_id': attachment.photo_id,
        'filename': photo.filename if photo else None,
        'content_type': photo.content_type if photo else None,
        'size': photo.file_size if photo else None,
        'display_order': attachment.display_order,
        'url': f'/api/photos/{attachment.photo_id}',
        'download_url': f'/api/photos/{attachment.photo_id}/download',
    }
