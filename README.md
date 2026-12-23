# macarun

Run your GitHub Actions macOS jobs on your own Mac, right after a push.

```console
$ git push && macarun
me/my-lib 4f2c1ab
  test (3.14) ...
  test (3.14): succeeded
CI passed
```

macarun starts GitHub's official runner for each waiting macOS job, inside
Apple's built-in sandbox and in a folder that is deleted afterwards. When the
commit's workflows are finished, it exits. There is no VM, no background
service and no configuration file.

## Install

You need a Mac, [uv](https://docs.astral.sh/uv/) and the
[GitHub CLI](https://cli.github.com/), logged in with `gh auth login`.

```sh
uv tool install git+https://github.com/mde-pach/macarun
```

## Use

1. In your workflow, send the macOS jobs to your own machine:

   ```yaml
   jobs:
     test:
       runs-on: self-hosted   # was macos-latest
   ```

2. Push, then run `macarun` in the repository. You need admin rights on it.

Jobs run one at a time. Logs and results appear on GitHub as usual, and the
exit code is 0 only if every workflow of the commit passed. A job that nobody
runs waits on GitHub for 24 hours, then fails.

## What a job can do

| | |
|---|---|
| **Write** | Its own folder, which holds the checkout, `HOME` and temporary files |
| **Read** | The system, Homebrew and Xcode, but not your home folder |
| **Connect to** | The network, but not Docker, your SSH agent or other local sockets |

The job doesn't see your shell's environment, so tools installed in your home
folder are missing. Install them in the workflow, for example with
[setup-uv](https://github.com/astral-sh/setup-uv) or
[rust-toolchain](https://github.com/dtolnay/rust-toolchain). When a job fails,
macarun prints what the sandbox blocked.

These don't work:

- `sudo`, `ps` and other setuid programs
- `brew install`
- scripts that write to `/tmp` directly: use `$TMPDIR` or `mktemp`
- `actions/setup-python`, which needs `/Users/runner`: use `setup-uv`
- containers

## Security

The sandbox protects your files from mistakes in CI you trust. It is **not** a
barrier against hostile code: a job can use your network, and read the
environment variables of your other running programs, which macOS does not let a
sandbox prevent.

On a public repository, anyone can open a pull request with code to run.
macarun therefore refuses to start unless GitHub asks for your approval before
running workflows from every outside contributor. Read a pull request before you
approve it.

## Develop

```sh
uv run pytest
uv run mypy
uv run ruff check
```

The sandbox rules are in [`job.sb`](src/macarun/job.sb). This repository's own
macOS tests run through macarun.
