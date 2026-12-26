"""Runs the plugin's shell scripts with the shell under test."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable

_wanted = os.environ.get("TEST_SH") or "sh"
SH: str = shutil.which(_wanted) or _wanted

# Seconds for what always comes, also on a machine that is very busy.
LONG = 120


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


def start_sh(script: Path, *args: str, env: dict, cwd: Path) -> subprocess.Popen:
    """Start a script in a process group of its own, to send it signals. Its two outputs come as one."""
    return subprocess.Popen(
        [SH, Path(script).as_posix(), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=cwd,
        start_new_session=os.name != "nt",
        # When the tests run in the background, a Ctrl-C is ignored, and it would be in the script too.
        preexec_fn=None if os.name == "nt" else lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )


def wait_until(ready: Callable[[], bool], what: str, limit: float = LONG) -> None:
    """Wait for something that a test needs. To wait for some time is not enough on a slow machine."""
    deadline = time.monotonic() + limit
    while not ready():
        if time.monotonic() > deadline:
            raise AssertionError(f"{what} never came")
        time.sleep(0.01)
