"""What a run can see and touch, and how it ends.

On Linux the programs of a run go inside `bwrap`: the system is read-only, and of the rest of the machine there is only
the folder of the run and the programs that it needs. Of whoever runs it there is the folder of the login of `claude`,
with everything else in it hidden. The network stays, for Claude's own service and for the API of the test. When the
runner ends, however it ends, nothing of the run is left.

Without `bwrap` a run is only an environment: its commands can read and change whatever the user can.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

# What Claude Code's documentation says that the login is. All the rest of that folder is hidden.
LOGIN = ".credentials.json"
LOCK = ".oauth_refresh.lock"  # and what follows: whoever renews the login looks there for another who does

# The folders of the root that are the system. The others are there, and empty.
SYSTEM = {"bin", "etc", "lib", "lib32", "lib64", "libx32", "nix", "sbin", "sys", "usr"}

# The folders of a run that its programs change, and the ones that they only read. `log` is in neither.
CHANGED, READ = ("asked", "home", "tienda-norte", "tmp"), ("bin", "plugin")


class CannotRun(Exception):
    """There is something to put right before any run. Its text is for whoever runs it."""


def works() -> bool:
    """Whether there is a `bwrap` here that the system lets make a sandbox."""
    program = shutil.which("bwrap")
    if not program:
        return False
    line = [program, *_system(), "--unshare-pid", "--die-with-parent", "true"]
    return subprocess.run(line, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _system() -> list[str]:
    line = []
    for entry in sorted(os.scandir("/"), key=lambda entry: entry.name):
        if entry.is_symlink():
            line += ["--symlink", os.readlink(entry.path), entry.path]
        elif entry.name in SYSTEM:
            line += ["--ro-bind", entry.path, entry.path]
        elif entry.is_dir() and entry.name not in ("dev", "proc"):
            line += ["--dir", entry.path]
    line += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    if Path("/usr/local").is_dir() and not Path("/usr/local").is_symlink():
        line += ["--tmpfs", "/usr/local"]
    # What finds the names of the network, and the certificates, where the system has them out of /etc.
    names = os.path.realpath("/etc/resolv.conf")
    for path in dict.fromkeys(["/run/systemd/resolve", names, "/var/lib/ca-certificates"]):
        if path.startswith(("/run/", "/var/")):
            line += ["--ro-bind-try", path, path]
    return line


class Box:
    """Where the programs of a run are started. `programs` are the files and folders of the machine that they need."""

    def __init__(self, folder: Path, env: dict, login: Path, programs: list[Path], sandboxed: bool):
        self.folder, self.env, self.login, self.sandboxed = folder, env, login, sandboxed
        self.programs = programs

    def line(self, args: list[str]) -> list[str]:
        """The command that starts a program in the box."""
        if not self.sandboxed:
            return args
        alone = ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent"]
        line = [shutil.which("bwrap"), *_system(), *alone]
        for path in self.programs:
            line += ["--ro-bind", str(path), str(path)]
        for name in CHANGED:
            line += ["--bind", str(self.folder / name), str(self.folder / name)]
        for name in READ:
            line += ["--ro-bind", str(self.folder / name), str(self.folder / name)]
        return [*line, *self._login(), "--chdir", str(self.folder / "tienda-norte"), "--", *args]

    def _login(self) -> list[str]:
        """The folder of the login, to write in: a login that is renewed is saved there, and in another place the person
        would be left without theirs. What was in it is hidden by its name, and never read."""
        line = ["--bind", str(self.login), str(self.login)]
        hidden = self.folder / "hidden"
        hidden.mkdir(exist_ok=True)
        for number, entry in enumerate(sorted(os.scandir(self.login), key=lambda entry: entry.name)):
            # A link leads to another hidden place, or to nothing.
            if entry.name == LOGIN or entry.name.startswith(LOCK) or entry.is_symlink():
                continue
            if entry.is_dir():
                line += ["--tmpfs", entry.path]
            else:
                empty = hidden / f"{number}"
                empty.write_text("{}\n" if entry.name.endswith(".json") else "", encoding="utf-8")
                line += ["--bind", str(empty), entry.path]
        return line

    def start(self, args: list[str], more: dict | None = None, **files) -> subprocess.Popen:
        files = {"stdin": subprocess.DEVNULL, **files}
        return subprocess.Popen(self.line(args), cwd=self.folder / "tienda-norte", env={**self.env, **(more or {})},
                                start_new_session=True, **files)  # fmt: skip

    def run(self, args: list[str], limit: float, more: dict | None = None, **files) -> int | None:
        """Run a program to its end. It gives what it ended with, or None if it went over the time."""
        process, family, code = self.start(args, more, **files), {}, None
        deadline = time.monotonic() + limit
        try:
            while code is None and time.monotonic() < deadline:
                family.update(children(process.pid))
                try:
                    code = process.wait(0.5)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            self.end(process, family)
        return code

    def say(self, args: list[str], limit: float = 60) -> tuple[int | None, str]:
        """What a program ends with, and what it says."""
        path = self.folder / "log/said.txt"
        with open(path, "wb") as said:
            code = self.run(args, limit, stdout=said, stderr=subprocess.STDOUT)
        return code, path.read_text(encoding="utf-8", errors="replace")

    def end(self, process: subprocess.Popen, family: dict[int, str]) -> None:
        """End a program, first as somebody who asks, and all that it started. When it returns, they are gone."""
        if process.poll() is None:
            family.update(children(process.pid))
            # A TERM that ends bwrap ends the others with no time for anything, so there it is for them.
            for pid in family if self.sandboxed else [process.pid]:
                _signal(pid, signal.SIGTERM)
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            there = _processes()
            left = [pid for pid, began in family.items() if there.get(pid, (0, ""))[1] == began]
            if not left:
                break
            for pid in left:
                _signal(pid, signal.SIGKILL)
            time.sleep(0.05)


def _signal(pid: int, number: int) -> None:
    try:
        os.kill(pid, number)
    except OSError:
        pass


def _processes() -> dict[int, tuple[int, str]]:
    """The parent of each process, and when it began, which says whether a number is still of the same one. One that
    ended and that nobody has asked for is not there."""
    # On macOS and BSD, what follows a `=` is all of it a title: one `-o` for each column.
    columns = [word for column in ("pid=", "ppid=", "stat=", "lstart=") for word in ("-o", column)]
    listed = subprocess.run(["ps", "-A", *columns], stdout=subprocess.PIPE).stdout.decode()
    rows = (line.split(None, 3) for line in listed.splitlines())
    return {int(row[0]): (int(row[1]), row[3]) for row in rows if len(row) == 4 and not row[2].startswith("Z")}


def children(pid: int) -> dict[int, str]:
    """The processes that this one started, and the ones that they did. Each command of Claude can have a group of its
    own, so the group of `claude` is not enough."""
    there, found, new = _processes(), {}, {pid}
    while new:
        new = {one for one, (parent, _) in there.items() if parent in new and one not in found}
        found.update({one: there[one][1] for one in new})
    return found


def seen_as(name: str) -> Path:
    """What has to be seen from inside of a program of the machine: its file or, of one of npm, its package."""
    file = Path(name).resolve()
    if "node_modules" not in file.parts:
        return file
    parts = len(file.parts) - file.parts[::-1].index("node_modules")
    return Path(*file.parts[:parts + (2 if file.parts[parts].startswith("@") else 1)])
