import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from macarun import cli, github, runner
from macarun.github import Job, Run

MAC = frozenset({"self-hosted"})


class FakeGitHub:
    """One workflow run, whose jobs finish when run_job is called."""

    def __init__(
        self, *labels: frozenset[str], public: bool = False, approval: bool = True
    ):
        self.waiting = list(labels)
        self.public = public
        self.approval = approval
        self.conclusion = "success"
        self.exists = True
        self.ran = 0

    def repo(self) -> tuple[str, bool]:
        return "me/lib", self.public

    def outsiders_need_approval(self) -> bool:
        return self.approval

    def runs(self, sha: str) -> list[Run]:
        if not self.exists:
            return []
        return [
            Run(1, "queued", None)
            if self.waiting
            else Run(1, "completed", self.conclusion)
        ]

    def jobs(self, run: Run) -> list[Job]:
        return [Job("queued", labels, "macarun-1") for labels in self.waiting]

    def run_job(
        self, still_needed: Callable[[], bool], is_ours: Callable[[str], bool]
    ) -> None:
        assert still_needed()
        assert is_ours("macarun-1")
        assert not is_ours("macarun-2")
        self.ran += 1
        self.waiting.pop()


@pytest.fixture
def start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[[FakeGitHub], int]:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(
        [*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=tmp_path, check=True
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["macarun"])
    monkeypatch.setattr(runner, "POLL", 0.01)
    monkeypatch.setattr(cli, "APPEAR", 0.05)

    def start(fake: FakeGitHub) -> int:
        for name in ("repo", "outsiders_need_approval", "runs", "jobs"):
            monkeypatch.setattr(github, name, getattr(fake, name))
        monkeypatch.setattr(runner, "run_job", fake.run_job)
        return cli.main()

    return start


def test_runs_every_waiting_job(start: Callable[[FakeGitHub], int]) -> None:
    fake = FakeGitHub(MAC, MAC | {"macos"})
    assert start(fake) == 0
    assert fake.ran == 2


def test_exit_code_follows_ci(start: Callable[[FakeGitHub], int]) -> None:
    fake = FakeGitHub(MAC)
    fake.conclusion = "failure"
    assert start(fake) == 1


@pytest.mark.parametrize(
    "labels", [{"ubuntu-latest"}, {"self-hosted", "linux"}, {"macos-latest"}]
)
def test_other_jobs_are_left_alone(
    start: Callable[[FakeGitHub], int],
    monkeypatch: pytest.MonkeyPatch,
    labels: set[str],
) -> None:
    fake = FakeGitHub(frozenset(labels))
    for name in ("runs", "jobs"):
        monkeypatch.setattr(github, name, getattr(fake, name))
    assert not cli.job_waiting("sha")


def test_unpushed_commit(
    start: Callable[[FakeGitHub], int], capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGitHub()
    fake.exists = False
    assert start(fake) == 1
    assert "Is it pushed?" in capsys.readouterr().err


def test_public_repository_needs_approval_for_outsiders(
    start: Callable[[FakeGitHub], int], capsys: pytest.CaptureFixture[str]
) -> None:
    refused = FakeGitHub(MAC, public=True, approval=False)
    assert start(refused) == 1
    assert refused.ran == 0
    assert "repos/me/lib/actions/permissions" in capsys.readouterr().err

    accepted = FakeGitHub(MAC, public=True)
    assert start(accepted) == 0
    assert accepted.ran == 1
