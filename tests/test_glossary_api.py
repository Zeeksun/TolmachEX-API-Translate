import pytest

from glossary_api import (
    GlossaryAPIParseError,
    parse_entity_array,
    split_book_for_api,
)


def test_split_book_for_api_bounds_requests_and_overlaps():
    text = ("A paragraph about Elizabeth and Mr. Darcy.\n\n" * 1200)
    parts = split_book_for_api(text, max_chars=5000, overlap_chars=250)
    assert len(parts) > 1
    assert all(len(part) <= 5000 for part in parts)
    assert all(part.strip() for part in parts)
    # The overlap means at least one boundary passage is represented twice.
    assert any(parts[i][-100:] in parts[i + 1] for i in range(len(parts) - 1))


def test_empty_book_has_no_excerpts():
    assert split_book_for_api('  ') == []


def test_parse_entity_array_accepts_json_and_fenced_json():
    expected = [{'surface': 'Elizabeth Bennet', 'kind': 'person'}]
    assert parse_entity_array('[{"surface":"Elizabeth Bennet","kind":"person"}]') == expected
    assert parse_entity_array('```json\n[{"surface":"Elizabeth Bennet","kind":"person"}]\n```') == expected
    assert parse_entity_array('[]') == []


def test_parse_entity_array_rejects_prose_or_malformed_json():
    with pytest.raises(GlossaryAPIParseError):
        parse_entity_array('I found Elizabeth Bennet.')
    with pytest.raises(GlossaryAPIParseError):
        parse_entity_array('[{"surface":]')
