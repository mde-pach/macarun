"""run_job with a stand-in for GitHub's runner: a run.sh script."""

import os
import select
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from conftest import IN_JOB, outside_job

from macarun import github, runner

SUCCEED = """
echo "2026-01-01 00:00:00Z: Running job: build"
echo "2026-01-01 00:00:01Z: Job build completed with result: Succeeded"
"""


class FakeGitHub:
    """Records registrations, and the job folder each runner used."""

    def __init__(self) -> None:
        self.folders: list[Path] = []
        self.deleted: list[int] = []
        self.busy = False
        self.parent = Path(runner.job_folder().name).parent

    def create_runner(self, name: str, labels: list[str]) -> tuple[int, str]:
        self.folders.append(self.parent / name)
        return 7, "config"

    def delete_runner(self, runner_id: int) -> bool:
        if not self.busy:
            self.deleted.append(runner_id)
        return not self.busy


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    if IN_JOB:
        monkeypatch.setattr(runner, "sandboxed", lambda job, *command: list(command))
        monkeypatch.setattr(runner, "job_folder", TemporaryDirectory)
    # A shell that starts pytest in the background makes it ignore Ctrl-C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    fake = FakeGitHub()
    monkeypatch.setattr(github, "create_runner", fake.create_runner)
    monkeypatch.setattr(github, "delete_runner", fake.delete_runner)
    monkeypatch.setattr(runner, "POLL", 0.05)
    return fake


def install(monkeypatch: pytest.MonkeyPatch, folder: Path, script: str) -> None:
    run = folder / "run.sh"
    run.write_text(f"#!/bin/bash\n{script}")
    run.chmod(0o755)
    monkeypatch.setattr(runner, "install", lambda: folder)


def test_runs_a_job_then_cleans_up(
    fake: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install(monkeypatch, tmp_path, SUCCEED)
    runner.run_job(lambda: True)
    assert "build: succeeded" in capsys.readouterr().out
    assert fake.deleted == [7]
    assert not fake.folders[0].exists()


@outside_job
def test_failed_job_reports_what_was_blocked(
    fake: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install(
        monkeypatch,
        tmp_path,
        """
        echo "Running job: build"
        touch /private/tmp/macarun-probe
        echo "Job build completed with result: Failed"
        """,
    )
    runner.run_job(lambda: True)
    out = capsys.readouterr().out
    assert "build: failed" in out
    assert (
        "blocked by the sandbox: touch: file-write-create /private/tmp/macarun-probe"
        in out
    )


def test_stops_waiting_when_no_job_is_left(
    fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install(monkeypatch, tmp_path, "exec sleep 60")
    runner.run_job(lambda: False)
    assert fake.deleted


def test_keeps_a_runner_that_github_says_is_busy(
    fake: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake.busy = True
    install(monkeypatch, tmp_path, f"sleep 0.5\n{SUCCEED}")
    runner.run_job(lambda: False)
    assert "build: succeeded" in capsys.readouterr().out


def test_a_runner_that_dies_early_is_an_error(
    fake: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install(monkeypatch, tmp_path, "echo no network")
    with pytest.raises(runner.RunnerError):
        runner.run_job(lambda: True)
    assert "no network" in capsys.readouterr().err
    assert fake.deleted == [7]


def test_stop_accepts_a_group_with_only_a_zombie_left() -> None:
    # The leader exits and leaves a dead child, which a living parent outside
    # the group has not collected. macOS then answers EPERM, not ESRCH.
    script = """
import os, sys
if os.fork() == 0:
    child = os.fork()
    if child == 0:
        os._exit(0)
    os.setpgid(0, 0)
    os.waitid(os.P_PID, child, os.WEXITED | os.WNOWAIT)
    print("ready", flush=True)
    sys.stdin.read()
else:
    os.close(1)
    os._exit(0)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert process.stdin and process.stdout
    assert process.stdout.readline() == b"ready\n"
    process.wait()
    with pytest.raises(PermissionError):
        os.killpg(process.pid, 0)
    runner.stop(process)
    process.stdin.close()
    process.stdout.close()


def test_ctrl_c_stops_the_job_and_its_children(
    fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    exits = select.kqueue()

    def interrupt() -> bool:
        pid = fake.folders[0] / "pid"
        if pid.exists() and pid.read_text():
            child = int(pid.read_text())
            watch = select.kevent(
                child, select.KQ_FILTER_PROC, select.KQ_EV_ADD, select.KQ_NOTE_EXIT
            )
            exits.control([watch], 0)
            os.kill(os.getpid(), signal.SIGINT)
        return True

    install(monkeypatch, tmp_path, "sleep 60 &\necho $! > pid\nwait")
    with pytest.raises(KeyboardInterrupt):
        runner.run_job(interrupt)
    assert exits.control(None, 1, 0), "the child outlived run_job"
    assert not fake.folders[0].exists()
