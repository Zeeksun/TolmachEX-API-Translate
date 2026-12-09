"""Chat Completions and Responses API calls for translation and glossary preparation.

API credentials are supplied for the active browser session and are never
written to the translation database or application logs. Only non-secret
provider settings and aggregate token usage are persisted with a translation.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Tuple
from urllib.parse import urlsplit, urlunsplit

import requests


MODEL_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$')
REASONING_EFFORTS = {'auto', 'none', 'low', 'medium', 'high', 'xhigh', 'max'}
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (2, 5, 10)
READ_TIMEOUT_SECONDS = 300
MAX_COMPLETION_TOKENS = 8192
OPENAI_RESPONSES_URL = 'https://api.openai.com/v1/responses'


class TranslationAPIError(RuntimeError):
    """Safe API error text that can be shown in Tolmach's interface."""


def build_translation_api_config(
    *,
    base_url: str,
    model: str,
    api_key: str,
    reasoning_effort: str = 'none',
    api_format: str = 'chat_completions',
) -> Dict[str, str]:
    """Validate settings and return a request-ready config without logging it."""
    base_url = (base_url or '').strip().rstrip('/')
    model = (model or '').strip()
    api_key = (api_key or '').strip()
    reasoning_effort = (reasoning_effort or 'none').strip().lower()
    api_format = (api_format or 'chat_completions').strip().lower()
    if api_format not in {'responses', 'chat_completions'}:
        raise TranslationAPIError('Choose a supported API format.')

    if not base_url or len(base_url) > 512 or any(char.isspace() for char in base_url):
        raise TranslationAPIError('Enter a valid API Base URL (maximum 512 characters).')
    if not model or not MODEL_ID_RE.fullmatch(model):
        raise TranslationAPIError(
            'Enter a model ID using letters, numbers, dots, colons, slashes, '
            'underscores, or hyphens.'
        )
    if not api_key or len(api_key) > 4096:
        raise TranslationAPIError('Enter a valid API key in Settings.')
    if reasoning_effort not in REASONING_EFFORTS:
        raise TranslationAPIError('Choose a supported reasoning effort.')

    try:
        parsed = urlsplit(base_url)
        # Accessing .port also validates malformed/out-of-range port values.
        _ = parsed.port
    except ValueError as exc:
        raise TranslationAPIError('The API Base URL is not valid.') from exc

    if (
        parsed.scheme not in {'http', 'https'}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise TranslationAPIError(
            'API Base URL must be an http(s) URL without credentials, query, or fragment.'
        )

    # Do not send bearer keys over clear-text HTTP to a remote host. Plain HTTP
    # remains available for localhost and local OpenAI-compatible servers.
    host = parsed.hostname.lower().strip('[]')
    local_hosts = {'localhost', '127.0.0.1', '::1'}
    if parsed.scheme == 'http' and host not in local_hosts:
        raise TranslationAPIError(
            'Use HTTPS for remote API endpoints. HTTP is allowed only for localhost.'
        )

    path = parsed.path.rstrip('/')
    protocol = 'responses' if api_format == 'responses' else 'chat'
    suffix = '/responses' if protocol == 'responses' else '/chat/completions'
    if path.endswith(suffix):
        canonical_base_path = path[:-len(suffix)]
    else:
        canonical_base_path = path
    endpoint_path = f'{canonical_base_path}{suffix}' or suffix

    endpoint = urlunsplit((
        parsed.scheme,
        parsed.netloc,
        endpoint_path,
        '',
        '',
    ))
    canonical_base_url = urlunsplit((
        parsed.scheme,
        parsed.netloc,
        canonical_base_path,
        '',
        '',
    )).rstrip('/')

    return {
        'base_url': canonical_base_url,
        'endpoint': endpoint,
        'protocol': protocol,
        'api_format': api_format,
        'model': model,
        'api_key': api_key,
        'reasoning_effort': reasoning_effort,
    }


def _response_error_message(response: requests.Response) -> str:
    if response.status_code in {401, 403}:
        return 'The API provider rejected the API key (HTTP 401/403).'
    if response.status_code == 429:
        return 'The API provider rate limit or account quota was reached (HTTP 429).'
    if response.status_code in RETRYABLE_STATUSES:
        return f'The API provider is temporarily unavailable (HTTP {response.status_code}).'
    return f'The API provider rejected the translation request (HTTP {response.status_code}).'


def _read_message_content(data: Dict[str, Any]) -> str:
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ''
    message = choices[0].get('message') or {}
    if not isinstance(message, dict):
        return ''
    content = message.get('content')
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                value = part.get('text')
                if isinstance(value, str) and value:
                    parts.append(value)
        return ''.join(parts).strip()
    return ''


def read_responses_text(data: Dict[str, Any]) -> str:
    if data.get('status') not in (None, 'completed'):
        return ''
    output = data.get('output')
    if not isinstance(output, list):
        return ''
    parts = []
    for item in output:
        if not isinstance(item, dict) or item.get('type') != 'message':
            continue
        content = item.get('content')
        if not isinstance(content, list):
            continue
        parts.extend(
            part['text'] for part in content
            if isinstance(part, dict) and part.get('type') == 'output_text'
            and isinstance(part.get('text'), str)
        )
    return '\n'.join(parts).strip()


def _read_usage(data: Dict[str, Any], responses: bool) -> Dict[str, int]:
    usage = data.get('usage') or {}
    if not isinstance(usage, dict):
        usage = {}
    input_key = 'input_tokens' if responses else 'prompt_tokens'
    output_key = 'output_tokens' if responses else 'completion_tokens'
    prompt_details = usage.get(f'{input_key}_details') or {}
    if not isinstance(prompt_details, dict):
        prompt_details = {}

    def as_nonnegative_int(value: Any) -> int:
        try:
            number = int(value or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        return max(0, number)

    return {
        'input_tokens': as_nonnegative_int(usage.get(input_key)),
        'output_tokens': as_nonnegative_int(usage.get(output_key)),
        'cached_input_tokens': as_nonnegative_int(prompt_details.get('cached_tokens')),
    }


def retry_delay(response: requests.Response, default: int) -> float:
    try:
        return max(1, min(float(response.headers.get('Retry-After')), 30))
    except (TypeError, ValueError):
        return default


def _use_legacy_token_field(response: requests.Response, payload: Dict[str, Any]) -> bool:
    if response.status_code != 400 or 'max_completion_tokens' not in payload:
        return False
    try:
        data = response.json()
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    error = data.get('error')
    message = str(error.get('message') if isinstance(error, dict) else error or data.get('message')).lower()
    if 'max_completion_tokens' not in message or not any(
        word in message for word in ('unsupported', 'unknown', 'unrecognized', 'not allowed')
    ):
        return False
    payload['max_tokens'] = payload.pop('max_completion_tokens')
    return True


def call_model_api(
    config: Dict[str, str],
    prompt: str,
    *,
    temperature: float = 0.6,
    client: Any = requests,
) -> Tuple[str, Dict[str, int]]:
    """Call the configured generation endpoint with bounded retries."""
    responses = config['protocol'] == 'responses'
    payload: Dict[str, Any] = {'model': config['model']}
    effort = config.get('reasoning_effort', 'none')
    if responses:
        payload = {'model': config['model'], 'input': prompt,
                   'max_output_tokens': MAX_COMPLETION_TOKENS}
        if effort not in {'auto', 'none'}:
            payload['reasoning'] = {'effort': effort}
    else:
        payload.update(
            messages=[{'role': 'user', 'content': prompt}],
            max_completion_tokens=MAX_COMPLETION_TOKENS,
        )

    headers = {
        'Authorization': f"Bearer {config['api_key']}",
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }

    remaining_delays = iter(RETRY_DELAYS)
    while True:
        try:
            response = client.post(
                config['endpoint'],
                headers=headers,
                json=payload.copy(),
                timeout=(15, READ_TIMEOUT_SECONDS),
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            delay = next(remaining_delays, None)
            if delay is not None:
                time.sleep(delay)
                continue
            if isinstance(exc, requests.Timeout):
                raise TranslationAPIError('The API timed out after repeated attempts.') from None
            raise TranslationAPIError(
                'Could not connect to the API. Check the Base URL and connection.'
            ) from None

        if _use_legacy_token_field(response, payload):
            response.close()
            continue
        if response.status_code in RETRYABLE_STATUSES:
            delay = next(remaining_delays, None)
            if delay is not None:
                delay = retry_delay(response, delay)
                response.close()
                time.sleep(delay)
                continue

        if not 200 <= response.status_code < 300:
            message = _response_error_message(response)
            response.close()
            raise TranslationAPIError(message)

        try:
            data = response.json()
        except ValueError:
            raise TranslationAPIError('The API provider returned invalid JSON.') from None
        finally:
            response.close()

        if not isinstance(data, dict):
            raise TranslationAPIError('The API provider returned an unreadable response.')

        choices = data.get('choices') or []
        finish_reason = (
            choices[0].get('finish_reason')
            if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        )
        if data.get('status') == 'incomplete' or finish_reason in ('length', 'max_tokens'):
            raise TranslationAPIError(
                'The API response reached its output-token limit and may be incomplete. '
                'Increase the provider output limit or reduce the source chunk size.'
            )

        text = read_responses_text(data) if responses else _read_message_content(data)
        if not text:
            raise TranslationAPIError('The API provider returned no usable text.')
        return text, _read_usage(data, responses)
