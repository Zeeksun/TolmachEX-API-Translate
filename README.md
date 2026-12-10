<h1 align="center">TolmachEX · Book Translator · V1.2.0</h1>

<p align="center">
  <img src="src/static/assets/tolmachex-icon.png" alt="TolmachEX emblem" width="96">
</p>

<p align="center">
  <b>Translate a whole novel on your own computer.</b><br>
  An independently maintained Windows desktop fork of Tolmach Book Translator.<br>
  Consistent names. Verified edits. Your text stays under your control.
</p>

<p align="center">
  EPUB · PDF · DOCX · TXT &nbsp;→&nbsp; a finished book in your language, ready to read.
</p>

<p align="center">
  <video src="https://github.com/user-attachments/assets/eae8eae5-6ca9-4b2c-8f67-cf7a39848794" controls muted playsinline width="820">
    Your browser does not support inline video.
    <a href="https://www.youtube.com/watch?v=-lMNAKOp1Kc" target="_blank" rel="noopener noreferrer">Watch on YouTube</a>
  </video>
</p>

## Windows 11 Portable

[Download the latest stable Windows x64 Portable release](https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest). The release page also provides the SHA-256 checksum for the ZIP.

TolmachEX opens in its own desktop window and stores its database, settings, logs, components, and models inside its application folder. It does not open an external browser. Extract the Portable ZIP to a writable folder and run `TolmachEX.exe`. See [Portable setup, migration and updates](portable/PORTABLE.md).

Portable checks the official GitHub Releases once at launch. When a compatible stable release is available, a button beside the language selector opens the release notes and asks you to confirm the download. TolmachEX verifies the full archive, keeps your data, and restarts. If the updated app fails to start, it restores the previous version.

WebView2 Runtime is required. If it is missing, Windows will show a message with the Microsoft download page. Ollama is optional: install and run it separately for local model roles. Custom API providers can be configured from **Settings**.

On Windows x64, double-click [Build-portable.bat](Build-portable.bat) to build the current source with Python 3.12+. Each build gets a new folder under `dist`. Run `Build-portable.bat --zip` to create the distribution ZIP and its SHA-256 checksum. See the [release checklist](portable/PORTABLE.md#publish-a-stable-github-release).

## Run from source

The source interface is available for development. From this checkout, run it locally in a browser with Python 3.10+:

```bash
python launch.py
```

The launcher creates its virtual environment, starts the local server, and opens the interface in a browser. On Windows, use `py -3 launch.py`. To configure only external APIs without the Ollama setup check, run `python launch.py --external-api` (`py -3 launch.py --external-api` on Windows). In **Settings**, choose Custom API independently for **Translation**, **Glossary Preparation**, or both. Enter the API Base URL, model ID, API key, and API format. TolmachEX appends `/responses` or `/chat/completions` based on that format. Remote providers receive the configured source text. Choose **Skip refinement** to keep the draft as final without calling an Ollama refinement model.

For automatic glossary verification and Review Desk, select **Custom** in the frontier provider settings and enter its Base URL, format, and model. Enter a key in each field for the features you use, then select **Save settings** to apply your changes across Settings. Glossary verification requires a Responses API endpoint with web search. Review all sends up to five chunks at a time. Overlapping fixes are left for manual review while compatible fixes are saved.

## Chat translators break books

Paste a chapter into a chatbot and you get a decent page. Do it for 400 pages and the problems show up:

| Without TolmachEX | With TolmachEX |
|---|---|
| The hero's name changes between chapters | A glossary built from the whole book locks every name, place, and term |
| "Improve this" passes rewrite good wording | Only small, located edits — each checked against the source |
| Untranslated passages slip through | Source-language leftovers are detected and patched |
| You paste chunks, then reassemble by hand | Upload the book, download the book |
| Your manuscript goes to someone else's server | Runs on your computer with local Ollama models; cloud models only if you choose them |

## Translation workflow

```text
Upload → Prepare → Sync glossary → Start → Continue (optional) → Review → Export
```

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>1. Prepare</h3>
      Scans the entire book and proposes a glossary of characters, places, organisations, and terms. You approve it before anything is translated.
    </td>
    <td width="33%" valign="top">
      <h3>2. Start</h3>
      Translates in chunks with genre, glossary rules, and the previous paragraph as context. Finished sections appear while the rest keeps running.
    </td>
    <td width="33%" valign="top">
      <h3>3. Continue (optional)</h3>
      A refinement model proposes small edits. A separate verifier checks each one against the source before it touches the text.
    </td>
  </tr>
</table>

Then open the **Review desk**: source, first draft, and editable final text side by side. Export to **TXT, PDF, or EPUB**.

### Shared glossary for a series

1. Select the Shared Glossary for the book and language pair.
2. Press **Prepare** to build the book glossary.
3. Press **Sync with Shared Glossary** to apply canonical terms to the book glossary.
4. Review the merged entries and edit new or conflicting terms.
5. Press **Update Shared Glossary** only when you want to approve book entries for the shared list. Canonical changes are shown for confirmation.
6. Press **Start** to translate. Start uses the current book glossary and never updates the Shared Glossary automatically.
7. Finalize canonical terminology deliberately through the shared glossary workflow.

**Continue** is optional. Choose *Skip refinement* in Settings to keep the draft as final text, or *Suggest only* to review proposed edits manually.

## Features

**Glossary that stays consistent**
- Built from the full book, with `exact`, `inflectable`, and `preferred` rules and `{notes}` the translator obeys
- **Shared glossary** carries approved entries across chapters of one novel
- **Copy frontier prompt** has an external model research the lore and write notes only where it is certain. Read them first: a wrong note is one the translator will obey

```text
Netherfield => Незерфилд | exact
Mr. Darcy   => мистер Дарси | inflectable
```

**Safe edits, full control**
- Only small, located edits, each verified against the source. Edits that leak source text or delete passages are rejected
- Review desk: source, draft, and editable final text side by side, with a *Needs review* filter and 2–3 alternatives on any passage
- Refinement mode: *auto-apply*, *suggest only*, or *skip*
- **Pause** at the next chunk boundary to free the GPU, **Resume** after a restart, reopen any job from the Archive
- Quality checks flag missing text, changed numbers, glossary violations, and repetition. They report, never rewrite

**Books in, books out**
- In: TXT, EPUB, PDF, DOCX. Out: TXT, PDF, EPUB
- PDF is read as text: running heads and page numbers removed, chapters from bookmarks or headings. Layout and images are not kept; scanned PDFs need OCR first
- DOCX keeps Heading 1 sections as chapters

**Private by design**
- The Portable app, glossary, and job data stay in its application folder and use SQLite
- **Local models** keep the book on your computer. **Ollama Cloud models** (the `-cloud` ones) send text to Ollama's servers, so use local models for sensitive manuscripts
- When you configure an external provider, the relevant source passages, glossary entries, translations, or context may be sent to that provider. Check the provider's privacy terms before use

## Translate EPUB and PDF books in 11 languages

Any of 11 languages as source or target: English, Russian, Spanish, French, German, Italian, Portuguese, Chinese, Japanese, Korean, and Turkish. Click a thumbnail for the full size.

<table>
  <tr>
    <td align="center"><a href="assets/locales/ru_RU.png"><img src="assets/locales/thumbs/ru_RU.png" alt="English to Russian" width="260"></a><br><code>ru_RU</code></td>
    <td align="center"><a href="assets/locales/es_ES.png"><img src="assets/locales/thumbs/es_ES.png" alt="English to Spanish" width="260"></a><br><code>es_ES</code></td>
    <td align="center"><a href="assets/locales/fr_FR.png"><img src="assets/locales/thumbs/fr_FR.png" alt="English to French" width="260"></a><br><code>fr_FR</code></td>
  </tr>
</table>

<details>
<summary>More screenshots</summary>

<table>
  <tr>
    <td align="center"><a href="assets/locales/de_DE.png"><img src="assets/locales/thumbs/de_DE.png" alt="English to German" width="260"></a><br><code>de_DE</code></td>
    <td align="center"><a href="assets/locales/it_IT.png"><img src="assets/locales/thumbs/it_IT.png" alt="English to Italian" width="260"></a><br><code>it_IT</code></td>
    <td align="center"><a href="assets/locales/pt_BR.png"><img src="assets/locales/thumbs/pt_BR.png" alt="English to Portuguese" width="260"></a><br><code>pt_BR</code></td>
  </tr>
  <tr>
    <td align="center"><a href="assets/locales/zh_CN.png"><img src="assets/locales/thumbs/zh_CN.png" alt="English to Chinese" width="260"></a><br><code>zh_CN</code></td>
    <td align="center"><a href="assets/locales/ja_JP.png"><img src="assets/locales/thumbs/ja_JP.png" alt="English to Japanese" width="260"></a><br><code>ja_JP</code></td>
    <td align="center"><a href="assets/locales/ko_KR.png"><img src="assets/locales/thumbs/ko_KR.png" alt="English to Korean" width="260"></a><br><code>ko_KR</code></td>
  </tr>
</table>

</details>

## What you need

- **Ollama** on the same computer, Python 3.10+ (installed via `uv` if missing), and enough memory and disk for your models
- **Minimum models:** `translategemma:12b` for translation plus `gemma4:31b` for the other roles
- **Example model stack** (cloud models): Glossary and Refinement `gemma4:31b-cloud`, Translation `translategemma:27b`, Verifier and Judge `mistral-large-4:cloud`

## Honest expectations

- A full book takes **10–15 hours** on local hardware. This is a pipeline, not a chat reply.
- Quality depends on your models; smaller ones run with lower quality.
- Models can still miss errors. Proofread before you publish.

## Settings overview

Settings groups the existing options by task:

- **Glossary Preparation** — Local Ollama or Custom API, with an independent model, endpoint, format, reasoning effort, and key.
- **Translation** — Local Ollama or Custom API, configured separately from Glossary Preparation.
- **Refinement & Verification** — refinement model, verifier model, and the optional refinement mode.
- **Quality Check** — judge model and diagnostics.
- **Glossary Verification & Review Desk** — provider for optional automatic glossary checks and review decisions.
- **Manage Components** — status and actions for optional local libraries and models.

API keys last for the current session by default. In TolmachEX Portable for Windows, choose **Remember API key** independently for each key, then select **Save settings**. Windows DPAPI encrypts keys for your Windows account and TolmachEX stores the encrypted records in its own `config` folder. Each key is tied to its feature, provider, and API Base URL. Clear the checkbox to keep a key only until the app closes, or use **Remove key** to remove it on save. External frontier providers can also use their existing environment keys. Settings exports, translation databases, and logs exclude API credentials. Import a settings file from the bottom of Settings, then select **Save settings** to apply it.

<details>
<summary><b>Under the hood</b></summary>

```text
Browser
   ↓
Flask UI + JSON API
   ↓
Prepare → Start → Continue → Review
   ↓         ↓         ↓
Glossary   Ollama   Verifier
   └───────── SQLite ─────────┘
                ↓
          TXT / PDF / EPUB
```

- **Prepare** — text harvesting and GLiNER collect candidates; BGE-M3 groups spelling variants; an instruct model proposes renderings.
- **Start** — chunks of about 1200 characters split at paragraph and sentence boundaries, streamed to SQLite and the browser.
- **Continue** — located edits, deterministic guards, verifier with position-bias retry.
- **Quality checks** — deterministic checks plus optional LLM judge, backtranslation chrF, LaBSE alignment, and COMET-Kiwi; wrong-language passages are flagged too.
- **Storage** — `translations.db` (jobs, chunks, glossary, review state), `cache.db` (chunk cache for resumes).

Key files: `launch.py`, `src/translator.py`, `src/terminology.py`, `src/quality_tests.py`, `src/epub_io.py`, `src/pdf_io.py`, `src/frontier_glossary.py`, `src/translation_cache.py`, `src/prompts/`, `tests/`.

</details>

<details>
<summary><b>Configuration</b></summary>

| Setting | Default | Meaning |
|---|---|---|
| App address | `http://localhost:5001` | Set `PORT` to change |
| Reachable from | This computer only | `HOST=0.0.0.0` opens it to your network (no login — trusted networks only) |
| Ollama address | `http://localhost:11434` | Local model server |
| Translation model | `translategemma:12b` preferred | Used by **START** |
| Glossary / Refinement | First suitable instruct model | Used by **PREPARE** / **CONTINUE** |
| Verifier | Different from Refinement | Checks proposed edits |
| Judge | Different from Translation | Optional diagnostics |
| Chunk size | `1200` characters | Paragraphs first, then sentences |
| Genre | Auto | Fiction, Technical, Academic, Business, Poetry |
| Glossary verification | Off | Set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `GEMINI_API_KEY` |
| COMET-Kiwi | Off | Set `HF_TOKEN` after gated-model access |

</details>

<details>
<summary><b>Development</b></summary>

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
ruff check .
```

Tests need no Ollama, models, or network.

</details>

## About and attribution

TolmachEX is developed and maintained by Zeeksun. Copyright © 2026 Zeeksun — TolmachEX modifications and development.

TolmachEX is based on Tolmach Book Translator by Artem Kazakov Kozlov (KazKozDev). Original project copyright © 2024–2026 Artem Kazakov Kozlov. TolmachEX does not claim authorship of the original project.

- [TolmachEX repository](https://github.com/Zeeksun/TolmachEX-API-Translate)
- [Original Tolmach Book Translator repository](https://github.com/KazKozDev/book-translator)
- [Full legal information](DISCLAIMER.md)

## License

[AGPL-3.0-only](LICENSE)

<br><br>

<p align="center">
  <a href="https://github.com/Zeeksun/TolmachEX-API-Translate/blob/main/LICENSE"><img alt="License: AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue.svg"></a>
  <a href="https://github.com/Zeeksun/TolmachEX-API-Translate/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Zeeksun/TolmachEX-API-Translate/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://www.python.org/"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&amp;logoColor=white"></a>
</p>

<p align="center">
  <a href="https://github.com/Zeeksun/TolmachEX-API-Translate/issues">Issues</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="DISCLAIMER.md">Disclaimer</a> ·
  <a href="https://github.com/KazKozDev/book-translator">Original project</a>
</p>
