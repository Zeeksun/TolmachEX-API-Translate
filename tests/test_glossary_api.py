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
    expected = [{'surface': 'Elizabeth Bennet', 'kind': 'person', 'variants': [], 'evidence': []}]
    document = '[{"surface":"Elizabeth Bennet","kind":"person","variants":[],"evidence":[]}]'
    assert parse_entity_array(document) == expected
    assert parse_entity_array(f'Notes [example]\n```json\n{document}\n```') == expected
    assert parse_entity_array(f'{{"entries":{document}}}', wrapped=True) == expected
    assert parse_entity_array('[]') == []
    assert parse_entity_array('{"entries":[]}', wrapped=True) == []


def test_parse_entity_array_rejects_prose_or_malformed_json():
    with pytest.raises(GlossaryAPIParseError):
        parse_entity_array('I found Elizabeth Bennet.')
    with pytest.raises(GlossaryAPIParseError):
        parse_entity_array('[{"surface":]')


@pytest.mark.parametrize(('raw', 'code'), [
    ('Notes [example] []', 'json_syntax'),
    ('[{"surface":"Term","kind":"term","variants":[]', 'json_syntax'),
    ('[{"surface":"Term","kind":"term","variants":[]}]', 'json_structure'),
    ('[{"surface":"Term","kind":"term","variants":[1],"evidence":[]}]', 'json_structure'),
    ('{"entries":[],"entries":[]}', 'json_structure'),
    ('```json\n[]\n```\n```json\n[]\n```', 'json_syntax'),
    ('[]\n```json\n[]\n```', 'json_structure'),
])
def test_rejects_ambiguous_malformed_and_wrong_schema(raw, code):
    with pytest.raises(GlossaryAPIParseError) as error:
        parse_entity_array(raw)
    assert error.value.code == code
