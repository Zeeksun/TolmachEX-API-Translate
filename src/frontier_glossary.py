"""Frontier-provider calls for web-grounded glossary verification.

The browser sends a provider choice and, optionally, a session-only API key.
Provider secrets are never logged or persisted here. Every response is checked
before it can reach the Apply button: web search must actually have run, every
source term must be preserved in order, and every output line must contain a
translation plus one explicit glossary mode.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from terminology import split_note
from translation_api import (
    OPENAI_RESPONSES_URL, REASONING_EFFORTS, _error_details, _unsupported,
    TranslationAPIError,
    build_translation_api_config,
    RETRYABLE_STATUSES,
    RETRY_DELAYS,
    read_responses_text,
    retry_delay,
)


PROVIDERS: Dict[str, Dict[str, str]] = {
    'openai': {
        'label': 'OpenAI',
        'model': 'gpt-5.6-luna',
        'env_key': 'OPENAI_API_KEY',
        'responses_url': OPENAI_RESPONSES_URL,
    },
    'custom': {
        'label': 'Custom',
        'model': 'gpt-5.6-luna',
        'env_key': 'CUSTOM_API_KEY',
    },
    'anthropic': {
        'label': 'Anthropic',
        'model': 'claude-haiku-4-5-20251001',
        'env_key': 'ANTHROPIC_API_KEY',
    },
    'google': {
        'label': 'Google',
        'model': 'gemini-3.5-flash-lite',
        'env_key': 'GEMINI_API_KEY',
    },
}

FRONTIER_READ_TIMEOUT = 600
LOCAL_ENV_FILE = Path(os.environ.get(
    'TOLMACH_PORTABLE_CONFIG', Path(__file__).resolve().parents[1],
)) / '.env.local'
LOCAL_ENV_NAMES = {
    'OPENAI_API_KEY',
    'CUSTOM_API_KEY',
    'BASISWEB_API_KEY',
    'ANTHROPIC_API_KEY',
    'GEMINI_API_KEY',
    'GOOGLE_API_KEY',
}
VALID_MODES = {'exact', 'inflectable', 'preferred'}
MODEL_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
def parse_output_line(line: str) -> Optional[Tuple[str, str, str]]:
    """Split ``source => target | mode`` into its three parts, or return None.

    Plain string splitting, not a regex: the pattern this replaces put a lazy
    ``.+?`` next to ``\\s*`` twice, so a provider response padded with spaces
    took quadratic time to reject. The source ends at the first ``=>`` and the
    mode starts after the last ``|``, which is what that pattern matched.
    """
    source, arrow, rest = line.partition('=>')
    target, bar, mode = rest.rpartition('|')
    source, target, mode = source.strip(), target.strip(), mode.strip().lower()
    if not arrow or not bar or not source or not target or mode not in VALID_MODES:
        return None
    return source, target, mode


class FrontierGlossaryError(RuntimeError):
    """A safe error whose text may be shown in the browser."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _local_env_values() -> Dict[str, str]:
    """Read only supported keys from the ignored, owner-only local env file."""
    if not LOCAL_ENV_FILE.exists():
        return {}
    if LOCAL_ENV_FILE.is_symlink():
        raise FrontierGlossaryError(
            '.env.local must be a regular file, not a symbolic link',
            400,
        )
    if os.name != 'nt':
        file_mode = stat.S_IMODE(LOCAL_ENV_FILE.stat().st_mode)
        if file_mode & 0o077:
            raise FrontierGlossaryError(
                '.env.local permissions are too open; run chmod 600 .env.local',
                400,
            )

    values: Dict[str, str] = {}
    try:
        lines = LOCAL_ENV_FILE.read_text(encoding='utf-8').splitlines()
    except OSError as exc:
        raise FrontierGlossaryError(
            '.env.local could not be read safely',
            400,
        ) from exc

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        name, value = line.split('=', 1)
        name = name.strip()
        if name not in LOCAL_ENV_NAMES:
            continue
        value = value.strip()
        if (
            len(value) >= 2
            and value[0] == value[-1]
            and value[0] in {'"', "'"}
        ):
            value = value[1:-1]
        if value:
            values[name] = value
    return values


@dataclass(frozen=True)
class FrontierResult:
    glossary: str
    provider: str
    provider_label: str
    model: str
    changes: List[Dict[str, str]]
    searched: bool


# Ordered model prefixes. Both settings and request validation use this list.
_STANDARD = ['low', 'medium', 'high']
_DEEP = [*_STANDARD, 'xhigh', 'max']
_OPENAI = [
    ('gpt-6.2-sol', _DEEP), ('gpt-6.2-astra', _DEEP), ('gpt-6.3-astra', _DEEP),
    ('gpt-6-luna', ['none', *_DEEP]), ('gpt-6.1-terra', ['none', *_DEEP]),
    ('gpt-6.1-sol', [*_STANDARD, 'xhigh']), ('gpt-4', []), ('gpt-3.', []),
    ('o3', _STANDARD), ('o4-mini', _STANDARD), ('o1', _STANDARD),
    ('', sorted(REASONING_EFFORTS - {'auto'})),
]
EFFORT_RULES = {
    'openai': _OPENAI, 'custom': _OPENAI,
    'anthropic': [('claude-opus-4-5', _STANDARD),
                  ('claude-opus-4-6', [*_STANDARD, 'max']), ('claude-sonnet-4-6', [*_STANDARD, 'max']),
                  *((prefix, _DEEP) for prefix in ('claude-opus-4-7', 'claude-opus-4-8', 'claude-opus-5',
                       'claude-sonnet-5', 'claude-haiku-5-5', 'claude-fable-', 'claude-mythos-')), ('', [])],
    'google': [('gemini-3-pro', ['low', 'high']), ('gemini-3.1-pro', _STANDARD),
               ('gemini-3.8-flash', _STANDARD), ('gemini-3', ['minimal', *_STANDARD]),
               ('gemini-4-carbon', _STANDARD), ('gemini-4', [*_STANDARD, 'xhigh']), ('', [])],
}
EFFORT_ERROR = 'The provider or model does not support this reasoning effort. Choose another level or Provider default.'


def verification_effort(provider, model, value='auto'):
    if value == 'auto':
        return value
    rules = EFFORT_RULES.get(provider, ())
    allowed = next((levels for prefix, levels in rules if model.lower().startswith(prefix)), ())
    if not isinstance(value, str) or value not in allowed:
        raise FrontierGlossaryError(EFFORT_ERROR, 400)
    return value


def effort_rejected(response):
    return response.status_code in (400, 422) and _unsupported(
        _error_details(response), ('reasoning', 'reasoning_effort', 'reasoning.effort',
                                   'output_config', 'effort', 'thinkingconfig', 'thinkinglevel'))


class VerificationClient:
    """Apply the selected level at the HTTP boundary, including continuations."""
    def __init__(self, client, provider, model, effort, operation):
        self.client, self.provider, self.model, self.operation = client, provider, model, operation
        self.effort = verification_effort(provider, model, effort)

    def post(self, url, **kwargs):
        body = kwargs['json']
        value = self.effort
        if value != 'auto':
            if self.provider == 'anthropic':
                body.setdefault('output_config', {})['effort'] = value
            elif self.provider == 'google':
                body.setdefault('generationConfig', {})['thinkingConfig'] = {'thinkingLevel': value.upper()}
            elif 'messages' in body:
                body['reasoning_effort'] = value
                if 'max_tokens' in body:
                    body['max_completion_tokens'] = body.pop('max_tokens')
            else:
                body['reasoning'] = {'effort': value}
        sent = (body.get('reasoning_effort') or body.get('reasoning', {}).get('effort')
                or body.get('output_config', {}).get('effort')
                or body.get('generationConfig', {}).get('thinkingConfig', {}).get('thinkingLevel'))
        if (sent or 'auto').lower() != value:
            raise FrontierGlossaryError(EFFORT_ERROR, 400)
        response = self.client.post(url, **kwargs)
        usage = {}
        if 200 <= response.status_code < 300:
            try:
                data = response.json()
                if isinstance(data, dict):
                    usage = data.get('usage') or data.get('usageMetadata') or {}
            except ValueError:
                pass
        details = (usage.get('output_tokens_details') or usage.get('completion_tokens_details') or {}) if isinstance(usage, dict) else {}
        tokens = details.get('reasoning_tokens') if isinstance(details, dict) else None
        if self.provider == 'google' and isinstance(usage, dict):
            tokens = usage.get('thoughtsTokenCount')
        logging.getLogger('translation_logger').info(
            'Verification operation=%s provider=%s model=%s selected_reasoning=%s sent_reasoning=%s http=%s reasoning_tokens=%s',
            self.operation, self.provider, self.model, value, sent, response.status_code, tokens if type(tokens) is int else None)
        if value != 'auto' and effort_rejected(response):
            raise FrontierGlossaryError(EFFORT_ERROR, 400)
        return response


def provider_catalog() -> List[Dict[str, Any]]:
    """Public provider metadata, with secret availability but never values."""
    try:
        local_values = _local_env_values()
    except FrontierGlossaryError:
        local_values = {}
    catalog = []
    for provider, details in PROVIDERS.items():
        env_names = [details['env_key']]
        if provider == 'custom':
            env_names.append('BASISWEB_API_KEY')
        if provider == 'google':
            env_names.append('GOOGLE_API_KEY')
        catalog.append({
            'id': provider,
            'label': details['label'],
            'effort_rules': EFFORT_RULES[provider],
            'model': details['model'],
            'environment_key_available': any(
                bool(os.environ.get(name, '').strip() or local_values.get(name))
                for name in env_names
            ),
        })
    return catalog


def _api_key(provider: str, submitted_key: Optional[str]) -> str:
    if provider not in PROVIDERS:
        raise FrontierGlossaryError('Choose a supported frontier provider', 400)
    if isinstance(submitted_key, str) and submitted_key.strip():
        return submitted_key.strip()

    local_values = _local_env_values()
    env_names = [PROVIDERS[provider]['env_key']]
    if provider == 'custom':
        env_names.append('BASISWEB_API_KEY')
    if provider == 'google':
        env_names.append('GOOGLE_API_KEY')
    for name in env_names:
        value = os.environ.get(name, '').strip() or local_values.get(name, '')
        if value:
            return value
    raise FrontierGlossaryError(
        f"Add a {PROVIDERS[provider]['label']} API key in Settings first",
        400,
    )


def _safe_http_error(provider: str, response: requests.Response) -> FrontierGlossaryError:
    label = PROVIDERS[provider]['label']
    if provider == 'custom' and response.status_code == 400:
        try:
            data = response.json()
            error = data.get('error') if isinstance(data, dict) else None
            detail = error.get('message', '') if isinstance(error, dict) else str(error or '')
        except (ValueError, AttributeError):
            detail = ''
        lowered = detail.lower()
        if 'web_search' in lowered and any(
            word in lowered for word in ('unsupported', 'not supported', 'unknown', 'unavailable')
        ):
            return FrontierGlossaryError(
                'The selected Custom API does not support web search; '
                'the glossary was not treated as verified', 400,
            )
    if response.status_code in {401, 403}:
        message = f'{label} rejected the API key'
    elif response.status_code == 429:
        message = f'{label} rate limit or account quota was reached'
    else:
        message = f'{label} request failed (HTTP {response.status_code})'
    return FrontierGlossaryError(message)


def _model_id(provider: str, submitted_model: Optional[str]) -> str:
    if submitted_model is None or not submitted_model.strip():
        return PROVIDERS[provider]['model']
    model = submitted_model.strip()
    if not MODEL_ID.fullmatch(model):
        raise FrontierGlossaryError(
            'Model name may contain only letters, numbers, dots, colons, '
            'underscores, and hyphens',
            400,
        )
    return model


def _post_json(
    provider: str,
    client: Any,
    url: str,
    *,
    headers: Dict[str, str],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    for delay in (*RETRY_DELAYS, None):
        try:
            response = client.post(
                url,
                headers=headers,
                json=payload,
                timeout=(10, FRONTIER_READ_TIMEOUT),
                allow_redirects=False,
            )
        except requests.Timeout:
            raise FrontierGlossaryError(
                f"{PROVIDERS[provider]['label']} request timed out"
            ) from None
        except requests.RequestException:
            raise FrontierGlossaryError(
                f"{PROVIDERS[provider]['label']} could not be reached"
            ) from None
        if response.status_code not in RETRYABLE_STATUSES or delay is None:
            break
        wait = retry_delay(response, delay)
        response.close()
        time.sleep(wait)

    if not 200 <= response.status_code < 300:
        raise _safe_http_error(provider, response)
    try:
        data = response.json()
    except ValueError as exc:
        raise FrontierGlossaryError(
            f"{PROVIDERS[provider]['label']} returned an unreadable response"
        ) from exc
    if not isinstance(data, dict):
        raise FrontierGlossaryError(
            f"{PROVIDERS[provider]['label']} returned an unreadable response"
        )
    return data


def _openai(
    provider: str,
    prompt: str,
    api_key: str,
    model: str,
    client: Any,
    endpoint: Optional[str] = None,
) -> Tuple[str, bool]:
    payload = {
        'model': model,
        'input': prompt,
        'tools': [{'type': 'web_search', 'search_context_size': 'high'}],
        'tool_choice': 'auto',
    }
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
    output = data.get('output')
    searched = isinstance(output, list) and any(
        isinstance(item, dict) and item.get('type') == 'web_search_call'
        for item in output
    )
    return read_responses_text(data), searched


def _anthropic(
    prompt: str,
    api_key: str,
    model: str,
    client: Any,
) -> Tuple[str, bool]:
    messages: List[Dict[str, Any]] = [{'role': 'user', 'content': prompt}]
    searched = False
    final_data: Dict[str, Any] = {}
    for _ in range(2):
        final_data = _post_json(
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
                'messages': messages,
                'tools': [{
                    'type': 'web_search_20250305',
                    'name': 'web_search',
                    'max_uses': 12,
                }],
            },
        )
        content = final_data.get('content') or []
        usage = final_data.get('usage') or {}
        server_usage = usage.get('server_tool_use') or {}
        searched = searched or bool(server_usage.get('web_search_requests'))
        searched = searched or any(
            isinstance(block, dict)
            and (
                block.get('type') == 'web_search_tool_result'
                or (
                    block.get('type') == 'server_tool_use'
                    and block.get('name') == 'web_search'
                )
            )
            for block in content
        )
        if final_data.get('stop_reason') != 'pause_turn':
            break
        messages.append({'role': 'assistant', 'content': content})

    if final_data.get('stop_reason') == 'pause_turn':
        raise FrontierGlossaryError(
            'Anthropic paused the verification before producing a glossary'
        )
    text = '\n'.join(
        block.get('text') or ''
        for block in final_data.get('content') or []
        if isinstance(block, dict) and block.get('type') == 'text'
    ).strip()
    return text, searched


def _google(
    prompt: str,
    api_key: str,
    model: str,
    client: Any,
) -> Tuple[str, bool]:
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
            'tools': [{'google_search': {}}],
            'generationConfig': {'maxOutputTokens': 12000},
        },
    )
    candidates = data.get('candidates') or []
    if not candidates or not isinstance(candidates[0], dict):
        return '', False
    candidate = candidates[0]
    metadata = candidate.get('groundingMetadata') or {}
    searched = bool(
        metadata.get('webSearchQueries') or metadata.get('groundingChunks')
    )
    parts = (candidate.get('content') or {}).get('parts') or []
    text = '\n'.join(
        part.get('text') or ''
        for part in parts
        if isinstance(part, dict) and part.get('text')
    ).strip()
    return text, searched


def _source_from_input_line(line: str) -> str:
    if '\t' in line:
        return line.split('\t', 1)[0].strip()
    if '=>' in line:
        return line.split('=>', 1)[0].strip()
    if '=' in line:
        return line.split('=', 1)[0].strip()
    if '|' in line:
        return line.split('|', 1)[0].strip()
    return line.strip()


def _input_entries(glossary: str) -> List[Tuple[str, str]]:
    entries = []
    for raw_line in glossary.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        source = _source_from_input_line(line)
        if not source:
            raise FrontierGlossaryError(
                'A damaged glossary line has no recoverable source term',
                400,
            )
        entries.append((source, line))
    if not entries:
        raise FrontierGlossaryError('Add at least one glossary entry first', 400)
    return entries


def strip_notes(glossary: str) -> str:
    """The glossary as the provider is allowed to see it.

    A note is what the author knows about the book that the text does not say
    outright. A model checking a rendering against published editions has no
    standing to confirm one, change one, or invent one — and a note it never
    received cannot be damaged, dropped, or hallucinated. So notes are taken
    out before the call and put back verbatim after it, matched by source term.
    That also keeps the provider's output contract exactly as strict as it was:
    ``parse_output_line`` still ends at the mode.
    """
    return '\n'.join(split_note(line)[0] for line in glossary.splitlines())


def validate_frontier_output(
    original_glossary: str,
    candidate_glossary: str,
) -> Tuple[str, List[Dict[str, str]]]:
    """Validate and normalize a provider response without inventing fallbacks."""
    original_entries = _input_entries(original_glossary)
    candidate_lines = [
        line.strip() for line in candidate_glossary.splitlines() if line.strip()
    ]
    if len(candidate_lines) != len(original_entries):
        raise FrontierGlossaryError(
            'The frontier model changed the number of glossary entries'
        )

    normalized = []
    changes = []
    for index, ((expected_source, before_line), line) in enumerate(
        zip(original_entries, candidate_lines),
        start=1,
    ):
        parsed = parse_output_line(line)
        if not parsed:
            raise FrontierGlossaryError(
                f'The frontier model returned a malformed glossary line {index}'
            )
        source, target, mode = parsed
        if source != expected_source:
            raise FrontierGlossaryError(
                f'The frontier model changed source term on line {index}'
            )
        if not target or mode not in VALID_MODES:
            raise FrontierGlossaryError(
                f'The frontier model returned a malformed glossary line {index}'
            )
        # The author's note is put back for display, but never counted as a
        # change: it was in the entry before the call and it is in the entry
        # after it, and the review list exists to show what the provider did.
        before, note = split_note(before_line)
        verified = f'{source} => {target} | {mode}'
        after = f'{verified} {{{note}}}' if note else verified
        normalized.append(after)
        if before != verified:
            # Both sides of the diff are note-free on purpose. `before` is
            # stripped so an unchanged entry is not reported at all, and a
            # stripped `before` beside an annotated `after` read as though the
            # provider had written the note — the one thing this path guarantees
            # it cannot do:
            #   before = 'Hermione => Гермиона | inflectable'
            #   after  = 'Hermione => Гермиона | preferred {the heroine, a girl}'
            # The provider never saw a note (strip_notes), never returned one
            # (parse_output_line rejects it), so the diff is exactly "what the
            # provider changed". The note still reaches the editor through
            # `normalized`, which is what index.html applies.
            changes.append({
                'source': source,
                'entry': str(index - 1),
                'group': source.casefold(),
                'before': before,
                'after': verified,
            })
    return '\n'.join(normalized), changes


def verify_glossary(
    provider: str,
    prompt: str,
    original_glossary: str,
    submitted_key: Optional[str] = None,
    submitted_model: Optional[str] = None,
    base_url: Optional[str] = None,
    api_format: str = 'responses',
    *,
    client: Any = requests,
    reasoning_effort: str = "auto",
) -> FrontierResult:
    """Call one selected provider and validate its web-grounded answer."""
    if provider not in PROVIDERS:
        raise FrontierGlossaryError('Choose a supported frontier provider', 400)
    model = _model_id(provider, submitted_model)
    client = VerificationClient(client, provider, model, reasoning_effort, 'glossary')
    api_key = _api_key(provider, submitted_key)
    if provider == 'custom':
        if api_format != 'responses':
            raise FrontierGlossaryError(
                'The selected Custom API format does not support web search. '
                'Choose OpenAI Responses API for glossary verification.', 400,
            )
        try:
            config = build_translation_api_config(
                base_url=base_url or '', model=model, api_key=api_key,
                api_format=api_format, reasoning_effort=reasoning_effort,
            )
        except TranslationAPIError as exc:
            raise FrontierGlossaryError(str(exc), 400) from exc
        candidate, searched = _openai(
            provider, prompt, api_key, model, client, endpoint=config['endpoint'],
        )
    elif 'responses_url' in PROVIDERS[provider]:
        candidate, searched = _openai(provider, prompt, api_key, model, client)
    elif provider == 'anthropic':
        candidate, searched = _anthropic(prompt, api_key, model, client)
    elif provider == 'google':
        candidate, searched = _google(prompt, api_key, model, client)
    else:  # _api_key already guards this; keep the dispatch total.
        raise FrontierGlossaryError('Choose a supported frontier provider', 400)

    if not searched:
        raise FrontierGlossaryError(
            f"{PROVIDERS[provider]['label']} did not use web search; "
            'the glossary was not treated as verified'
        )
    if not candidate:
        raise FrontierGlossaryError(
            f"{PROVIDERS[provider]['label']} returned no corrected glossary"
        )
    glossary, changes = validate_frontier_output(original_glossary, candidate)
    details = PROVIDERS[provider]
    return FrontierResult(
        glossary=glossary,
        provider=provider,
        provider_label=details['label'],
        model=model,
        changes=changes,
        searched=True,
    )
