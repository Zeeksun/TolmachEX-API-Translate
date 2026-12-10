# Contributing to TolmachEX

TolmachEX is developed and maintained by [Zeeksun](https://github.com/Zeeksun). Start with the [README](README.md) to understand the application and its relationship to the original Tolmach project.

## Discuss the change

Send reproducible bugs, feature proposals and questions to [Zeeksun](mailto:mahorp38@gmail.com), or use the [TolmachEX issue tracker](https://github.com/Zeeksun/TolmachEX-API-Translate/issues) if issue creation is available to you. Discuss the scope before starting work on a substantial change. Report vulnerabilities privately as described in the [Security Policy](SECURITY.md).

## Set up the project

Use Python 3.10 or later. Clone your fork and create a topic branch from `dev`. In a virtual environment, install the development dependencies and run the checks:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
ruff check .
```

The test suite can run without Ollama or model calls. For manual checks, follow the [source launch instructions](README.md#run-from-source). Install and start Ollama if you need to exercise local model features. See the [Portable guide](portable/PORTABLE.md#build-from-source) for Windows desktop builds.

## Prepare a pull request

- Target `dev` for routine contributions. The project uses `main` for stable releases.
- Keep the change focused, explain why it is needed, and link any related issue.
- Describe the checks you ran and their results. Include a regression test when a change can fail silently.
- Update the relevant documentation when user-facing behavior changes. Include screenshots if they help explain a visible change.

## Report a bug

Include the TolmachEX version, Windows Portable or source installation, operating system, model and provider if relevant, and steps to reproduce. Open **Log** from the app header or inspect the relevant excerpt of `logs/translations.log`. Remove API keys, private passages, and personal details before sharing any diagnostics.
