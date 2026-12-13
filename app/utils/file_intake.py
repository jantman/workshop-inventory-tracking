"""Request and answer shapes for the JSON file-intake routes (072).

Product attachments, purchase attachments and item photos all take the same
body -- ``{urls: [...], files: [{filename, content_base64, content_type?}]}``
-- hand it to :func:`app.services.listing_images.add_files`, and answer the
same way. This is that shared part, kept free of Flask.

Author: Jason Antman, 2026.
"""

from typing import Any, Callable, Dict, List

from app.exceptions import ValidationError


def entries_from_json(body: Dict[str, Any]) -> List[Any]:
    """The ``add_files`` entries a JSON body asks for: its URLs, then its files.

    Raises:
        ValidationError: ``urls`` or ``files`` is not a list, or neither
            names anything.
    """
    urls = body.get('urls') or []
    files = body.get('files') or []
    if not isinstance(urls, list):
        raise ValidationError('"urls" must be a list', field='urls')
    if not isinstance(files, list):
        raise ValidationError('"files" must be a list', field='files')
    if not urls and not files:
        raise ValidationError('Give at least one of "urls" or "files"', field='urls')
    return [{'url': url} for url in urls] + list(files)


def outcome_json(outcome: Dict[str, Any], serialize: Callable[[Any], Any],
                 key: str) -> Dict[str, Any]:
    """One ``add_files`` outcome, its stored row serialized by ``serialize``
    under ``key`` (``attachment`` or ``photo``)."""
    answer = {name: value for name, value in outcome.items() if name != 'stored'}
    if outcome.get('stored') is not None:
        answer[key] = serialize(outcome['stored'])
    return answer


def intake_status(outcomes: List[Dict[str, Any]]) -> int:
    """201 when anything was stored, 400 when nothing was and something was
    refused, 200 when every entry was a duplicate."""
    kinds = {outcome['outcome'] for outcome in outcomes}
    if 'stored' in kinds:
        return 201
    if 'refused' in kinds:
        return 400
    return 200


def first_refusal(outcomes: List[Dict[str, Any]]) -> str:
    """The first refused entry's reason, for an ``error`` field."""
    for outcome in outcomes:
        if outcome['outcome'] == 'refused':
            return outcome.get('reason') or 'Refused'
    return ''
