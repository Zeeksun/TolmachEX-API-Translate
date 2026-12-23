"""Validation and credential identities shared by Settings and API requests."""

import re

from frontier_glossary import MODEL_ID, PROVIDERS
from translation_api import MODEL_ID_RE, REASONING_EFFORTS, TranslationAPIError, build_translation_api_config


API_FORMATS = {'chat_completions', 'responses'}
INTERFACE_LANGUAGES = {'en', 'ru', 'es', 'fr', 'zh-CN', 'ar'}
DEFAULT_BASE = 'https://api.openai.com/v1'
FRONTIER_BASE = 'https://gapi.basisweb.ru/v1'
LOCAL_MODELS = {'generalInstructModel', 'translationModel', 'refinementModel', 'verifierModel', 'judgeModel'}
CHOICES = {
    'characterTimeout': {'auto','300','600','900'},
    'translationBackend': {'ollama', 'openai_compatible'},
    'glossaryBackend': {'ollama', 'custom_api'},
    'refinementMode': {'auto', 'manual', 'skip'},
    'frontierProvider': PROVIDERS.keys(),
    'frontierApiFormat': API_FORMATS,
    'frontierApiReasoningEffort': REASONING_EFFORTS,
    'theme': {'light', 'dark'},
    'interfaceLanguage': INTERFACE_LANGUAGES,
}
for _role in ('translation', 'glossary'):
    CHOICES[_role + 'ApiFormat'] = API_FORMATS
    CHOICES[_role + 'ApiReasoningEffort'] = REASONING_EFFORTS
URL_FIELDS = {
    'translationApiBaseUrl': 'translationApiFormat',
    'glossaryApiBaseUrl': 'glossaryApiFormat',
    'frontierBaseUrl': 'frontierApiFormat',
}
API_MODELS = {'translationApiModel', 'glossaryApiModel'}
KEY_ROLES = {'translation', 'glossary'} | {
    f'{role}:{provider}' for role in ('frontier', 'review') for provider in PROVIDERS
}


def normalized_workflow(preferences):
    normalized = preferences.copy()
    if normalized.get('glossaryBackend') in ('translation', 'openai_compatible'):
        normalized['glossaryBackend'] = 'custom_api'
        for suffix, default in (('BaseUrl', DEFAULT_BASE), ('Format', 'chat_completions'),
                                ('Model', 'gpt-6-luna'), ('ReasoningEffort', 'none')):
            normalized.setdefault('glossaryApi' + suffix, normalized.get('translationApi' + suffix) or default)
    if normalized.get('frontierProvider') == 'basisweb':
        normalized['frontierProvider'] = 'custom'
        normalized['frontierBaseUrl'] = FRONTIER_BASE
        normalized['frontierApiFormat'] = 'responses'
        if normalized.get('frontierModel:basisweb'):
            normalized.setdefault('frontierModel:custom', normalized['frontierModel:basisweb'])
    for role in ('translation', 'glossary'):
        base = normalized.get(role + 'ApiBaseUrl') or ''
        if not isinstance(base, str):
            continue
        if base.rstrip('/').endswith('/responses'):
            normalized[role + 'ApiBaseUrl'] = base.rstrip('/')[:-len('/responses')]
            normalized[role + 'ApiFormat'] = 'responses'
    return normalized


def credential_binding(role, base_url, api_format):
    if ':' in role and not role.endswith(':custom'):
        return role.split(':', 1)[1]
    if (not isinstance(base_url, str) or not isinstance(api_format, str)
            or any(char in base_url for char in '\\?#')):
        raise TranslationAPIError('The API Base URL is not valid.')
    config = build_translation_api_config(
        base_url=base_url, api_format=api_format, model='validation', api_key='validation',
    )
    return config['base_url']


def configured_binding(role, preferences):
    if role in {'translation', 'glossary'}:
        base = preferences.get(role + 'ApiBaseUrl') or DEFAULT_BASE
        fmt = preferences.get(role + 'ApiFormat') or 'chat_completions'
    else:
        base = preferences.get('frontierBaseUrl') or FRONTIER_BASE
        fmt = preferences.get('frontierApiFormat') or 'responses'
    return credential_binding(role, base, fmt)


def valid_key(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[!-~]{1,4096}', value))


def validate_changes(changes, preferences):
    """Return the first invalid field, without echoing any submitted value."""
    effective = preferences | changes
    for field, value in changes.items():
        if not isinstance(value, str):
            return field
        if field in CHOICES:
            valid = value in CHOICES[field]
        elif field=='translationContextWindow':
            valid = value=='' or bool(re.fullmatch('[0-9]{4,7}',value) and 1024<=int(value)<=2000000)
        elif field in LOCAL_MODELS:
            valid = bool(re.fullmatch(r'[^\s\x00-\x1f\x7f]{1,512}', value))
        elif field in API_MODELS:
            valid = bool(MODEL_ID_RE.fullmatch(value))
        elif field.startswith('frontierModel:'):
            provider = field.split(':', 1)[1]
            valid = (provider in PROVIDERS or provider == 'basisweb') and bool(MODEL_ID.fullmatch(value))
        elif field in URL_FIELDS:
            # Use the same HTTPS/loopback and path rules as the actual requests.
            try:
                credential_binding('translation', value, effective.get(URL_FIELDS[field]) or 'chat_completions')
            except TranslationAPIError:
                return field
            valid = True
        elif field in {'workspaceSourceLanguage', 'workspaceTargetLanguage', 'workspaceGenre',
                       'entityModel', 'glossaryModel', 'glossaryApiIndependentMigrationV1'} or re.fullmatch(
                          r'(?:sharedGlossary|sharedGlossaryMarks):[A-Za-z0-9:_-]{1,160}', field):
            valid = len(value) <= 400_000
        else:
            valid = False
        if not valid:
            return field
    return None
