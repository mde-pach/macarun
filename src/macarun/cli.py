"""macarun: run the macOS jobs of the commit you just pushed."""

import argparse
import subprocess
import sys
import time

from macarun import github, runner

APPEAR = 60.0  # Seconds GitHub gets to create the runs of a pushed commit.

PUBLIC = """\
{name} is public: a stranger's pull request could run code on this Mac.
Allow it only with your approval, then run macarun again:

  gh api -X PUT repos/{name}/actions/permissions/fork-pr-contributor-approval \\
    -f approval_policy=all_external_contributors"""


def job_waiting(sha: str) -> bool:
    labels = frozenset(map(str.lower, runner.LABELS))
    return any(
        job.status == "queued" and "self-hosted" in job.labels and job.labels <= labels
        for run in github.runs(sha)
        if run.status != "completed"
        for job in github.jobs(run)
    )


def job_is_from(sha: str, runner_name: str) -> bool:
    """Whether the job GitHub gave to this runner belongs to the commit."""
    return any(
        job.runner == runner_name
        for run in github.runs(sha)
        for job in github.jobs(run)
    )


def macarun() -> int:
    name, public = github.repo()
    if public and not github.outsiders_need_approval():
        print(PUBLIC.format(name=name), file=sys.stderr)
        return 1

    head = ["git", "rev-parse", "HEAD"]
    sha = subprocess.run(
        head, check=True, capture_output=True, text=True
    ).stdout.strip()
    print(f"{name} {sha[:7]}", flush=True)

    deadline = time.monotonic() + APPEAR
    while not (runs := github.runs(sha)):
        if time.monotonic() > deadline:
            print(
                "GitHub has no workflow run for this commit. Is it pushed?",
                file=sys.stderr,
            )
            return 1
        time.sleep(runner.POLL)

    # A finished job can unlock others, so stay until every run is completed.
    while any(run.status != "completed" for run in runs):
        if job_waiting(sha):
            runner.run_job(
                lambda: job_waiting(sha), lambda name: job_is_from(sha, name)
            )
        else:
            time.sleep(runner.POLL)
        runs = github.runs(sha)

    passed = all(run.conclusion in ("success", "skipped", "neutral") for run in runs)
    print("CI passed" if passed else "CI failed")
    return 0 if passed else 1


def main() -> int:
    argparse.ArgumentParser(prog="macarun", description=__doc__).parse_args()
    try:
        return macarun()
    except KeyboardInterrupt:
        return 130
    except subprocess.CalledProcessError as error:
        print(error.stderr or error, file=sys.stderr)
        return 1
    except runner.RunnerError as error:
        print(error, file=sys.stderr)
        return 1
