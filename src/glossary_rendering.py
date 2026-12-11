"""Reconcile the external glossary model's proposals by source and entity."""

import re
import unicodedata
from collections import defaultdict
from itertools import combinations

from terminology import TerminologyManager


def _key(source):
    return source.strip().casefold()


def _target(record):
    return ' '.join(record['target'].casefold().split())


def visible_in_quote(source, quotes):
    """Match literal source text at a word boundary where the script uses spaces."""
    def needs_boundary(char):
        return char.isalnum() and not unicodedata.name(char, '').startswith((
            'CJK', 'HIRAGANA', 'KATAKANA', 'THAI', 'LAO', 'KHMER', 'MYANMAR',
        ))

    pattern = re.escape(source)
    if needs_boundary(source[0]):
        pattern = r'(?<!\w)' + pattern
    if needs_boundary(source[-1]):
        pattern += r'(?!\w)'
    return any(re.search(pattern, quote) for quote in quotes)


def stable_cluster_decisions(decisions, canonical_form=str):
    """Do not resolve overlapping or contradictory rulings by array order."""
    negative_pairs = set()
    positive = defaultdict(set)
    normalized = []
    for decision in decisions:
        forms = frozenset(map(_key, decision['forms']))
        if decision['same_entity']:
            canonical = _key(canonical_form(decision['canonical']))
            forms = forms | {canonical}
            for form in forms:
                positive[form].add((forms, canonical))
        else:
            negative_pairs.update(frozenset(pair) for pair in combinations(sorted(forms), 2))
        normalized.append((decision, forms))
    return [
        decision for decision, forms in normalized
        if not decision['same_entity'] or not (
            any(len(positive[form]) > 1 for form in forms)
            or any(pair <= forms for pair in negative_pairs)
        )
    ]


class GlossaryRendering:
    def __init__(self, decisions, approved_terms, canonical_form):
        self.forms = {}
        self.entity_keys = {}
        for decision in decisions:
            if not decision['same_entity']:
                continue
            canonical = canonical_form(decision['canonical'])
            forms = list(dict.fromkeys([canonical, *decision['forms']]))
            self.forms[_key(canonical)] = forms
            self.entity_keys.update((_key(form), _key(canonical)) for form in forms)
        self.approved = {
            _key(term.source): {'source': term.source, 'target': term.target,
                                'mode': term.mode, 'approved': True}
            for term in approved_terms
        }
        self.proposals = {}
        self.statistics = []

    def entity(self, source):
        key = _key(source)
        return self.entity_keys.get(key, key)

    def references(self, sent, quotes):
        groups = [self.forms[key] for key in self.forms if key in sent or
                  any(visible_in_quote(form, quotes) for form in self.forms[key])]
        related = {_key(form) for forms in groups for form in forms}
        references = []
        for key in sorted(self.approved.keys() | self.proposals.keys()):
            choices = self.choices(key)
            if key in sent or key in related or visible_in_quote(choices[0]['source'], quotes):
                references.extend({
                    'source': choice['source'], 'target': choice['target'], 'mode': choice['mode'],
                    'status': 'approved' if choice.get('approved') else
                    'unresolved proposal' if len(choices) > 1 else 'previous proposal',
                } for choice in choices)
        return groups, references

    def choices(self, key):
        proposals = self.proposals.get(key, {})
        approved = self.approved.get(key)
        if approved is None:
            return list(proposals.values())
        approved_key = (_target(approved), approved['mode'])
        return [approved, *(item for key, item in proposals.items() if key != approved_key)]

    def add_batch(self, sent, records, rejected):
        previous = set(self.proposals)
        ready_before = {_key(record['source']) for record in self.records()}
        conflicts_before = {conflict['id'] for conflict in self.conflicts()}
        returned = set()
        for record in records:
            key = _key(record['source'])
            returned.add(key)
            choices = self.proposals.setdefault(key, {})
            choices.setdefault((_target(record), record['mode']), record)
        ready_after = {_key(record['source']) for record in self.records()}
        conflicts_after = {conflict['id'] for conflict in self.conflicts()}
        stats = {
            'sent_candidates': len(sent),
            'accepted_batch_candidates': len(returned & sent),
            'context_additions': len(returned - sent),
            'previously_processed_forms': len(returned & previous),
            'new_unique_records': len(ready_after - ready_before),
            'withheld_records': len(ready_before - ready_after),
            'new_conflicts': len(conflicts_after - conflicts_before),
            'rejected': rejected,
        }
        self.statistics.append(stats)
        return stats

    def records(self):
        # A conflicting same-form proposal has no automatic winner. A linked
        # spelling can have a legitimate translation of its own, so it remains
        # an explicit review choice rather than inheriting the canonical string.
        return [
            next(iter(choices.values()))
            for key, choices in self.proposals.items()
            if len(choices) == 1 and self.entity(key) == key and key not in self.approved
        ]

    def conflicts(self):
        conflicts = []
        for key in sorted(self.proposals):
            choices = self.choices(key)
            if len(choices) > 1:
                conflicts.append(self._conflict('source', key, choices[0]['source'], choices))
        for canonical, forms in self.forms.items():
            reference = self.choices(canonical)
            anchor_targets = {_target(item) for item in reference}
            approved_aliases = [self.approved[_key(form)] for form in forms
                                if _key(form) != canonical and _key(form) in self.approved]
            differing = [
                proposal for form in forms if _key(form) != canonical and _key(form) not in self.approved
                for proposal in self.choices(_key(form))
                if _target(proposal) not in anchor_targets or len(reference) > 1
            ]
            differing_approvals = [item for item in approved_aliases if _target(item) not in anchor_targets]
            canonical_needs_review = canonical not in self.approved and reference and differing_approvals
            if differing or canonical_needs_review:
                conflicts.append(self._conflict('entity', canonical, forms[0],
                                                reference + approved_aliases + differing))
        return conflicts

    @staticmethod
    def _conflict(kind, key, canonical, choices):
        return {
            'id': f'{kind}:{key}', 'type': kind, 'canonical': canonical,
            'sources': list(dict.fromkeys(item['source'] for item in choices)),
            'choices': [
                {name: item[name] for name in ('source', 'target', 'mode')}
                | {'approved': item.get('approved', False)}
                for item in choices
            ],
        }


def is_glossary_line(record):
    line = TerminologyManager.format_line(record['source'], record['target'], record['mode'])
    if len(line.splitlines()) != 1:
        return False
    try:
        terms = TerminologyManager.from_text(line).terms
    except ValueError:
        return False
    return len(terms) == 1 and (terms[0].source, terms[0].target, terms[0].mode, terms[0].note) == (
        record['source'], record['target'], record['mode'], '',
    )
