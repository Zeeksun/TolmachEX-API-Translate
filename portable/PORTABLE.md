# TolmachEX 2.0.0 · Book Translator — Windows 11 x64

TolmachEX is an independently maintained fork of Tolmach Book Translator by Artem Kazakov Kozlov (KazKozDev). TolmachEX modifications and development are maintained by Zeeksun.

## Upgrade from 1.2.1

Use a short writable path such as `D:\Books\TX`. In a deeply nested folder the 1.2.1 updater can finish installing the new version but leave a backup in `temp` because of the Windows path limit. To avoid this, close the program, copy the entire installation to a short path and update that copy. Keep the original folder as your backup. The old updater's leftover files may contain private data.

Finish active tasks, close Portable and back up the **entire installation** before updating. Reopen the old copy and use its update button when the stable release is available. For a manual upgrade follow the steps below. Keep the original installation available until you have checked saved translations, terms and settings. The first use of character storage in an existing database creates a local backup next to the database. Keep that file private.

For experimental character databases keep the original folder separate. Start this release with clean storage. Do not mix files from different application versions. **Import Legacy Data.exe** is for moving from a source installation.

## Character cards

In **Glossary**, switch on **Character cards**. Choose local or API preparation and verification independently. After preparation review the quotes, identities, number, pronouns and agreement. Check the proposed workload before automatic verification. Confirmed results may be applied to the book immediately. Recheck unresolved cases or decide them manually. A shared glossary holds the series cards. Preview additions before transferring them, and review conflicts separately.

Use **Character context** to inspect the draft hints for a fragment. A verified block confirms what the client included. The model can still misinterpret it. Reopen the built-in **Guide** for walkthroughs in all six interface languages.

### Translation context

Leave **Translation context window** empty for automatic selection. A manual value is in tokens and applies to draft translation on Start and Resume. Clear it when changing endpoints unless the same limit applies. Ollama reports a running model through [the running models endpoint](https://docs.ollama.com/api/ps). If the model is unloaded, the program looks for an explicit num_ctx through [model details](https://docs.ollama.com/api/show). A trained maximum alone cannot establish the actual allocation. In the absence of a configured value the local request asks for 4096, subject to a lower reported ceiling.

For a recognized API model and endpoint the application can use its local table of context limits. An unfamiliar endpoint or model starts with an estimated 8192 tokens. No inference request is made to discover a limit.

The diagnostic token estimate is approximate. The planner measures the rendered prompt in UTF-8 bytes and uses a conservative allowance of one token per byte, 96 additional tokens for framing and at least 256 for the answer. These allowances cannot model every tokenizer, provider template or reasoning budget. Relevant rules remain part of the prompt when it is shortened. The planner can split at a paragraph or sentence boundary, which can increase the number of requests. If the server reports a smaller limit, set that limit before resuming.

Character checks use a separate API read timeout. Auto allows 600 seconds at max effort and 300 seconds otherwise. Read timeouts and connection drops can leave a request billable. Apply saved results first. Continuing with unsent requests excludes uncertain packets. Resending them requires a separate confirmation. No local check can determine provider billing.

## Launch

Download the Windows x64 Portable ZIP from the [latest stable release](https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest). The matching `.zip.sha256` asset contains the checksum for manual verification.

1. Run **TolmachEX.exe** from the extracted application folder. If you have the distribution ZIP, extract it fully to a writable folder first.
2. If Windows reports that WebView2 Runtime is missing, install it from the [Microsoft download page](https://developer.microsoft.com/microsoft-edge/webview2/).
3. Configure models and APIs in **Settings**, then select **Save settings**. Keys last for the current session by default. Select **Remember API key** for each key you want to keep across launches. To use local language models, install and run Ollama separately. Ollama manages its own data.

The embedded Python runtime runs without a system Python installation. Ollama is optional for **Custom API** glossary preparation and translation. Choose **Skip refinement** to finalize a draft without a local model.

Extract the entire ZIP with Windows Explorer. The bundled desktop host has its own .NET configuration for loading the managed libraries shipped in the ZIP. Windows keeps its download origin markers and applies its normal security checks.

The application header displays the installed version.

## Prepare and translate

1. Open **Settings** and configure the roles: **Glossary Preparation**, **Translation**, **Refinement & Verification**, **Quality Check**, and, if needed, **Glossary Verification & Review Desk**. Glossary preparation and translation settings are independent.
2. On the home page, choose the languages and genre, then select the source book. Press **Prepare** to propose terms, then review and edit the glossary.
3. For a series, choose a **Shared Glossary**. After **Prepare**, press **Sync with Shared Glossary** and review the merged terms. Use **Update Shared Glossary** only to approve entries for the shared list.
4. Press **Start** to create the draft. Start does not automatically update the shared glossary.
5. **Continue** runs Refinement. This stage is optional: choose **Skip refinement** in Settings to keep the draft as final, or **Suggest only** to review proposed edits manually.
6. Compare Source, Draft, and Final in the **Review desk**, run the needed **Quality Check** items, and export the result.

Prepare stores a book's glossary separately for each book and language pair. You can review and edit it before Start.

The preparation clock keeps running while the window reconnects to the local task. The percentage shows the last reported progress. If a stop request remains unconfirmed for ten seconds, you can retry it for the same task. After confirmation, TolmachEX waits for the current response and saves valid results before stopping.

When closing an active task, wait for the window to close automatically. Closing it again offers an early exit. **No** keeps waiting. Exiting early preserves committed checkpoints but may lose a response you have already paid for. Review the provider's request history before resuming after a lost response or HTTP 409. **Resume preparation** with the same book and settings reuses compatible checkpoints. Starting over replaces them.

Local terminology detection and neural quality checks prompt you to download their components when first used. Manage those components in **Settings → Manage Components**. Components run on the CPU. COMET-Kiwi requires access to its model on Hugging Face; an optional read token can be supplied for one installation session.

## Move and update the Portable application

To move the application, close it and copy the entire TolmachEX folder to the new location. Run the EXE from the copied folder.

TolmachEX checks the official GitHub Releases once per launch, in the background. When a compatible stable release is available, select **Update to v…** beside the language selector. Read the release notes and choose **Download and install**. You can cancel while TolmachEX prepares the update. Finish active work before confirming the restart.

The app verifies the full archive using the SHA-256 digest GitHub publishes for the ZIP asset. The `.zip.sha256` file on the release page is for manual verification.

The updater replaces `runtime` and the distributed files listed below. Books, translations, glossaries, settings, models, and logs stay in the application folder. The updater and rollback leave `config/workflow-settings.sqlite3` in place. It stores workflow preferences and DPAPI-encrypted credentials in separate tables. Windows ties decryption to the account that saved the key, typically on the same PC. If Windows cannot decrypt a key after a move, enter it again in Settings. Leave this database and its SQLite sidecar files out of shared copies and diagnostic archives.

The installer stores its journal, staging area and backups in `temp`. Before starting the new version, it saves the SQLite databases and their sidecar files, along with Portable preferences and window settings. It removes the backup after the new window loads and the databases can be read. If startup fails, it restores the previous program and the saved database and settings files. If the updater is interrupted, open `TolmachEX.exe` again from the same folder to resume recovery. The updater writes recovery details to `logs/update.log`.

### Manual update for copies without the update button

1. Close TolmachEX and back up the entire application folder.
2. Open the folder containing the new `TolmachEX.exe`. If you have a distribution ZIP, extract it to a separate folder first.
3. In the working folder, rename the old `runtime` folder, for example to `runtime.previous`. Copy the complete new `runtime` folder into its place.
4. Replace only these files from the new build: `TolmachEX.exe`, `Import Legacy Data.exe`, `PORTABLE.md`, `LICENSE`, `DISCLAIMER.md`, `SOURCE.zip`, and `THIRD-PARTY-NOTICES.txt`. Keep the working `data`, `config`, `components`, `models`, `logs`, `cache`, and `temp` folders.
5. Run the updated `TolmachEX.exe`. To roll back, close the application and run `TolmachEX.exe` from the backup.

## Move from the browser version

1. In the previous version, open **Settings → Export settings** and save the JSON file. For an older copy, open the updated source interface at the same address and port to read settings from the same browser profile.
2. Stop the old server and extract Portable to a new folder. Before its first launch, run **Import Legacy Data.exe** and select the old application folder containing `translations.db`. The importer creates consistent SQLite copies and transfers ordinary files from the books, glossaries, translations, models, and logs folders. The source folder remains available.
3. Run Portable, open **Settings → Import settings**, select the JSON file, and select **Save settings**. Enter API keys separately. If a book was selected in the browser version, select its source file again. Glossaries and saved jobs load from the imported database.

If the old version has a Hugging Face cache outside its project folder, you can copy its `models--…` folders from `hub` into Portable's `models/hub`. The installer checks for local weights first. Preserve the files targeted by links inside the cache. The old virtual environment contains paths tied to its installation and is replaced by Portable's embedded environment.

## Build from source

To run from source in a browser, double-click `Launch Book-Translator.bat` in the project root, or run `python launch.py` from a terminal.

To build Portable, install Python 3.12 or newer and pip 25.3 or newer on Windows x64. Double-click `Build-portable.bat` in the project root. If required files are not already cached, the build downloads them from Python.org and PyPI. Later builds reuse the prepared Python runtime and libraries in `build` while their versions match.

After the build, a window shows the full path to `TolmachEX.exe`. Each build has its own folder under `dist/portable-…/TolmachEX`. Run the EXE there or move the entire folder. To create an additional ZIP distribution, run `Build-portable.bat --zip` from a terminal in the project root. Each Portable distribution includes `SOURCE.zip` with the corresponding source code, along with `LICENSE`, `DISCLAIMER.md`, and `THIRD-PARTY-NOTICES.txt`.

## Release archive and checksums

1. Use a three-component `MAJOR.MINOR.PATCH` version, including a `.0` patch component. Set that exact version in `src/static/version.js` before building. Build the tested stable source with `Build-portable.bat --zip`. For application version `2.0.0`, the build creates `TolmachEX-v2.0.0-Windows-x64-Portable.zip`, whose root folder has the same name without `.zip`, and its `.zip.sha256` file. The launcher and updater executables carry the same product and file version metadata.
2. After local review and publication approval, in [the official GitHub repository](https://github.com/Zeeksun/TolmachEX-API-Translate/releases), create a release titled `TolmachEX v2.0.0` with the matching `v2.0.0` tag on the stable commit. Attach the generated ZIP and checksum with their original filenames and add the release notes. Keep the three-component form even when the patch is zero. Previously published tags and assets remain unchanged. The updater continues to recognize older two-component tags and the corresponding historical archive names.
3. Before publishing, verify that GitHub lists the ZIP asset with a `sha256:` digest matching the generated checksum, then publish it as a stable release. The updater reads the digest from the public GitHub API. The checksum file is available for manual downloads. Drafts and prereleases are excluded from the in-app check.
4. Test with a disposable copy of a previous updater-enabled build and a separate set of test data. That copy must retain the root launcher and the current archive layout. Startup migrations must be transactional and limited to the backed-up `translations.db`, `cache.db` and Portable settings files. Changes that migrate additional storage need a compatible backup and recovery path before distribution through this updater.

See the [TolmachEX project page](https://github.com/Zeeksun/TolmachEX-API-Translate) for project history and [support and feedback](https://github.com/Zeeksun/TolmachEX-API-Translate#support-and-feedback) for contact information. The Portable distribution includes `LICENSE`, `DISCLAIMER.md`, and `THIRD-PARTY-NOTICES.txt` next to `TolmachEX.exe`.
