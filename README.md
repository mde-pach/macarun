<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo-light.svg" alt="macarun" height="96">
  </picture>
</p>

<p align="center"><b>Your Mac is the macOS runner you were waiting for.</b></p>

<p align="center">
  <a href="https://github.com/mde-pach/macarun/actions/workflows/ci.yml"><img src="https://github.com/mde-pach/macarun/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-c2255c" alt="License: MIT"></a>
</p>

<p align="center"><img src="docs/assets/demo.svg" alt="git push, then macarun: the test job runs and CI passes" width="720"></p>

macarun runs the macOS jobs of your GitHub Actions workflows on your own Mac,
right after a push. Results show up on GitHub as usual.

- **One command.** It runs the waiting jobs, then exits. No background service, no configuration file.
- **Sandboxed, without a VM.** Jobs run in Apple's built-in sandbox and can't read your home folder.
- **Only your commit.** A job from any other commit is refused before it runs anything.
- **Clean.** Each job gets a new folder and a one-job runner. Both are gone when it ends.

## Get started

You need a Mac, [uv](https://docs.astral.sh/uv/) and the [GitHub CLI](https://cli.github.com/), logged in.

```sh
uv tool install git+https://github.com/mde-pach/macarun
```

Send your macOS jobs to your own machine:

```diff
 jobs:
   test:
-    runs-on: macos-latest
+    runs-on: self-hosted
```

Then push and run it:

```sh
git push && macarun
```

## Before you rely on it

> [!WARNING]
> The sandbox protects your files from mistakes in CI you trust. It is not a barrier against hostile code. Read a pull request from someone else before you approve its workflows.

`sudo`, `brew install`, containers and `actions/setup-python` don't work inside a job.
The [documentation](https://mde-pach.github.io/macarun/) lists what a job can do, and what to use instead.

## Contributing

```sh
uv run pytest && uv run mypy && uv run ruff check
```

This repository's macOS tests run through macarun.

## License

[MIT](LICENSE)
