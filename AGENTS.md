# Repository workflow

- Keep downloads, development environments, caches and generated artifacts on drive D: on this Windows computer.
- Make code changes on CT01 or a dedicated feature branch. Do not commit or push project changes directly to main.
- Complete changes and local validation first, and update the local tool for the user to test. Do not push or open a pull request until the user explicitly approves after testing. Report validation when a pull request is authorized.
- The user's current repository target is https://github.com/rcdlee/Agentic-for-Genshin. Keep the previous ChamLeeHam remote for reference; do not push to it by default.
- Leave the pull request for the user to review; merge only when the user explicitly requests that particular merge.
- Enable the repository's local branch guard with scripts/enable-local-branch-guard.ps1 for each new clone. Never bypass the guard to push directly to main.
- Keep API keys, login credentials, user data, caches, virtual environments and build outputs out of Git.

# Source organization

- Keep Python application code under `src/genshin_assistant/`, grouped by application, AI, tools, bot, features, integrations, presentation and common utilities. Use qualified package imports.
- Keep Agent tool schemas/factories in `tools/`, HTTP implementations in `tools/providers/`, and explicit registrations in `tools/catalog.py`. Bind request state through `ToolRuntime`; do not add inline tool implementations to the Agent orchestrator or auto-load arbitrary files.
- Place regression tests under the matching `tests/` category and shared fixtures under `tests/fixtures/`; run `scripts/test.ps1` or `python -m unittest discover -s tests -t .`.
- Keep developer commands in `scripts/`, bundling inputs in `packaging/`, deployment templates in `deploy/`, and documentation in `docs/`.
- Put WinUI feature code under `native_ui/Features/` and shared front-end services/models under their corresponding directories.
- Resolve Python resources through `genshin_assistant.common.paths.ASSETS`; do not assume the working directory contains resources.
