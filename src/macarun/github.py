"""The GitHub calls macarun needs, made through the gh CLI."""

import json
import subprocess
from dataclasses import dataclass
from typing import Any

# gh replaces {owner}/{repo} with the repository of the current folder.
REPO = "repos/{owner}/{repo}"


@dataclass(frozen=True)
class Run:
    id: int
    status: str
    conclusion: str | None


@dataclass(frozen=True)
class Job:
    status: str
    labels: frozenset[str]
    runner: str | None = None


def gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True
    ).stdout


def api(path: str, *args: str) -> Any:
    return json.loads(gh("api", path, *args) or "null")


def repo() -> tuple[str, bool]:
    """The repository's full name, and whether it is public."""
    data = api(REPO)
    return data["full_name"], data["visibility"] == "public"


def outsiders_need_approval() -> bool:
    policy = api(f"{REPO}/actions/permissions/fork-pr-contributor-approval")
    return bool(policy["approval_policy"] == "all_external_contributors")


def runs(sha: str) -> list[Run]:
    data = api(f"{REPO}/actions/runs?head_sha={sha}&per_page=100")
    return [Run(r["id"], r["status"], r["conclusion"]) for r in data["workflow_runs"]]


def jobs(run: Run) -> list[Job]:
    data = api(f"{REPO}/actions/runs/{run.id}/jobs?per_page=100")
    return [
        Job(j["status"], frozenset(map(str.lower, j["labels"])), j["runner_name"])
        for j in data["jobs"]
    ]


def create_runner(name: str, labels: list[str]) -> tuple[int, str]:
    """Register a runner that accepts one job. Returns its id and its config."""
    fields = [f"-f=labels[]={label}" for label in labels]
    data = api(
        f"{REPO}/actions/runners/generate-jitconfig",
        "-XPOST",
        f"-f=name={name}",
        "-F=runner_group_id=1",
        *fields,
    )
    return data["runner"]["id"], data["encoded_jit_config"]


def delete_runner(runner_id: int) -> bool:
    """Unregister a runner. GitHub refuses while the runner has a job."""
    try:
        gh("api", "-XDELETE", f"{REPO}/actions/runners/{runner_id}")
    except subprocess.CalledProcessError:
        return False
    return True
