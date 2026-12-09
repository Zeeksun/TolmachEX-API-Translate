"""Helpers for remote, book-wide glossary extraction."""

from __future__ import annotations

import json
from typing import Any, Dict, List


MAX_EXCERPT_CHARS = 16000
OVERLAP_CHARS = 700


class GlossaryAPIParseError(ValueError):
    """The provider did not return the structured glossary data requested."""


def split_book_for_api(
    text: str,
    max_chars: int = MAX_EXCERPT_CHARS,
    overlap_chars: int = OVERLAP_CHARS,
) -> List[str]:
    """Split a book into bounded, slightly overlapping excerpts.

    Prefer paragraph boundaries near the end of each window. Overlap keeps a
    name or quotation near a boundary visible to both adjacent requests.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    if max_chars < 1000:
        raise ValueError('max_chars must be at least 1000')
    overlap_chars = max(0, min(int(overlap_chars), max_chars // 4))

    excerpts: List[str] = []
    start = 0
    length = len(text)
    while start < length:
        hard_end = min(length, start + max_chars)
        end = hard_end
        if hard_end < length:
            floor = start + int(max_chars * 0.65)
            boundary = text.rfind('\n\n', floor, hard_end)
            if boundary < floor:
                boundary = text.rfind('\n', floor, hard_end)
            if boundary > start:
                end = boundary
        excerpt = text[start:end].strip()
        if excerpt:
            excerpts.append(excerpt)
        if end >= length:
            break
        start = max(start + 1, end - overlap_chars)
    return excerpts


def parse_entity_array(raw: str) -> List[Dict[str, Any]]:
    """Parse one JSON array from a provider response; reject prose-only output."""
    if not isinstance(raw, str) or not raw.strip():
        raise GlossaryAPIParseError('The glossary API returned an empty response.')

    candidate = raw.strip()
    if candidate.startswith('```'):
        candidate = candidate.strip('`').strip()
        if candidate[:4].lower() == 'json':
            candidate = candidate[4:].lstrip()

    first = candidate.find('[')
    last = candidate.rfind(']')
    if first < 0 or last < first:
        raise GlossaryAPIParseError(
            'The glossary API did not return the required JSON array. '
            'No glossary entries were applied.'
        )
    try:
        payload = json.loads(candidate[first:last + 1])
    except (TypeError, ValueError) as exc:
        raise GlossaryAPIParseError(
            'The glossary API returned invalid JSON. No glossary entries were applied.'
        ) from exc
    if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
        raise GlossaryAPIParseError(
            'The glossary API response must be a JSON array of objects. No glossary entries were applied.'
        )
    return payload
