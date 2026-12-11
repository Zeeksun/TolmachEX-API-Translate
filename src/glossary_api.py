"""Helpers for remote, book-wide glossary extraction."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List


MAX_EXCERPT_CHARS = 16000
OVERLAP_CHARS = 700


class GlossaryAPIParseError(ValueError):
    """The provider did not return the structured glossary data requested."""

    def __init__(self, code: str, position: int | None = None):
        super().__init__(code)
        self.code = code
        self.position = position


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


KINDS = ('person', 'family', 'place', 'organisation', 'work', 'term', 'other')
STRING = {'type': 'string'}
STRINGS = {'type': 'array', 'items': STRING}
SCHEMAS = {
    'extracting': {
        'surface': STRING, 'kind': {'type': 'string', 'enum': KINDS},
        'variants': STRINGS, 'evidence': STRINGS,
    },
    'adjudicating': {
        'group': {'type': 'integer'}, 'same_entity': {'type': 'boolean'},
        'canonical': STRING,
    },
    'rendering': {
        'source': STRING, 'target': STRING,
        'kind': {'type': 'string', 'enum': KINDS},
        'mode': {'type': 'string', 'enum': ('exact', 'inflectable', 'preferred')},
    },
}


def _object_schema(fields):
    return {'type': 'object', 'properties': fields, 'required': list(fields),
            'additionalProperties': False}


def response_schema(stage):
    return _object_schema({'entries': {'type': 'array', 'items': _object_schema(SCHEMAS[stage])}})


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise GlossaryAPIParseError('json_structure')
        result[key] = value
    return result


def _invalid_constant(_):
    raise GlossaryAPIParseError('json_syntax')


def _matches_field(value, schema):
    kind = schema['type']
    if kind == 'array':
        return isinstance(value, list) and all(_matches_field(item, schema['items']) for item in value)
    if kind == 'string':
        return isinstance(value, str) and bool(value.strip()) and value in schema.get('enum', (value,))
    return type(value) is {'integer': int, 'boolean': bool}[kind]


def validate_entries(payload, stage):
    fields = SCHEMAS[stage]
    if not isinstance(payload, list) or not all(
        isinstance(entry, dict) and entry.keys() == fields.keys()
        and all(_matches_field(entry[key], schema) for key, schema in fields.items())
        for entry in payload
    ):
        raise GlossaryAPIParseError('json_structure')
    return payload


def parse_entity_array(raw: str, stage: str = 'extracting', *, wrapped: bool = False) -> List[Dict[str, Any]]:
    """Decode a whole JSON document or one unambiguous Markdown JSON fence."""
    candidate = raw.strip() if isinstance(raw, str) else ''
    if not candidate:
        raise GlossaryAPIParseError('empty')
    # Try the whole document first so backticks in a JSON string are harmless.
    try:
        payload = json.loads(candidate, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    except json.JSONDecodeError as outer:
        fences = list(re.finditer(r'(?m)^ {0,3}(`{3,}|~{3,})([^\r\n]*)$', candidate))
        if (len(fences) != 2 or fences[0][2].strip().lower() not in ('', 'json')
                or fences[1][2].strip() or fences[1][1][0] != fences[0][1][0]
                or len(fences[1][1]) < len(fences[0][1])):
            raise GlossaryAPIParseError('json_syntax', outer.pos) from None
        # A second JSON document outside the fence makes the intended answer ambiguous.
        for outside in (candidate[:fences[0].start()], candidate[fences[1].end():]):
            if outside.strip().startswith(('[', '{')):
                try:
                    value, _ = json.JSONDecoder().raw_decode(outside.lstrip())
                except json.JSONDecodeError:
                    continue
                if isinstance(value, (dict, list)):
                    raise GlossaryAPIParseError('json_structure')
        try:
            payload = json.loads(candidate[fences[0].end():fences[1].start()],
                                 object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        except json.JSONDecodeError as exc:
            raise GlossaryAPIParseError('json_syntax', fences[0].end() + exc.pos) from None
    if isinstance(payload, dict) and payload.keys() == {'entries'}:
        payload = payload['entries']
    elif wrapped:
        raise GlossaryAPIParseError('json_structure')
    return validate_entries(payload, stage)
