# Repository workflow

- Keep downloads, development environments, caches and generated artifacts on drive D: on this Windows computer.
- Make code changes on CT01 or a dedicated feature branch. Do not commit or push project changes directly to main.
- Push completed changes to the development branch and open a pull request targeting main. Report validation in the pull request description.
- Leave the pull request for the user to review; merge only when the user explicitly requests that particular merge.
- Enable the repository's local branch guard with scripts/enable-local-branch-guard.ps1 for each new clone. Never bypass the guard to push directly to main.
- Keep API keys, login credentials, user data, caches, virtual environments and build outputs out of Git.
