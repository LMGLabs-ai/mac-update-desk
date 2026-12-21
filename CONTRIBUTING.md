# Contributing to Mac Update Desk

Start with the [beta testing priorities](ROADMAP.md). Feedback on a scan or
cancelled review is useful. You never need to upgrade a package to contribute.

## Report a problem

Search [existing issues](https://github.com/LMGLabs-ai/mac-update-desk/issues)
first. Include your Mac chip, macOS version, app version and the shortest
steps that show the problem. Remove local paths, usernames, package lists
and private project names. [Send security concerns privately](SECURITY.md#reporting-security-concerns).

## Propose a change

1. Fork the repository and create a branch from the current public main.
2. Keep the change focused. Use synthetic package data for tests and images.
   Avoid any test that installs packages, changes pins or relies on your account.
3. Run the [local checks](README.md#development) on a Mac. For a website
   change, open `docs/index.html` at desktop and phone sizes and check the
   video, example screens and copy button. Compare the command to the
   release it advertises without running it.
4. Review the staged files. The repository deliberately allows only specific
   paths in `.gitignore`. Never include signing keys, build outputs or local logs.
5. In the pull request, explain what changed, which checks you ran and what
   still needs testing. Leave release tags and installer pins to maintainers.
