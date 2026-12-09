import json
import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'src' / 'static'
LANGUAGES = {
    'en': {'one', 'other'},
    'ru': {'one', 'few', 'many', 'other'},
    'es': {'one', 'many', 'other'},
    'fr': {'one', 'many', 'other'},
    'zh-CN': {'other'},
    'ar': {'zero', 'one', 'two', 'few', 'many', 'other'},
}
TOKEN = re.compile(r'\{(/?\d+|[A-Za-z_]\w*)\}')
RUNTIME_UI_ARGS = {
    'home.upload_the_source_text_with_1': {'upload', 'prepare'},
    'home.review_the_list_before_you_start': {'start'},
}
PROTECTED = re.compile(
    r'\b(?:TolmachEX(?:\.exe)?|KazKozDev|Zeeksun|Artem Kazakov Kozlov|WebView2|AGPL-3\.0-only|'
    r'OpenAI|Ollama|TranslateGemma|LaBSE|COMET-Kiwi|BGE-M3|GLiNER|Hugging Face|GPT-6 Luna|LOG_LEVEL=DEBUG|'
    r'HF_TOKEN|SOURCE\.zip|DISCLAIMER\.md|PORTABLE\.md|translations\.db|logs[\\/](?:desktop|translations|app|api)\.log)\b'
)


def unique_keys(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), 'Duplicate key in localization catalog'
    return result


def catalog(code):
    return json.loads((STATIC / 'locales' / f'{code}.json').read_text(encoding='utf-8'),
                      object_pairs_hook=unique_keys)


def render(code, key, args=None):
    message = catalog(code)[key]
    args = args or {}

    def replace(match):
        value = args[match.group(1)]
        if isinstance(value, dict):
            return render(code, value['key'], value.get('args'))
        return str(value)

    return re.sub(r'\{([A-Za-z_]\w*)\}', replace, message)


def slots_and_variables(text):
    tokens = TOKEN.findall(text)
    slots = set(tokens) & {str(i) for i in range(1, 100)}
    enclosing = {slot for slot in slots if '/' + slot in tokens}
    stack = []
    for token in tokens:
        if token in enclosing:
            stack.append(token)
        elif token.startswith('/'):
            assert stack and stack.pop() == token[1:], text
    assert not stack, text
    return sorted(tokens)


def test_current_job_instructions_reuse_localized_button_labels():
    page = (STATIC / 'index.html').read_text(encoding='utf-8')

    def args_for(key):
        tag = re.search(r'<p\b[^>]*data-i18n="' + re.escape(key) + r'"[^>]*>', page).group()
        encoded = re.search(r"data-i18n-args='([^']+)'", tag).group(1)
        return json.loads(encoded)

    upload_args = args_for('home.upload_the_source_text_with_1')
    start_args = args_for('home.review_the_list_before_you_start')
    assert upload_args == {
        'upload': {'key': 'home.1_upload', 'args': {}},
        'prepare': {'key': 'home.prepare', 'args': {}},
    }
    assert start_args == {'start': {'key': 'home.2_start', 'args': {}}}
    assert "JSON.parse(prepareStatus.dataset.i18nArgs || '{}')" in page

    for code in LANGUAGES:
        upload = render(code, 'home.upload_the_source_text_with_1', upload_args)
        review = render(code, 'home.review_the_list_before_you_start', start_args)
        labels = catalog(code)
        assert labels['home.1_upload'] in upload
        assert labels['home.prepare'] in upload
        assert labels['home.2_start'] in review
        if code != 'en':
            assert 'UPLOAD' not in upload and 'PREPARE' not in upload
            assert 'START' not in review


@pytest.mark.parametrize('code', LANGUAGES)
def test_catalog_keys_and_parameters(code):
    english, translated = catalog('en'), catalog(code)
    assert translated.keys() == english.keys(), (
        sorted(english.keys() - translated.keys()), sorted(translated.keys() - english.keys()),
    )
    for key, source in english.items():
        target = translated[key]
        if isinstance(source, dict):
            assert isinstance(target, dict) and 'other' in target and target.keys() <= LANGUAGES[code], key
            variants = target.values()
            source = source['other']
        else:
            variants = [target]
        for text in variants:
            assert isinstance(text, str) and text.strip() and '\ufffd' not in text, key
            assert not re.search(r'\?{2,}|(?<=\w)\?(?=\w)', text), key
            source_tokens = set(slots_and_variables(source))
            translated_tokens = set(slots_and_variables(text))
            assert source_tokens <= translated_tokens, key
            runtime_args = RUNTIME_UI_ARGS.get(key, set()) if code != 'en' else set()
            assert translated_tokens - source_tokens == runtime_args, key
            assert all(name in text for name in PROTECTED.findall(source)), key


def test_all_pages_and_native_launchers_use_bundled_catalogs():
    english = catalog('en')
    expected_pages = {'index', 'guide', 'settings', 'glossary-manager', 'logs'}
    for page in expected_pages:
        contents = (STATIC / f'{page}.html').read_text(encoding='utf-8')
        assert '<script src="/i18n.js"></script>' in contents
        assert 'class="brand"' in contents
    native_files = [ROOT / 'portable' / name for name in ('desktop.py', 'paths.py', 'Launcher.cs')]
    files = [*STATIC.glob('*.html'), *STATIC.glob('*.js'), *native_files]
    markers = r'data-i18n(?:-[a-z-]+)?="([a-z][a-z0-9_]+\.[a-z0-9_]+)"'
    message_calls = r'''i18n\.(?:message|t|html|markup)\(\s*['"]([a-z_]+\.[a-z0-9_]+)['"](?!\s*\+)'''
    binding_calls = r'''i18n\.bind\([^\n]*?,\s*['"]([a-z_]+\.[a-z0-9_]+)['"]'''
    native_refs = r'''['"](desktop\.[a-z_]+)['"]'''
    for file in files:
        contents = file.read_text(encoding='utf-8')
        refs = set()
        for expression in (markers, message_calls, binding_calls, native_refs):
            refs.update(re.findall(expression, contents))
        refs.discard('desktop.log')
        assert refs <= english.keys(), (file.name, sorted(refs - english.keys()))


def test_portable_source_staging_includes_localization(tmp_path):
    from portable.build import copy_sources

    copy_sources(tmp_path)
    staged = tmp_path / 'src' / 'static'
    for name in ['i18n.js', 'i18n.css', *(f'locales/{code}.json' for code in LANGUAGES)]:
        assert (staged / name).read_bytes() == (STATIC / name).read_bytes()
    assert (tmp_path / 'localization.py').is_file()
