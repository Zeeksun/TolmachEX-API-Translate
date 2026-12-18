"""Cloud-provider decisions for Review Desk proposed fixes.

This module owns the remote call and the strict decision contract. It never
writes translation data: the browser applies every returned Final through the
Review Desk's existing revision-checked PATCH route, so cloud decisions cannot
bypass canonical-text, EPUB regrouping, or quality-result invalidation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests

import prompts
from frontier_glossary import (
    PROVIDERS, VerificationClient,
    FrontierGlossaryError,
    _api_key,
    _model_id,
    _post_json,
)
from translation_api import (
    TranslationAPIError,
    _read_message_content,
    build_translation_api_config,
    read_responses_text,
)


REVIEW_BATCH_SIZE = 5


@dataclass(frozen=True)
class FrontierReviewResult:
    decisions: List[Dict[str, Any]]
    provider: str
    provider_label: str
    model: str


def build_review_prompt(cases: List[Dict[str, Any]]) -> str:
    """Render the complete provider prompt from review cases."""
    return prompts.render(
        'review/frontier_decision',
        cases_json=json.dumps(cases, ensure_ascii=False, indent=2),
    )


def _openai(provider: str, prompt: str, api_key: str, model: str, client: Any,
            endpoint: Optional[str] = None, api_format: str = 'responses') -> str:
    if api_format == 'chat_completions':
        data = _post_json(
            provider, client, endpoint or 'https://api.openai.com/v1/chat/completions',
            headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
            payload={'model': model, 'messages': [{'role': 'user', 'content': prompt}],
                     'max_tokens': 12000},
        )
        return _read_message_content(data)
    payload = {'model': model, 'input': prompt}
    if provider == 'openai':
        payload['store'] = False
    data = _post_json(
        provider,
        client,
        endpoint or PROVIDERS[provider]['responses_url'],
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        payload=payload,
    )
    return read_responses_text(data)


def _anthropic(prompt: str, api_key: str, model: str, client: Any) -> str:
    data = _post_json(
        'anthropic',
        client,
        'https://api.anthropic.com/v1/messages',
        headers={
            'x-api-key': api_key,
            'anthropic-version': '2023-06-01',
            'Content-Type': 'application/json',
        },
        payload={
            'model': model,
            'max_tokens': 12000,
            'messages': [{'role': 'user', 'content': prompt}],
        },
    )
    return '\n'.join(
        block.get('text') or ''
        for block in data.get('content') or []
        if isinstance(block, dict) and block.get('type') == 'text'
    ).strip()


def _google(prompt: str, api_key: str, model: str, client: Any) -> str:
    data = _post_json(
        'google',
        client,
        f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
        headers={
            'x-goog-api-key': api_key,
            'Content-Type': 'application/json',
        },
        payload={
            'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
            'generationConfig': {
                'maxOutputTokens': 12000,
                'responseMimeType': 'application/json',
            },
        },
    )
    candidates = data.get('candidates') or []
    if not candidates or not isinstance(candidates[0], dict):
        return ''
    return '\n'.join(
        part.get('text') or ''
        for part in (candidates[0].get('content') or {}).get('parts') or []
        if isinstance(part, dict) and part.get('text')
    ).strip()


def _json_object(text: str) -> Dict[str, Any]:
    candidate = text.strip()
    if candidate.startswith('```') and candidate.endswith('```'):
        lines = candidate.splitlines()
        candidate = '\n'.join(lines[1:-1]).strip()
    try:
        payload = json.loads(candidate)
    except (TypeError, ValueError) as exc:
        raise FrontierGlossaryError(
            'The frontier model returned an unreadable Review Desk decision'
        ) from exc
    if not isinstance(payload, dict):
        raise FrontierGlossaryError(
            'The frontier model returned an unreadable Review Desk decision'
        )
    return payload


def _validated_decisions(
    cases: List[Dict[str, Any]],
    response_text: str,
) -> List[Dict[str, Any]]:
    payload = _json_object(response_text)
    returned = payload.get('decisions')
    if not isinstance(returned, list):
        raise FrontierGlossaryError(
            'The frontier model omitted Review Desk decisions'
        )

    expected_cases = {
        int(case['chunk_index']): case
        for case in cases
    }
    returned_cases: Dict[int, Dict[str, Any]] = {}
    for decision in returned:
        if not isinstance(decision, dict):
            raise FrontierGlossaryError(
                'The frontier model returned a malformed chunk decision'
            )
        chunk_index = decision.get('chunk_index')
        if type(chunk_index) is not int or chunk_index not in expected_cases:
            raise FrontierGlossaryError(
                'The frontier model changed a Review Desk chunk index'
            )
        if chunk_index in returned_cases:
            raise FrontierGlossaryError(
                'The frontier model duplicated a Review Desk chunk decision'
            )
        returned_cases[chunk_index] = decision

    if set(returned_cases) != set(expected_cases):
        raise FrontierGlossaryError(
            'The frontier model did not decide every Review Desk chunk'
        )

    validated = []
    for chunk_index, case in expected_cases.items():
        expected_issues = {
            int(issue['issue_index']): issue
            for issue in case['issues']
        }
        raw_choices = returned_cases[chunk_index].get('choices')
        if not isinstance(raw_choices, list):
            raise FrontierGlossaryError(
                f'The frontier model omitted choices for chunk {chunk_index + 1}'
            )
        choices: Dict[int, Dict[str, Any]] = {}
        for choice in raw_choices:
            if not isinstance(choice, dict):
                raise FrontierGlossaryError(
                    f'The frontier model returned a malformed choice for chunk {chunk_index + 1}'
                )
            issue_index = choice.get('issue_index')
            apply = choice.get('apply')
            reason = choice.get('reason')
            if type(issue_index) is not int or issue_index not in expected_issues:
                raise FrontierGlossaryError(
                    f'The frontier model changed an issue index for chunk {chunk_index + 1}'
                )
            if issue_index in choices:
                raise FrontierGlossaryError(
                    f'The frontier model duplicated an issue choice for chunk {chunk_index + 1}'
                )
            if type(apply) is not bool or not isinstance(reason, str) or not reason.strip():
                raise FrontierGlossaryError(
                    f'The frontier model returned a malformed choice for chunk {chunk_index + 1}'
                )
            choices[issue_index] = {
                'issue_index': issue_index,
                'apply': apply,
                'reason': reason.strip(),
            }
        if set(choices) != set(expected_issues):
            raise FrontierGlossaryError(
                f'The frontier model did not decide every issue for chunk {chunk_index + 1}'
            )

        original_final = str(case['final'])
        applied = []
        kept = []
        conflicts = []
        patches = []
        ordered_choices = []
        for issue_index in sorted(expected_issues):
            choice = choices[issue_index]
            ordered_choices.append(choice)
            if not choice['apply']:
                kept.append(issue_index)
                continue
            issue = expected_issues[issue_index]
            span = issue['span']
            start = original_final.find(span)
            end = start + len(span)
            # Use offsets in the original text so a fix cannot accidentally
            # edit a new phrase inserted by an earlier fix or another occurrence.
            if start < 0 or any(start < other_end and end > other_start
                                for other_start, other_end, _ in patches):
                choice['apply'] = False
                choice['reason'] += (
                    ' Left for manual review because the source span is missing '
                    'or overlaps another selected fix.'
                )
                kept.append(issue_index)
                conflicts.append(issue_index)
                continue
            patches.append((start, end, issue['replacement']))
            applied.append(issue_index)

        final_text = original_final
        for start, end, replacement in sorted(patches, reverse=True):
            final_text = final_text[:start] + replacement + final_text[end:]

        validated.append({
            'chunk_index': chunk_index,
            'revision': int(case['revision']),
            'text': final_text,
            'applied_issue_indexes': applied,
            'kept_issue_indexes': kept,
            'conflicting_issue_indexes': conflicts,
            'choices': ordered_choices,
        })
    return validated


def decide_review_cases(
    provider: str,
    cases: List[Dict[str, Any]],
    submitted_key: Optional[str] = None,
    submitted_model: Optional[str] = None,
    *,
    submitted_base_url: Optional[str] = None,
    api_format: str = 'responses',
    client: Any = requests,
    reasoning_effort: str = "auto",
) -> FrontierReviewResult:
    """Validate all batches before returning any changes to the Review Desk."""
    if provider not in PROVIDERS:
        raise FrontierGlossaryError('Choose a supported frontier provider', 400)
    if not cases:
        raise FrontierGlossaryError(
            'No open Review Desk chunks have applicable proposed fixes',
            400,
        )
    model = _model_id(provider, submitted_model)
    client = VerificationClient(client, provider, model, reasoning_effort, 'review')
    api_key = _api_key(provider, submitted_key)
    decisions = []
    for start in range(0, len(cases), REVIEW_BATCH_SIZE):
        batch = cases[start:start + REVIEW_BATCH_SIZE]
        prompt = build_review_prompt(batch)
        try:
            if provider == 'custom':
                try:
                    config = build_translation_api_config(
                        base_url=submitted_base_url or '', model=model, api_key=api_key,
                        api_format=api_format, reasoning_effort=reasoning_effort,
                    )
                except TranslationAPIError as exc:
                    raise FrontierGlossaryError(str(exc), 400) from exc
                response_text = _openai(
                    provider, prompt, api_key, model, client,
                    endpoint=config['endpoint'], api_format=api_format,
                )
            elif 'responses_url' in PROVIDERS[provider]:
                response_text = _openai(provider, prompt, api_key, model, client)
            elif provider == 'anthropic':
                response_text = _anthropic(prompt, api_key, model, client)
            else:
                response_text = _google(prompt, api_key, model, client)
            if not response_text:
                raise FrontierGlossaryError(
                    f"{PROVIDERS[provider]['label']} returned no Review Desk decision"
                )
            decisions.extend(_validated_decisions(batch, response_text))
        except FrontierGlossaryError as exc:
            batch_number = start // REVIEW_BATCH_SIZE + 1
            raise FrontierGlossaryError(
                f'Review Desk batch {batch_number}: {exc}', exc.status_code,
            ) from exc
    return FrontierReviewResult(
        decisions=decisions,
        provider=provider,
        provider_label=PROVIDERS[provider]['label'],
        model=model,
    )
