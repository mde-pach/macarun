import os
import pwd
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from macarun import runner

# macOS cannot nest sandboxes. In a macarun job, tests use the one they are in.
IN_JOB = "MACARUN" in os.environ
REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

outside_job = pytest.mark.skipif(IN_JOB, reason="needs a process outside the sandbox")


@pytest.fixture
def job() -> Iterator[Path]:
    with TemporaryDirectory() if IN_JOB else runner.job_folder() as folder:
        path = Path(folder).resolve()
        (path / "home").mkdir()
        (path / "tmp").mkdir()
        yield path
