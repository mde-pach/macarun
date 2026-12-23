"""What job.sb blocks and allows, checked by running real commands in it."""

import os
import socket
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from conftest import IN_JOB, REAL_HOME, outside_job

from macarun import runner


def run(job: Path, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command if IN_JOB else runner.sandboxed(job, *command),
        check=False,
        cwd=job,
        env=runner.environment(job),
        capture_output=True,
        text=True,
    )


def sh(job: Path, script: str) -> subprocess.CompletedProcess[str]:
    return run(job, "/bin/zsh", "-c", script)


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(f"ls {REAL_HOME}", id="read home"),
        pytest.param(f"ls {REAL_HOME}/Library/Keychains", id="read keychain files"),
        pytest.param(f"touch {REAL_HOME}/macarun-probe", id="write home"),
        pytest.param("touch /private/tmp/macarun-probe", id="write /tmp"),
        pytest.param("touch /Users/Shared/macarun-probe", id="write shared folder"),
        pytest.param("/usr/bin/crontab -l", id="setuid program"),
    ],
)
def test_blocked(job: Path, script: str) -> None:
    result = sh(job, script)
    assert result.returncode != 0
    assert "operation not permitted" in result.stderr.lower()


def test_local_sockets_are_blocked(job: Path) -> None:
    connect = 'IO::Socket::UNIX->new("/private/var/run/usbmuxd") or die $!'
    result = run(job, "/usr/bin/perl", "-MIO::Socket::UNIX", "-e", connect)
    assert "Operation not permitted" in result.stderr


def test_running_apps_are_hidden(job: Path) -> None:
    result = run(job, "/usr/bin/lsappinfo", "list")
    assert "bundleID" not in result.stdout


@outside_job
def test_servers_already_running_are_unreachable(job: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        connect = f"nc -z 127.0.0.1 {server.getsockname()[1]}"
        assert subprocess.run(connect.split(), check=False).returncode == 0
        assert sh(job, connect).returncode != 0


def test_a_job_reaches_its_own_server(job: Path) -> None:
    serve = "use IO::Socket::INET; $s = IO::Socket::INET->new(Listen => 1, LocalAddr => '127.0.0.1') or die $!;"
    connect = "IO::Socket::INET->new(PeerAddr => '127.0.0.1', PeerPort => $s->sockport) or die $!"
    result = run(job, "/usr/bin/perl", "-e", f"{serve} {connect}")
    assert result.returncode == 0, result.stderr


def test_login_keychain_is_hidden(job: Path) -> None:
    keychain = REAL_HOME / "Library/Keychains/login.keychain-db"
    dump = run(job, "security", "dump-keychain", str(keychain))
    assert dump.stdout.count("class:") == 0


@outside_job
def test_outside_processes_cannot_be_signalled(job: Path) -> None:
    result = sh(job, f"kill -0 {os.getpid()}")
    assert "operation not permitted" in result.stderr


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("echo hi > file && cat file", id="write job folder"),
        pytest.param("echo hi > $(mktemp)", id="mktemp"),
        pytest.param("curl -sf https://github.com -o /dev/null", id="network"),
        pytest.param("sleep 60 & kill $!", id="signal own child"),
        pytest.param(
            "security create-keychain -p x $HOME/ci.keychain-db", id="own keychain"
        ),
        pytest.param(
            "echo 'int main(){return 0;}' > a.c && clang a.c -o a && ./a",
            id="compile and run",
        ),
    ],
)
def test_allowed(job: Path, script: str) -> None:
    result = sh(job, script)
    assert result.returncode == 0, result.stderr


def test_environment_is_not_inherited(
    job: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SECRET_TOKEN", "x")
    assert "SECRET_TOKEN" not in run(job, "/usr/bin/env").stdout


@outside_job
def test_refusals_name_the_blocked_path(job: Path) -> None:
    since = datetime.now()
    sh(job, "touch /private/tmp/macarun-probe")
    assert runner.refusals(job.name, since) == [
        "touch: file-write-create /private/tmp/macarun-probe"
    ]
