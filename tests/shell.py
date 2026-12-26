"""Runs the plugin's shell scripts with the shell under test."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

_wanted = os.environ.get("TEST_SH") or "sh"
SH: str = shutil.which(_wanted) or _wanted


def run_sh(
    script: Path, *args: str, env: dict | None = None, stdin: str = "", cwd: Path | None = None
) -> subprocess.CompletedProcess:
    """Run a script and return its result, with its output as text.

    `env` is the whole environment, as in `subprocess.run`. The bytes go in and come out as they are, on Windows
    too: output that is not UTF-8 is an error, and a byte that is not UTF-8 goes in as a surrogate (`"\\udcff"`).
    """
    result = subprocess.run(
        [SH, Path(script).as_posix(), *args],
        input=stdin.encode("utf-8", "surrogateescape"),
        capture_output=True,
        env=env,
        cwd=cwd,
    )
    return subprocess.CompletedProcess(
        result.args, result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")
    )
