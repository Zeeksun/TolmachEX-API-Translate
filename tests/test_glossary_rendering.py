from glossary_rendering import GlossaryRendering, stable_cluster_decisions, visible_in_quote
from terminology import GlossaryTerm


def _record(source, target, mode='inflectable'):
    return {'source': source, 'target': target, 'mode': mode, 'count': 1}


def _decision(canonical, *forms, same=True):
    return {'canonical': canonical, 'forms': [canonical, *forms], 'same_entity': same}


def test_confirmed_variants_keep_distinct_literary_proposals_out_of_the_automatic_glossary():
    full = _record('William Fenwick', 'Уильям Фенвик')
    surname = _record('Fenwick', 'Фенвик')
    familiar = _record('Will', 'Уилл')
    unrelated = _record('Fenwicke', 'Фенвике')
    review = GlossaryRendering([_decision(full['source'], surname['source'], familiar['source'])], (), str)
    review.add_batch({'william fenwick', 'fenwicke'}, [full, surname, familiar, unrelated], {})
    assert review.records() == [full, unrelated]
    [conflict] = review.conflicts()
    assert conflict['type'] == 'entity'
    assert [item['target'] for item in conflict['choices']] == ['Уильям Фенвик', 'Фенвик', 'Уилл']
    assert review.entity('WILL') == 'william fenwick'
    assert review.entity('Fenwicke') == 'fenwicke'


def test_same_target_alias_does_not_create_a_separate_draft_entry():
    review = GlossaryRendering([_decision('Fenwick', 'Phennick')], (), str)
    canonical = _record('Fenwick', 'Фенвик')
    review.add_batch({'fenwick'}, [canonical, _record('Phennick', 'фенвик')], {})
    assert review.records() == [canonical]
    assert review.conflicts() == []


def test_similar_or_contradictory_entity_groups_are_not_merged_by_order():
    first = _decision('Fenwick', 'Will')
    another = _decision('Fenwicke', 'Will')
    rejected = _decision('Fenwick', 'Fenwicke', same=False)
    contradicted = _decision('Fenwick', 'Will', same=False)
    assert stable_cluster_decisions([first, another, rejected]) == [rejected]
    assert stable_cluster_decisions([first, contradicted]) == [contradicted]
    isolated = _decision('Tara Roe', 'Tara')
    assert stable_cluster_decisions([first, isolated, rejected]) == [first, isolated, rejected]


def test_duplicate_is_counted_and_different_translation_has_no_automatic_winner():
    review = GlossaryRendering((), (), str)
    first = _record('Lantern Tower', 'Башня Фонаря', 'exact')
    correction = _record('Lantern Tower', 'Фонарная башня', 'exact')
    review.add_batch({'lantern tower'}, [first], {})
    groups, refs = review.references(set(), ['We entered Lantern Tower.'])
    assert not groups
    assert refs == [{'source': first['source'], 'target': first['target'],
                     'mode': 'exact', 'status': 'previous proposal'}]
    stats = review.add_batch({'another'}, [first, correction], {'outside_batch_context': 1})
    assert stats == {'sent_candidates': 1, 'accepted_batch_candidates': 0, 'context_additions': 1,
                     'previously_processed_forms': 1, 'new_unique_records': 0, 'withheld_records': 1,
                     'new_conflicts': 1, 'rejected': {'outside_batch_context': 1}}
    assert not review.records()
    [conflict] = review.conflicts()
    assert [item['target'] for item in conflict['choices']] == [first['target'], correction['target']]


def test_shared_wording_is_an_anchor_and_alternatives_remain_for_review():
    approved = GlossaryTerm('Fenwick', 'Фенвик', 'exact', 'official')
    review = GlossaryRendering([_decision('Fenwick', 'Phennick')], [approved], str)
    _, refs = review.references({'fenwick'}, [])
    assert refs == [{'source': 'Fenwick', 'target': 'Фенвик', 'mode': 'exact', 'status': 'approved'}]
    review.add_batch({'fenwick'}, [_record('Fenwick', 'Фенуик'), _record('Phennick', 'Фенник')], {})
    assert not review.records()
    same_source, entity = review.conflicts()
    assert same_source['type'] == 'source' and entity['type'] == 'entity'
    assert same_source['choices'][0]['approved'] and entity['choices'][0]['approved']


def test_context_additions_use_exact_word_boundaries_without_requiring_cjk_spaces():
    assert visible_in_quote('Lantern Tower', ['Inside Lantern Tower, the lights were out.'])
    assert not visible_in_quote('York', ['She lived in Yorkshire.'])
    assert not visible_in_quote('Lantern Tower', ['Inside lantern tower, the lights were out.'])
    assert visible_in_quote('白塔', ['她走到白塔前。'])
