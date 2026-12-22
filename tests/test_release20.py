"""Synthetic regression cases for transferred callsigns and local diagnostics."""
import logging

import character_context as context
from character_store import digest
from monitoring import DiagnosticFormatter


def test_passage_callsign_addresses_only_the_confirmed_occurrence():
    intro = 'The crew reassigned Comet.'
    flight = 'Comet landed.'
    text = intro + ' ' + flight
    place = dict(form='Comet', chapter=1, offset=text.index(flight), quote=flight,
                 scope='passage', kind='callsign')
    pilot = dict(id='b', name='New Pilot', aliases=[], evidence=[], scopedForms=[place],
                 facts={'agreement': dict(value='feminine')})
    snap = dict(cards=[pilot], rules=context.RULE_VERSION, canonical={}, textHash=digest([text]))
    scenes = context.Scenes(snap, [text], [text], [0])
    block, refs = scenes.select(0, text)
    assert refs[0]['occurrence'] == 2
    assert 'Comet' in block and 'feminine' in block and '1-based)":2' in block
    assert 'Pilot' not in block and 'landed' not in block
    assert block == context.render_block(scenes.cards, refs)
    assert '1-based)":2' in context.render_block(scenes.cards, [dict(refs[0], compact=True)])
    scenes.split_position(0, text, [intro, flight])
    assert not scenes.select(0, intro)[0]
    assert 'occurrence' not in scenes.select(1, flight)[0]
    for other_place in (place, dict(place, offset=0, quote=intro)):
        other = dict(pilot, id='a', name='Other Pilot', scopedForms=[other_place])
        conflict = context.Scenes(dict(snap, cards=[pilot, other]), [text], [text], [0])
        assert conflict.select(0, text) == ('', [])


def test_local_diagnostics_remove_echoed_credentials():
    message = "HTTP 401 ?key=private1&v=3 {'Authorization': 'Bearer private2', 'x-api-key': 'private3'}"
    record = logging.LogRecord('api', logging.ERROR, '', 0, '%s', (message,), None)
    line = DiagnosticFormatter().format(record)
    assert 'private' not in line and '401' in line and line.count('[redacted]') == 3
