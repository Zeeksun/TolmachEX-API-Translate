"""Chat Completions and Responses API calls for translation and glossary preparation.

API credentials are supplied for the active browser session and are never
written to the translation database or application logs. Only non-secret
provider settings and aggregate token usage are persisted with a translation.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Dict, Tuple
from urllib.parse import urlsplit, urlunsplit

import requests
from glossary_api import GlossaryAPIParseError


MODEL_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$')
REASONING_EFFORTS = {'auto', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (2, 5, 10)
READ_TIMEOUT_SECONDS = 300
MAX_COMPLETION_TOKENS = 8192
OPENAI_RESPONSES_URL = 'https://api.openai.com/v1/responses'
STRUCTURED_MODES = ('json_schema', 'json_object', 'text')
_MODE_CACHE = {}
_MODE_CACHE_LOCK = threading.Lock()


class TranslationAPIError(RuntimeError):
    """Safe API error text that can be shown in Tolmach's interface."""

    def __init__(self, message, code='api_error'):
        super().__init__(message)
        self.code = code


def build_translation_api_config(
    *,
    base_url: str,
    model: str,
    api_key: str,
    reasoning_effort: str = 'auto',
    api_format: str = 'chat_completions',
) -> Dict[str, str]:
    """Validate settings and return a request-ready config without logging it."""
    base_url = (base_url or '').strip().rstrip('/')
    model = (model or '').strip()
    api_key = (api_key or '').strip()
    reasoning_effort = (reasoning_effort or 'auto').strip().lower()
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
            if isinstance(part, dict) and part.get('type') in (None, 'text', 'output_text'):
                value = part.get('text')
                if isinstance(value, str) and value:
                    parts.append(value)
        return ''.join(parts).strip()
    return ''


def read_responses_text(data: Dict[str, Any], *, include_incomplete: bool = False) -> str:
    if not include_incomplete and data.get('status') not in (None, 'completed'):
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


def _error_details(response):
    try:
        body = response.json()
    except ValueError:
        return '', '', ''
    if not isinstance(body, dict):
        return '', '', ''
    error = body.get('error', body)
    if not isinstance(error, dict):
        return '', '', str(error).lower()
    return tuple(str(error.get(key) or '').lower() for key in ('code', 'param', 'message'))


def _unsupported(details, fields):
    code, param, message = details
    explicit = code in {'unsupported_parameter', 'unsupported_value', 'unknown_parameter',
                        'unrecognized_parameter', 'unknown_field'} or any(
        word in message for word in ('unsupported', 'not supported', 'unknown parameter',
                                     'unrecognized', 'not allowed', 'unexpected field',
                                     'extra inputs are not permitted', 'not a supported value')
    )
    if param in fields and any(word in message for word in ('supported values', 'must be one of')):
        explicit = True
    return explicit and any(field in param or field in message for field in fields)


def _fallback_mode(mode, details):
    code, param, message = details
    if code in {'invalid_json_schema', 'invalid_schema'}:
        return None
    fields = ('response_format', 'text.format', 'structured output', mode)
    if param == 'text':
        fields += ('text',)
    if not _unsupported(details, fields):
        return None
    # A rejected schema mode can fall back to JSON Mode. An unknown format
    # parameter rules out both structured modes.
    if mode == 'json_schema' and (
        mode in message or mode in param or 'structured output' in message
    ):
        return 'json_object'
    return 'text'


def _remember_mode(key, mode):
    with _MODE_CACHE_LOCK:
        previous = _MODE_CACHE.get(key, STRUCTURED_MODES[0])
        if STRUCTURED_MODES.index(mode) < STRUCTURED_MODES.index(previous):
            return
        if len(_MODE_CACHE) >= 128 and key not in _MODE_CACHE:
            _MODE_CACHE.pop(next(iter(_MODE_CACHE)))
        _MODE_CACHE[key] = mode


def _request_payload(config, prompt, token_field, budget, mode, schema, correction, schema_name="glossary_entries"):
    effort = config.get('reasoning_effort', 'auto')
    responses = config['protocol'] == 'responses'
    payload = {'model': config['model'], token_field: budget}
    if schema is not None and schema_name == 'glossary_entries':
        shape = '{"entries":[...]}' if mode != 'text' else 'a JSON array'
        if mode != 'text':
            prompt = prompt.replace('ONLY a JSON array', 'ONLY a JSON object with an entries array')
            prompt = prompt.replace('respond with [].', 'respond with {"entries":[]}.')
            prompt = prompt.replace('return [].', 'return {"entries":[]}.')
        prompt += f'\n\nReturn {shape}. Use the requested fields and types in each entry.'
        if correction:
            prompt += (' Return one complete JSON document with no Markdown or commentary.'
                       ' Double-quote strings and keys, escape quotes inside strings, and close every bracket.'
                       ' Use an empty entries array only when there are no qualifying entries.')
    if schema is not None and mode != 'text':
        format_body = {'type': mode}
        if mode == 'json_schema':
            specification = {'name': schema_name, 'schema': schema, 'strict': True}
            if responses:
                format_body.update(specification)
            else:
                format_body['json_schema'] = specification
        if responses:
            payload['text'] = {'format': format_body}
        else:
            payload['response_format'] = format_body
    if responses:
        payload['input'] = prompt
        if effort != 'auto':
            payload['reasoning'] = {'effort': effort}
    else:
        payload['messages'] = [{'role': 'user', 'content': prompt}]
        if effort != 'auto':
            payload['reasoning_effort'] = effort
    return payload


def _response_text(data, responses, finish_reason):
    if responses:
        output = data.get('output') or []
        refused = isinstance(output, list) and any(
            isinstance(item, dict) and item.get('type') == 'message'
            and isinstance(item.get('content'), list)
            and any(isinstance(part, dict) and part.get('type') == 'refusal'
                    for part in item['content'])
            for item in output
        )
    else:
        choices = data.get('choices')
        message = choices[0].get('message') if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        refused = isinstance(message, dict) and bool(message.get('refusal'))
    details = data.get('incomplete_details')
    incomplete_reason = details.get('reason') if isinstance(details, dict) else None
    if finish_reason == 'content_filter' or incomplete_reason == 'content_filter':
        raise TranslationAPIError('The provider filtered the model response.', 'filtered')
    if refused:
        raise TranslationAPIError('The model refused to complete the request.', 'refusal')
    if finish_reason in ('length', 'max_tokens') or (
        data.get('status') == 'incomplete' and incomplete_reason in (None, 'max_output_tokens')
    ):
        raise TranslationAPIError(
            'The API response reached its output-token limit and may be incomplete. '
            'Increase the provider output limit or reduce the source chunk size.', 'truncated',
        )
    if data.get('status') not in (None, 'completed') or finish_reason not in (None, 'stop'):
        raise TranslationAPIError('The provider ended the response unexpectedly.', 'incomplete')
    text = read_responses_text(data) if responses else _read_message_content(data)
    if not text:
        raise TranslationAPIError('The API provider returned no usable text.', 'empty')
    return text


def call_model_api(
    config: Dict[str, str],
    prompt: str,
    *,
    temperature: float = 0.6,
    client: Any = requests,
    schema=None,
    validate=None,
    diagnostic=None,
    before_send=None,
    check_active=None,
    preparation_retry_wait=None,
    single_attempt=False,
    reported_usage_only=False,
    schema_name="glossary_entries",
    capture_incomplete=False,
    read_timeout=None,
) -> Tuple[Any, Dict[str, int]]:
    """Use one attempt budget for transport, compatibility and output recovery."""
    responses = config['protocol'] == 'responses'
    key = (config['endpoint'], config['protocol'], config['model'], schema_name)
    mode = _MODE_CACHE.get(key, STRUCTURED_MODES[0]) if schema is not None else 'text'
    token_field = 'max_output_tokens' if responses else 'max_completion_tokens'
    budget = min(MAX_COMPLETION_TOKENS,config.get('completion_limit',MAX_COMPLETION_TOKENS))
    correction = False
    headers = {
        'Authorization': f"Bearer {config['api_key']}",
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    remaining_delays = iter(RETRY_DELAYS)
    # Only paid terminology preparation opts into conservative transport
    # retries. Character jobs and translation keep their existing budgets.
    preparing = preparation_retry_wait is not None
    wait_retry = preparation_retry_wait if preparing else time.sleep
    totals = {'input_tokens': 0, 'output_tokens': 0, 'cached_input_tokens': 0}

    def report(event, **details):
        if diagnostic is not None:
            if preparing and event != 'dispatch':
                details['elapsed_ms'] = round((time.monotonic() - started) * 1000)
            diagnostic(event, attempt=attempt, model=config['model'],
                       api_format=config['api_format'], mode=mode,
                       selected_reasoning=config.get('reasoning_effort', 'auto'),
                       sent_reasoning=payload.get('reasoning_effort')
                       or payload.get('reasoning', {}).get('effort'), **details)

    # One initial request, three transport retries, one token-field fallback,
    # two format fallbacks and one corrective retry for structured jobs.
    max_attempts = 1 if single_attempt else (8 if schema is not None else 5)
    for attempt in range(1, max_attempts + 1):
        if check_active is not None:
            check_active()
        payload = _request_payload(config, prompt, token_field, budget, mode, schema, correction, schema_name)
        can_retry = attempt < max_attempts
        if preparing:
            started = time.monotonic()
        if diagnostic is not None and (single_attempt or preparing):
            report('dispatch')
        if before_send is not None:
            before_send(payload['input'] if responses else payload['messages'][0]['content'])
        try:
            response = client.post(
                config['endpoint'], headers=headers, json=payload,
                timeout=(15, read_timeout or READ_TIMEOUT_SECONDS), allow_redirects=False,
            )
        except requests.RequestException as exc:
            if (preparing or config.get('protect_dispatch')) and not isinstance(exc, requests.ConnectTimeout):
                # A dropped response doesn't establish that the POST failed.
                report('network_timeout' if isinstance(exc, requests.Timeout) else 'network_error',
                       category=type(exc).__name__, retry=False, uncertain=True)
                raise TranslationAPIError(
                    'The provider may have processed this request. Resuming may incur another charge.',
                    'uncertain',
                ) from None
            delay = next(remaining_delays, None) if can_retry else None
            report('network_timeout' if isinstance(exc, requests.Timeout) else 'network_error',
                   retry=delay is not None, **({'category': 'ConnectTimeout'} if preparing else {}))
            if delay is not None:
                wait_retry(delay)
                continue
            if isinstance(exc, requests.Timeout):
                raise TranslationAPIError('The API timed out after repeated attempts.', 'timeout') from None
            raise TranslationAPIError('Could not connect to the API. Check the Base URL and connection.',
                                      'network') from None

        status = response.status_code
        request_id = response.headers.get('x-request-id') or response.headers.get('request-id')
        if not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', request_id or '') or config['api_key'] in request_id:
            request_id = None
        try:
            if not 200 <= status < 300:
                details = _error_details(response)
                if config.get('protect_dispatch') and status in (400,413,422) and any(
                        k in ' '.join(details) for k in ('context_length_exceeded','context window',
                            'maximum context length','too many input tokens')):
                    report('context_limit',http=status,request_id=request_id)
                    raise TranslationAPIError('The API rejected the context length. Set the actual, smaller server window in Settings and resume to repartition the draft.','context_limit')
                if status == 402 or any(
                    term in details[0] or term in details[2] for term in
                    ('insufficient_quota', 'insufficient_balance', 'insufficient balance',
                     'insufficient credits', 'billing_hard_limit', 'billing_error', 'payment_required',
                     'quota exceeded', 'credit balance')
                ):
                    report('billing', http=status, request_id=request_id)
                    raise TranslationAPIError('The provider reports exhausted funds or quota.', 'billing')
                if status in {400, 422} and _unsupported(details, ('reasoning_effort', 'reasoning.effort', 'reasoning')):
                    report('reasoning_unsupported', http=status, request_id=request_id)
                    raise TranslationAPIError(
                        'The provider rejected the selected reasoning effort. Choose a supported value or Provider default.',
                        'reasoning_unsupported',
                    )
                fallback = (_fallback_mode(mode, details)
                            if status in {400, 422} and schema is not None and mode != 'text' else None)
                if fallback and not can_retry and single_attempt:
                    _remember_mode(key, fallback)
                    report('format_unsupported', http=status, request_id=request_id, next_mode=fallback)
                    raise TranslationAPIError('The provider rejected the structured response format.', 'format_unsupported')
                if fallback and can_retry:
                    report('format_fallback', http=status, request_id=request_id, next_mode=fallback)
                    mode = fallback
                    _remember_mode(key, mode)
                    continue
                if can_retry and _use_legacy_token_field(response, payload):
                    report('token_field_fallback', http=status, request_id=request_id)
                    token_field = 'max_tokens'
                    continue
                # Keep the established backoff for explicit unavailability (503)
                # and rate limiting. A gateway timeout cannot establish rejection.
                if config.get('protect_dispatch') and (status in (408,500,502,504) or status>=520):
                    raise TranslationAPIError(f'HTTP {status}. The provider may have processed this request.', 'uncertain')
                delay = next(remaining_delays, None) if can_retry and status in RETRYABLE_STATUSES else None
                report('http_error', http=status, request_id=request_id, retry=delay is not None)
                if delay is not None:
                    delay = retry_delay(response, delay)
                    response.close()
                    wait_retry(delay)
                    continue
                if preparing and status == 409:
                    raise TranslationAPIError('The provider reported an HTTP 409 conflict.', 'provider_conflict')
                transient=status in RETRYABLE_STATUSES or (single_attempt and (status==408 or status>=500))
                code = 'auth' if status in {401, 403} else 'temporary' if transient else 'api_error'
                raise TranslationAPIError(_response_error_message(response), code)
            malformed_envelope = False
            try:
                data = response.json()
            except ValueError:
                data = None
                malformed_envelope = True
        finally:
            response.close()

        if not isinstance(data, dict):
            retry = schema is not None and can_retry and not correction
            report('http_json_syntax' if malformed_envelope else 'http_json_structure',
                   http=status, request_id=request_id, retry=retry)
            if retry:
                correction = True
                continue
            message = ('The API provider returned invalid JSON.' if malformed_envelope
                       else 'The API provider returned an unreadable response.')
            raise TranslationAPIError(message, 'http_json')
        if data.get('error'):
            report('api_error', http=status, request_id=request_id)
            raise TranslationAPIError('The provider rejected the request. Check the provider settings.')

        choices = data.get('choices')
        finish_reason = (
            choices[0].get('finish_reason')
            if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        )
        finish_label = finish_reason if isinstance(finish_reason, str) and finish_reason in (
            'stop', 'length', 'max_tokens', 'content_filter', 'tool_calls', 'function_call',
        ) else 'unknown' if finish_reason is not None else None
        usage = _read_usage(data, responses)
        for name, count in usage.items():
            totals[name] += count
        raw_usage = data.get('usage')
        token_details = (raw_usage.get('output_tokens_details' if responses else 'completion_tokens_details')
                         if isinstance(raw_usage, dict) else None)
        reasoning_tokens = token_details.get('reasoning_tokens') if isinstance(token_details, dict) else None
        metadata = dict(http=status, finish_reason=finish_label, request_id=request_id, **usage,
                        reasoning_tokens=reasoning_tokens if type(reasoning_tokens) is int else None)
        if reported_usage_only:
            supplied = raw_usage if isinstance(raw_usage, dict) else {}
            for name, field in [('input_tokens', 'input_tokens' if responses else 'prompt_tokens'),
                                ('output_tokens', 'output_tokens' if responses else 'completion_tokens')]:
                if type(supplied.get(field)) is not int or supplied[field] < 0:
                    metadata.pop(name, None)
        try:
            result = _response_text(data, responses, finish_reason)
            if validate is not None:
                result = validate(result, wrapped=mode != 'text')
        except (TranslationAPIError, GlossaryAPIParseError) as exc:
            code = exc.code
            retry = (schema is not None and can_retry and not correction
                     and code in {'json_syntax', 'json_structure', 'empty', 'truncated'})
            report(code, **metadata, retry=retry, position=getattr(exc, 'position', None))
            if retry:
                correction = True
                if code == 'truncated':
                    budget = MAX_COMPLETION_TOKENS * 2
                continue
            if isinstance(exc, TranslationAPIError):
                if capture_incomplete and code in ('truncated','incomplete'):
                    exc.partial_text = read_responses_text(data, include_incomplete=True) if responses else _read_message_content(data)
                exc.usage = {k: metadata[k] for k in ('input_tokens', 'output_tokens') if k in metadata}
                raise
            message = ('The glossary API returned invalid JSON.' if code == 'json_syntax'
                       else 'The glossary API returned JSON that does not match the required glossary structure.')
            raise TranslationAPIError(message, code) from None

        if schema is not None:
            _remember_mode(key, mode)
        report('accepted', **metadata)
        if reported_usage_only and single_attempt:
            supplied=data.get('usage')
            supplied=supplied if isinstance(supplied,dict) else {}
            fields={'input_tokens':'input_tokens' if responses else 'prompt_tokens',
                    'output_tokens':'output_tokens' if responses else 'completion_tokens'}
            return result,{k:supplied[v] for k,v in fields.items() if type(supplied.get(v))==int and supplied[v]>=0}
        return result, totals
    raise TranslationAPIError('The API request exhausted its attempt limit.', 'temporary')
