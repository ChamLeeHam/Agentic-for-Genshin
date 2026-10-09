# Repository workflow

- Keep downloads, development environments, caches and generated artifacts on drive D: on this Windows computer.
- Make code changes on CT01 or a dedicated feature branch. Do not commit or push project changes directly to main.
- Complete changes and local validation first, and update the local tool for the user to test. Do not push or open a pull request until the user explicitly approves after testing. Report validation when a pull request is authorized.
- The user's current repository target is https://github.com/rcdlee/Agentic-for-Genshin. Keep the previous ChamLeeHam remote for reference; do not push to it by default.
- Leave the pull request for the user to review; merge only when the user explicitly requests that particular merge.
- Enable the repository's local branch guard with scripts/enable-local-branch-guard.ps1 for each new clone. Never bypass the guard to push directly to main.
- Keep API keys, login credentials, user data, caches, virtual environments and build outputs out of Git.
