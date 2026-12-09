# TolmachEX · Book Translator · V1.0.1 — Windows 11 x64

TolmachEX is an independently maintained fork of Tolmach Book Translator by Artem Kazakov Kozlov (KazKozDev). TolmachEX modifications and development are maintained by Zeeksun.

## Launch

1. Run **TolmachEX.exe** from the extracted application folder. If you have the distribution ZIP, extract it fully to a writable folder first.
2. If Windows reports that WebView2 Runtime is missing, install it from the [Microsoft download page](https://developer.microsoft.com/microsoft-edge/webview2/).
3. Configure models and APIs in **Settings**. API keys remain available until the application closes. To use local language models, install and run Ollama separately; Ollama manages its data under its own rules.

The embedded Python runtime runs without a system Python installation. Ollama is optional for **Custom API** glossary preparation and translation. Choose **Skip refinement** to finalize a draft without a local model.

Download Portable from the official release page and verify the published SHA-256 checksum. Extract the entire ZIP with Windows Explorer. The bundled desktop host has its own .NET configuration for loading the managed libraries shipped in the ZIP. Windows keeps its download origin markers and applies its normal security checks.

The application header shows **TOLMACHEX · BOOK TRANSLATOR · V1.0.1**. Version 1.0.1 identifies this TolmachEX maintenance release and does not change database, API, or saved-project identifiers.

## Prepare and translate

1. Open **Settings** and configure the roles: **Glossary Preparation**, **Translation**, **Refinement & Verification**, **Quality Check**, and, if needed, **Glossary Verification & Review Desk**. Glossary preparation and translation settings are independent.
2. On the home page, choose the languages and genre, then select the source book. Press **Prepare** to propose terms, then review and edit the glossary.
3. For a series, choose a **Shared Glossary**. After **Prepare**, press **Sync with Shared Glossary** and review the merged terms. Use **Update Shared Glossary** only to approve entries for the shared list.
4. Press **Start** to create the draft. Start does not automatically update the shared glossary.
5. **Continue** runs Refinement. This stage is optional: choose **Skip refinement** in Settings to keep the draft as final, or **Suggest only** to review proposed edits manually.
6. Compare Source, Draft, and Final in the **Review desk**, run the needed **Quality Check** items, and export the result.

Prepare stores a book's glossary separately for each book and language pair. You can review and edit it before Start.

Local terminology detection and neural quality checks prompt you to download their components when first used. Manage those components in **Settings → Manage Components**. Components run on the CPU. COMET-Kiwi requires access to its model on Hugging Face; an optional read token can be supplied for one installation session.

## Move and update the Portable application

To move the application, close it and copy the entire TolmachEX folder to the new location. Run the EXE from the copied folder.

To update a working Portable installation:

1. Close TolmachEX and back up the entire application folder.
2. Open the folder containing the new `TolmachEX.exe`. If you have a distribution ZIP, extract it to a separate folder first.
3. In the working folder, rename the old `runtime` folder, for example to `runtime.previous`. Copy the complete new `runtime` folder into its place.
4. Replace only these files from the new build: `TolmachEX.exe`, `Import Legacy Data.exe`, `PORTABLE.md`, `LICENSE`, `DISCLAIMER.md`, `SOURCE.zip`, and `THIRD-PARTY-NOTICES.txt`. Keep the working `data`, `config`, `components`, `models`, `logs`, `cache`, and `temp` folders.
5. Run the updated `TolmachEX.exe`. To roll back, close the application and run `TolmachEX.exe` from the backup.

## Move from the browser version

1. In the previous version, open **Settings → Export settings** and save the JSON file. For an older copy, open the updated source interface at the same address and port to read settings from the same browser profile.
2. Stop the old server and extract Portable to a new folder. Before its first launch, run **Import Legacy Data.exe** and select the old application folder containing `translations.db`. The importer creates consistent SQLite copies and transfers ordinary files from the books, glossaries, translations, models, and logs folders. The source folder remains available.
3. Run Portable, open **Settings → Import settings**, select the JSON file, and confirm the import. Re-enter API keys. If a book was selected in the browser version, select its source file again. Glossaries and saved jobs load from the imported database.

If the old version has a Hugging Face cache outside its project folder, you can copy its `models--…` folders from `hub` into Portable's `models/hub`. The installer checks for local weights first. Preserve the files targeted by links inside the cache. The old virtual environment contains paths tied to its installation and is replaced by Portable's embedded environment.

## Build from source

To run from source in a browser, double-click `Launch Book-Translator.bat` in the project root, or run `python launch.py` from a terminal.

To build Portable, install Python 3.12 or newer and pip 25.3 or newer on Windows x64. Double-click `Build-portable.bat` in the project root. If required files are not already cached, the build downloads them from Python.org and PyPI. Later builds reuse the prepared Python runtime and libraries in `build` while their versions match.

After the build, a window shows the full path to `TolmachEX.exe`. Each build has its own folder under `dist/portable-…/TolmachEX`. Run the EXE there or move the entire folder. To create an additional ZIP distribution, run `Build-portable.bat --zip` from a terminal in the project root. Each Portable distribution includes `SOURCE.zip` with the corresponding source code, along with `LICENSE`, `DISCLAIMER.md`, and `THIRD-PARTY-NOTICES.txt`.

For project history, full legal information, and source links, see the [README](../README.md) and [DISCLAIMER](../DISCLAIMER.md). The original license is included as `LICENSE`; the third-party notices accompany bundled runtime and package licensing information.
