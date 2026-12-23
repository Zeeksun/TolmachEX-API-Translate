<p align="center">
  <img src="src/static/assets/tolmachex-icon.png" alt="TolmachEX emblem" width="96">
</p>

<h1 align="center">TolmachEX 2.0.0</h1>

<p align="center"><a href="README.ru.md">Русский</a> · <a href="README.es.md">Español</a> · <a href="README.fr.md">Français</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ar.md">العربية</a></p>

<p align="center">
  <strong>Translate a book. Keep names, character details and terminology consistent across the series.</strong>
</p>

<p align="center">
  <a href="https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest"><img alt="Latest stable release" src="https://img.shields.io/github/v/release/Zeeksun/TolmachEX-API-Translate"></a>
  <a href="https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest"><img alt="Latest release downloads across all assets" src="https://img.shields.io/github/downloads/Zeeksun/TolmachEX-API-Translate/latest/total?label=release%20downloads"></a>
  <a href="#install-on-windows"><img alt="Windows 11 x64 Portable" src="https://img.shields.io/badge/Portable-Windows%2011%20x64-0078D4"></a>
  <a href="LICENSE"><img alt="License: AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue"></a>
</p>

<p align="center">
  <strong><a href="https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest">Download TolmachEX Portable for Windows 11 x64</a></strong>
  <br>
  <a href="#translate-a-book">Translation workflow</a> ·
  <a href="#configure-models">Model setup</a> ·
  <a href="#run-from-source">Run from source</a> ·
  <a href="#support-and-feedback">Support</a>
</p>

TolmachEX is an open source workspace for literary translation. Translate with local models through Ollama or connect a compatible API. Choose how names should be written, check who is speaking and compare the draft with the original before you export. The same workflow works for a short story or a multi-volume series.

**New in 2.0.0** · Character cards collect names, evidence and grammatical details. Confirm a fact once, restrict it to part of the book or share it with the series. The character context view shows which hints were included for a passage, where they came from and why others were withheld.

## Up to 87.5% fewer grammatical agreement errors

Two reviewers independently compared English-to-Russian translations by **GPT-6 Luna High** in a blind review of 48 scenes from 12 mini-books (2,707 English words).

| Findings | Reviewer | 1.2.1 | 2.0.0¹ | Reduction |
| --- | :---: | ---: | ---: | ---: |
| Grammatical agreement | 1 | 8 | **1** | 87.5% |
| Grammatical agreement | 2 | 11 | **2** | 81.8% |
| Major or critical issues | 1 | 18 | **7** | 61.1% |
| Major or critical issues | 2 | 27 | **17** | 37% |

Both reviewers preferred the **2.0.0** translation in **31 scenes** and **1.2.1** in **11**. They disagreed on 6 scenes.

> ¹ The 2.0.0 results come from prerelease beta.17 with curated reference character cards. Both versions used the same glossary. These figures apply to this corpus only. Automatically generated cards may yield different results.

![Character cards alongside the terminology of a sample book](assets/screenshots/05-characters.jpg)

| | |
| --- | --- |
| **Import** | EPUB, PDF with a text layer, DOCX and TXT |
| **Export** | EPUB, PDF and TXT |
| **Translation languages** | English, Russian, Spanish, French, German, Italian, Portuguese, Chinese, Japanese, Korean and Turkish |
| **Interface languages** | English, Arabic, Chinese, French, Russian and Spanish |

PDF import extracts text and does not preserve the page layout or images. Run OCR on scanned PDFs before importing them. DOCX import uses Heading 1 sections as chapter boundaries where present.

## Install on Windows

1. Open the [latest stable release] and download `TolmachEX-v2.0.0-Windows-x64-Portable.zip` from **Assets** for this version. The matching `.zip.sha256` file contains the SHA-256 checksum for manual verification.
2. Compare the archive hash with the checksum using `Get-FileHash .\TolmachEX-v2.0.0-Windows-x64-Portable.zip -Algorithm SHA256`. Extract the entire ZIP into a folder you can write to, then run **TolmachEX.exe** from that folder. Portable includes its own Python runtime. If Windows reports that WebView2 Runtime is missing, install it from [Microsoft][webview2].
3. Open **Settings**, [configure your models](#configure-models), and choose **Save settings**.

Portable keeps its settings, translation databases, logs and optional components in its application folder. See the [Portable guide](portable/PORTABLE.md) for moving an installation, migrating from the browser version, and troubleshooting updates.

### Update Portable

**From 1.2.1** · Finish active work, close the program and back up the complete installation folder. Keep a copy of your original books. The first launch adds character storage to the existing database. Keep experimental character databases in their own installations.

To avoid long paths during cleanup by the 1.2.1 updater, run the update in a copy at a short path such as `D:\Books\TX`.

At launch, Portable checks GitHub for a compatible stable release. When one is available, choose **Update to v…** beside the language selector, review the release notes and confirm the download. The updater verifies the complete archive against the SHA-256 digest published by GitHub. It preserves user data and can restore the previous program if the updated version fails its startup check. For copies without an update button, follow the [manual update instructions](portable/PORTABLE.md#manual-update-for-copies-without-the-update-button).

## Translate a book

1. **Upload.** Choose the source and target languages and select your book.
2. **Prepare.** Generate a book glossary, then review and edit the proposed terms. For a series, choose a **Shared Glossary** for the same language pair and select **Sync with Shared Glossary** after preparation. Use **Update Shared Glossary** to save approved entries back to the shared list.
3. **Characters** (optional). Enable **Character cards** in Glossary, choose the preparation and verification models and select **Prepare characters**. Check quotations before approving names and grammar. Recheck unresolved cases, then preview additions to the series separately from terms.
4. **Start.** Translate the book in chunks using its current glossary. You can follow the progress as sections finish.
5. **Continue** (optional). Run refinement to propose corrections. Choose whether to apply verified fixes automatically, review suggestions yourself, or skip refinement and use the draft as the final text.
6. **Review and export.** Open the **Review desk** to compare Source, Draft and Final. Run the quality checks you need, edit the final text, then export it as EPUB, PDF or TXT.

Quality checks can flag possible issues such as missing text, repeated passages, changed numbers and glossary violations. Review the results and proofread the final text before publication. Time and quality depend on the book, the models and the hardware or API used.

Automatic glossary verification lets you apply selected changes to the book glossary. **Update Shared Glossary** lists conflicts separately from new terms. New terms are selected by default. Expand the list to exclude any before saving.

During glossary preparation the window reconnects automatically if the local task stops responding. A confirmed stop lets the current request finish and saves its validated result. **Resume preparation** uses compatible checkpoints for the same book and settings. If the provider may already have processed a request with no saved response, check the provider's history before resuming to avoid a possible second charge.

### What to check when translating fiction

- Choose `exact` for a fixed label, `inflectable` for names that take endings and `preferred` for a suggested translation. Shared terms take precedence during synchronization. Review new terms and conflicts before updating the series.
- For a returning character, compare the inherited grammar with evidence in this book. Set a local exception if needed. Keep uncertain identities separate. A name can refer to different people in different scenes.
- In **Character context** select a fragment or a character. Check whether a request was sent, served from cache or interrupted. The snapshot used for the draft stays with that job. Start another translation to use newly edited cards.

## Screenshots

Screens from 2.0.0 use a fictional sample and simulated model responses. Click an image for the full view.


| Translated book | External API settings |
| --- | --- |
| <img src="assets/screenshots/01-translated-book.jpg" alt="TolmachEX home screen with an English source passage and its Russian translation" width="420"> | <img src="assets/screenshots/02-api-settings.jpg" alt="TolmachEX settings with the Custom API provider selected and no API key entered" width="420"> |
| *Compare the source, draft and refined text while tracking a book's translation.* | *Configure an external API endpoint and format for translation roles.* |

| Shared glossary manager | Translation review editor |
| --- | --- |
| <img src="assets/screenshots/03-glossary-manager.jpg" alt="TolmachEX shared glossary manager showing a series glossary" width="420"> | <img src="assets/screenshots/04-review-editor.jpg" alt="TolmachEX review desk comparing a source passage, draft and editable final text" width="420"> |
| *Keep approved terminology consistent across books in a series.* | *Review each chunk beside its source and edit the final text.* |

| Character context | Built-in guide |
| --- | --- |
| ![Hints for a specific passage](assets/screenshots/06-context.jpg) | ![Setup, walkthroughs and troubleshooting](assets/screenshots/07-guide.jpg) |

## Configure models

| Setup | What to configure |
| --- | --- |
| **Local Ollama** | Install and start [Ollama], download models suitable for your hardware, and select them in **Settings** for the roles you want to run. |
| **External API** | Select **Custom API** under **Glossary Preparation**, **Translation**, or both. Each role has its own API base URL, model ID, API key and API format. Select the format supported by your provider: Responses or Chat Completions. Choose **Skip refinement** if you want to finish with the draft without running a local refinement model. |

**Glossary and character verification · Review desk** has a separate provider profile. Choose a supported provider or a compatible service. Use the verification key for glossary and card checks and the Review Desk key for editorial decisions. For a custom service, automatic glossary verification requires Responses with web search. Select Ollama or API for each card role on Home. Optional local terminology and quality check components can be installed from **Settings → Manage Components** in Portable.

API keys are kept for the current session by default. In Windows Portable, **Remember API key** stores a key encrypted through Windows DPAPI for the Windows account that saved it. External APIs and Ollama Cloud may receive passages, glossaries or translation context, and providers may charge for their use. See [Privacy and external services](DISCLAIMER.md#privacy-and-external-services).

<details>
<summary>API endpoints and local configuration</summary>

- For a Custom API, enter the provider's API base URL, such as a URL ending in `/v1`. TolmachEX appends `/responses` or `/chat/completions` according to the selected format.
- Glossary Preparation and Translation send the reasoning effort selected for their own role. **Provider default** leaves the choice to the provider. Supported levels depend on the provider and model. The verification profile has its own effort control for terms, cards and Review. A submitted level does not confirm its use by the server.
- Leave the translation context window empty for automatic sizing. For an unknown API the estimate is 8192 tokens. Enter the real limit when known. Long requests can be split. Card verification has an independent read timeout (300, 600 or 900 seconds). Auto selects 600 seconds for max effort and 300 otherwise.
- Custom API glossary preparation saves checked excerpts, entity decisions and rendering batches locally. After an interruption or restart, select the same book and settings, press **Prepare**, and choose **Resume preparation**. Saved requests are reused. Restarting with the same settings asks before replacing saved progress. Different settings keep a separate checkpoint.
- External rendering checks confirmed name variants and earlier proposals across batches. Review alternate translations beneath the preparation status and approve a wording in the book glossary. Approved shared terms keep priority. Preparation saved before these checks uses a separate checkpoint and requires a new run.
- Preparation keeps its progress, proposal and conflicts when you open Logs or Settings. Home reconnects to the saved book job. If the book already has an editable glossary, the prepared result is available separately to copy.
- Glossary preparation tries a JSON schema first. Confirmed provider incompatibility switches it to JSON Mode or plain JSON instructions. A malformed or truncated response can trigger one corrective request for the affected excerpt or batch, which the provider may bill.
- The source launcher opens the app at `127.0.0.1:5001` by default. Set `PORT` before launching if that port is in use.
- Settings JSON can be exported and imported from **Settings**. After importing, select **Save settings** and enter any API keys separately.

</details>

## Run from source

Use Python 3.10 or later with pip and internet access for the first installation. Local model weights require additional disk space and RAM. Run the launcher in the project folder.

```bash
python launch.py
```

On Windows you can use `py -3 launch.py` or open [Launch Book-Translator.bat](Launch%20Book-Translator.bat). The launcher creates a virtual environment, installs dependencies and opens the local interface in your browser. Use `python launch.py --external-api` to skip the launcher’s Ollama setup check when using external APIs.

See [Contributing](CONTRIBUTING.md) for the development setup and the [Portable build instructions](portable/PORTABLE.md#build-from-source) for building the Windows desktop package.

### Build Windows Portable

Use Windows x64, Python 3.12 or later, pip 25.3 or later and the .NET Framework x64 C# compiler. Run `python portable/build.py --zip` or `Build-portable.bat --zip`. The build uses the locked Windows dependency set. Find the folder, ZIP and checksum under `dist/portable-…`. The application includes source code in `SOURCE.zip`. See [Portable installation and updates](portable/PORTABLE.md) for migration and recovery.

## Support and feedback

- Questions and feedback: email [Zeeksun](mailto:mahorp38@gmail.com).
- Bugs and feature requests: use [GitHub Issues] if issue creation is available to you, or email [Zeeksun](mailto:mahorp38@gmail.com).
- Security vulnerabilities: report them privately using the [Security Policy](SECURITY.md).

## Project and license

TolmachEX is developed and maintained by [Zeeksun](https://github.com/Zeeksun). Copyright © 2026 Zeeksun — TolmachEX modifications and development.

TolmachEX is an independently maintained fork of [Tolmach Book Translator](https://github.com/KazKozDev/book-translator), created by Artem Kazakov Kozlov (KazKozDev). Original project copyright © 2024–2026 Artem Kazakov Kozlov. TolmachEX does not claim authorship of the original project.

[AGPL-3.0-only license](LICENSE) · [Disclaimer](DISCLAIMER.md) · [Changelog](CHANGELOG.md)

[latest stable release]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest
[GitHub Issues]: https://github.com/Zeeksun/TolmachEX-API-Translate/issues
[Ollama]: https://ollama.com/download
[webview2]: https://developer.microsoft.com/microsoft-edge/webview2/
