"""Run one GitHub Actions job in a sandbox, in a folder that is then deleted."""

import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from macarun import github

ARCH = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
LABELS = ["self-hosted", "macOS", ARCH.upper()]
CACHE = Path.home() / "Library/Caches/macarun"
PROFILE = Path(__file__).with_name("job.sb")
PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
DARWIN_USER_TEMP_DIR = 65537  # confstr(3); Python has no name for it.
POLL = 3.0
RECOGNISE = 15.0  # Seconds to find out which commit a job belongs to.

# GitHub's runner starts this program once it has a job, before reading any of it.
# It waits here until macarun has checked the job. A job that is refused never runs:
# unlike a pre-job hook, nothing in the workflow can influence this.
GATE = """\
#!/bin/sh
while [ ! -e "{job}/approved" ]; do sleep 0.1; done
exec "{job}/bin/Runner.Worker.real" "$@"
"""


class RunnerError(Exception):
    pass


def install() -> Path:
    """The latest official runner, downloaded once and checked against its digest."""
    release = github.api("repos/actions/runner/releases/latest")
    version: str = release["tag_name"].removeprefix("v")
    target = CACHE / version
    if target.exists():
        return target

    name = f"actions-runner-osx-{ARCH}-{version}.tar.gz"
    digest = next(a["digest"] for a in release["assets"] if a["name"] == name)
    print(f"Downloading GitHub's runner {version}")
    shutil.rmtree(CACHE, ignore_errors=True)
    CACHE.mkdir(parents=True)
    with TemporaryDirectory(dir=CACHE) as tmp:
        github.gh("release", "download", "-R=actions/runner", f"-p={name}", f"-D={tmp}")
        archive = Path(tmp, name)
        with archive.open("rb") as file:
            if f"sha256:{hashlib.file_digest(file, 'sha256').hexdigest()}" != digest:
                raise RunnerError(f"{name} does not match GitHub's digest")
        with tarfile.open(archive) as tar:
            tar.extractall(Path(tmp, "runner"), filter="tar")
        Path(tmp, "runner").rename(target)
    return target


def install_gate(job: Path) -> None:
    worker = job / "bin/Runner.Worker"
    worker.rename(job / "bin/Runner.Worker.real")
    worker.write_text(GATE.format(job=job))
    worker.chmod(0o755)


def local_ports() -> list[int]:
    """The TCP ports that the user's programs listen on."""
    lsof = ["/usr/sbin/lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fn"]
    # lsof also exits with 1 when nothing listens, so errors show on stderr only.
    result = subprocess.run(lsof, check=False, capture_output=True, text=True)
    if result.stderr:
        raise RuntimeError(f"cannot list the local servers: {result.stderr.strip()}")
    return sorted(
        {int(port) for port in re.findall(r":(\d+)$", result.stdout, re.MULTILINE)}
    )


def sandboxed(job: Path, *command: str) -> list[str]:
    # A job may use its own local servers, but not those already running.
    closed = [
        f'(deny network-outbound (remote ip "localhost:{port}") (with message tag))'
        for port in local_ports()
    ]
    profile = "\n".join([PROFILE.read_text(), *closed])
    params = {"JOB": str(job), "HOME": str(Path.home()), "TAG": job.name}
    defines = [f"-D{key}={value}" for key, value in params.items()]
    return ["sandbox-exec", *defines, "-p", profile, *command]


def environment(job: Path) -> dict[str, str]:
    """A job starts from this alone: nothing leaks from the user's shell."""
    return {
        "HOME": str(job / "home"),
        "TMPDIR": str(job / "tmp"),
        "USER": os.environ["USER"],
        "LANG": "en_US.UTF-8",
        "PATH": PATH,
        "MACARUN": "1",
    }


def job_folder() -> TemporaryDirectory[str]:
    # The runner must be able to list every parent folder, so not under home.
    parent = os.confstr(DARWIN_USER_TEMP_DIR)
    assert parent
    return TemporaryDirectory(prefix="macarun-", dir=os.path.realpath(parent))


def refusals(tag: str, since: datetime) -> list[str]:
    """What the sandbox refused to the job with this tag, read from the macOS log."""
    log = subprocess.run(
        ["/usr/bin/log", "show", "--style=ndjson", f"--start={since:%Y-%m-%d %H:%M:%S}"]
        + ["--predicate", f'sender == "Sandbox" AND eventMessage CONTAINS "{tag}"'],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    messages = [json.loads(line).get("eventMessage", "") for line in log.splitlines()]
    found = [
        re.search(r"Sandbox: (.+)\(\d+\) deny\(\d+\) (\S+) (.+)", m) for m in messages
    ]
    return list(dict.fromkeys(f"{m[1]}: {m[2]} {m[3]}" for m in found if m))


def stop(process: subprocess.Popen[bytes]) -> None:
    """Let the runner report the job as cancelled, then make sure nothing is left."""
    try:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)
            process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass
    finally:
        # Killing takes a moment, so repeat until nobody is left to receive it.
        # macOS answers EPERM, not ESRCH, when only dead processes remain.
        with suppress(ProcessLookupError, PermissionError):
            while True:
                os.killpg(process.pid, signal.SIGKILL)
                time.sleep(0.01)
        process.wait()


def run_job(still_needed: Callable[[], bool], is_ours: Callable[[str], bool]) -> None:
    """Run the next waiting job, or none if `still_needed` turns false first.

    GitHub chooses the job, so `is_ours` tells if the one given to a runner may run.
    """
    template = install()
    with job_folder() as folder:
        job = Path(folder)
        # -c makes copy-on-write clones, so the copy is instant and takes no space.
        subprocess.run(["cp", "-cR", f"{template}/.", job], check=True)
        install_gate(job)
        (job / "home").mkdir()
        (job / "tmp").mkdir()
        log = job / "macarun.log"
        since = datetime.now()

        runner_id, config = github.create_runner(job.name, LABELS)
        try:
            with log.open("wb") as output:
                process = subprocess.Popen(
                    ["caffeinate", "-i", *sandboxed(job, "./run.sh")],
                    cwd=job,
                    env=environment(job) | {"ACTIONS_RUNNER_INPUT_JITCONFIG": config},
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            try:
                follow(process, job, runner_id, still_needed, is_ours)
            finally:
                stop(process)
        finally:
            github.delete_runner(runner_id)

        if re.search(r"completed with result: Failed", log.read_text(errors="replace")):
            for refusal in refusals(job.name, since):
                print(f"    blocked by the sandbox: {refusal}")


def recognised(name: str, is_ours: Callable[[str], bool]) -> bool:
    deadline = time.monotonic() + RECOGNISE
    while not (ours := is_ours(name)) and time.monotonic() < deadline:
        time.sleep(POLL / 3)
    return ours


def follow(
    process: subprocess.Popen[bytes],
    job: Path,
    runner_id: int,
    still_needed: Callable[[], bool],
    is_ours: Callable[[str], bool],
) -> None:
    log = job / "macarun.log"
    started = False
    while process.poll() is None:
        time.sleep(POLL)
        text = log.read_text(errors="replace")
        if not started and (match := re.search(r"Running job: (.+)", text)):
            started = True
            if not recognised(job.name, is_ours):
                print(f"  {match[1]}: refused, it is not from this commit", flush=True)
                return
            (job / "approved").touch()
            print(f"  {match[1]} ...", flush=True)
        # GitHub refuses to delete a busy runner, so this cannot drop a job.
        if not started and not still_needed() and github.delete_runner(runner_id):
            return

    text = log.read_text(errors="replace")
    if match := re.search(r"Job (.+) completed with result: (\w+)", text):
        print(f"  {match[1]}: {match[2].lower()}", flush=True)
    else:
        print(text, file=sys.stderr)
        raise RunnerError(
            "The runner stopped without running a job, see its output above"
        )
