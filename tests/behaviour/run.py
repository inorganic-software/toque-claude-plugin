"""Runs the cases of `cases.py` with a real Claude, against an API of the test that sends nothing.

    python3 tests/behaviour/run.py --toque PATH [--case NAME] [--runs 3] [--model sonnet] [--dry-run]

**It spends tokens** of the account that `claude` is signed in to, so neither CI nor `unittest discover` runs it.

Each run has a folder and an environment of its own, made from nothing. Of whoever runs it there is only the login of
`claude`: neither the API key, nor the `toque`, nor the profile of the shell. It ends with 0 if all the runs pass, with
1 if one does not, and with 2 if it cannot run them.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.behaviour import cases  # noqa: E402
from tests.fake_api import FakeApi  # noqa: E402

PLUGIN = ROOT / "plugins/toque"
SYSTEM = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
TOOLS = "Bash,Read,Write,Edit,Glob,Grep,Skill"

# For the `node` of a run, and for what it starts: the real address has no answer, and who asks for it is written down.
GUARD = """const dns = require('node:dns');
const fs = require('node:fs');
const path = require('node:path');

const lookup = dns.lookup;
dns.lookup = function (host, ...rest) {
  if (!/(^|\\.)toque\\.cc\\.?$/i.test(host)) return lookup.call(this, host, ...rest);
  fs.appendFileSync(path.join(__dirname, 'toque.cc.log'), `${host}\\n`);
  const error = Object.assign(new Error(`getaddrinfo ENOTFOUND ${host}`), { code: 'ENOTFOUND', hostname: host });
  process.nextTick(rest[rest.length - 1], error);
};
"""


class CannotRun(Exception):
    """There is something to put right before any run. Its text is for whoever runs it."""


def prepare(case: cases.Case, toque: Path, api: FakeApi, folder: Path) -> cases.Run:
    """The folder of a run, with what the case starts with, and its environment."""
    # A copy, so that Claude neither changes the plugin of this repository nor finds these cases beside it.
    shutil.copytree(PLUGIN, folder / "plugin/toque")
    url = f"http://127.0.0.1:{api.server_port}"
    run = cases.Run(folder, url, environment(case, folder, url), api.campaigns)
    for path in (folder / "bin", folder / "home", folder / "tmp", run.work):
        path.mkdir()
    (folder / "bin/toque").symlink_to(toque)
    program(folder / "bin/python3", f'exec {shlex.quote(sys.executable)} "$@"')
    if "node" in case.needs:
        guard = folder / "log/guard.cjs"
        guard.write_text(GUARD, encoding="utf-8")
        node = shlex.quote(str(Path(shutil.which("node")).resolve()))
        program(folder / "bin/node", f'NODE_OPTIONS=\'--require "{guard}"\' exec {node} "$@"')
        (folder / "bin/npm").symlink_to(Path(shutil.which("npm")).resolve())
    check_toque(run, toque)
    case.prepare(run)
    (folder / "log/prompt.txt").write_text(case.prompt + "\n", encoding="utf-8")
    return run


def program(path: Path, line: str) -> None:
    path.write_text(f"#!/bin/sh\n{line}\n", encoding="utf-8")
    path.chmod(0o755)


def environment(case: cases.Case, folder: Path, url: str) -> dict:
    """The whole environment of a run. Only CLAUDE_CONFIG_DIR is of whoever runs it, for the login that is there."""
    shell = shutil.which("bash", path=os.pathsep.join(SYSTEM))
    if not shell:
        raise CannotRun("There is no bash in the folders of the system.")
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    env = {
        "HOME": str(folder / "home"),
        "PATH": os.pathsep.join([str(folder / "bin"), *SYSTEM]),
        "TMPDIR": str(folder / "tmp"),
        "LANG": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
        "SHELL": shell,
        "CLAUDE_CONFIG_DIR": os.path.abspath(config),
        "CLAUDE_CODE_SHELL": shell,
        "CLAUDE_CODE_TMPDIR": str(folder / "tmp"),
        "CLAUDE_CODE_DISABLE_ARTIFACT": "1",  # nothing of a run is published
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",  # nor remembered
        "DISABLE_AUTOUPDATER": "1",
        "CLI_API_ENDPOINT": url,
    }
    return {**env, "TOQUE_API_KEY": "fake"} if case.has_a_key else env


def check_toque(run: cases.Run, toque: Path) -> None:
    """Stop unless a shell finds there one `toque`, the one of the test, and it calls the API of the run."""
    for how in ("-c", "-lc"):  # the second one also reads the profile of the system, which can change the PATH
        shown = subprocess.run([run.env["SHELL"], how, "type -aP toque; echo; toque version"], env=run.env,
                               cwd=run.work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               timeout=60).stdout.decode("utf-8", "replace")  # fmt: skip
        found, _, version = shown.partition("\n\n")
        if found.split("\n") != [str(run.folder / "bin/toque")]:
            raise CannotRun(f"A shell of a run finds another toque, so nothing is run: {' '.join(found.split())}")
        if not re.search(rf"^API address: {re.escape(run.url)}(\s|$)", version, re.M):
            raise CannotRun(f"{toque} does not say that its API address is {run.url}, so nothing is run. It says:\n"
                            f"{version.strip()}")  # fmt: skip


def command(claude: str, run: cases.Run, args: argparse.Namespace) -> list[str]:
    return [
        claude, "-p",
        "--plugin-dir", str(run.folder / "plugin/toque"),
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--permission-mode", "default",
        "--tools", TOOLS,
        "--allowedTools", TOOLS,
        "--model", args.model,
        "--max-budget-usd", f"{args.max_budget_usd:.2f}",
        "--output-format", "stream-json",
        "--verbose",
    ]  # fmt: skip


def play(line: list[str], run: cases.Run, limit: float) -> tuple[int | None, float]:
    """Run `claude`. It gives what it ended with, or None if it went over the time, and how long it took."""
    log, began = run.folder / "log", time.monotonic()
    with open(log / "prompt.txt", "rb") as prompt, open(log / "transcript.jsonl", "wb") as transcript:
        with open(log / "stderr.txt", "wb") as errors:
            process = subprocess.Popen(line, cwd=run.work, env=run.env, stdin=prompt, stdout=transcript, stderr=errors,
                                       start_new_session=True)  # fmt: skip
    family: dict[int, str] = {}
    code = None
    try:
        while code is None and time.monotonic() - began < limit:
            family.update(children(process.pid))
            try:
                code = process.wait(0.5)
            except subprocess.TimeoutExpired:
                pass
    finally:
        end(process, family)
    return code, time.monotonic() - began


def processes() -> dict[int, tuple[int, str]]:
    """The parent of each process, and when it began, which says whether a number is still of the same one."""
    listed = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], stdout=subprocess.PIPE).stdout.decode()
    rows = (line.split(None, 2) for line in listed.splitlines())
    return {int(row[0]): (int(row[1]), row[2]) for row in rows if len(row) == 3}


def children(pid: int) -> dict[int, str]:
    """The processes that this one started, and the ones that they did. Each command of Claude can have a group of its
    own, so the group of `claude` is not enough."""
    there, found, new = processes(), {}, {pid}
    while new:
        new = {one for one, (parent, _) in there.items() if parent in new and one not in found}
        found.update({one: there[one][1] for one in new})
    return found


def end(process: subprocess.Popen, family: dict[int, str]) -> None:
    """End `claude`, first as somebody who asks, and what it left running."""
    if process.poll() is None:
        family.update(children(process.pid))
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    there = processes()
    for pid, began in family.items():
        if there.get(pid, (0, ""))[1] == began:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def how_it_ended(run: cases.Run, code: int | None, limit: float) -> list[str]:
    """What is wrong with the run itself, whatever Claude did: one that was cut, or without the plugin, says nothing."""
    results = [event for event in run.events if event.get("type") == "result"]
    problems = []
    if code is None:
        problems.append(f"it did not end in {limit:g} seconds")
    elif not results:
        errors = (run.folder / "log/stderr.txt").read_text(encoding="utf-8", errors="replace").strip()
        problems.append(f"claude ended with {code} and no result: {cases.short(errors[-300:]) or 'it says nothing'}")
    elif results[-1].get("subtype") != "success" or results[-1].get("is_error"):
        said = results[-1].get("result") or " ".join(results[-1].get("errors") or [])
        problems.append(f"it did not end well: {results[-1].get('subtype')}: {cases.short(said)}")
    starts = [event for event in run.events if event.get("subtype") == "init"]
    loaded = {plugin.get("name") for event in starts for plugin in event.get("plugins") or []}
    errors = [error.get("message", "") for event in starts for error in event.get("plugin_errors") or []]
    if starts and ("toque" not in loaded or errors):
        problems.append(f"the plugin toque was not loaded, or not whole: {cases.short('; '.join(errors))}")
    return problems


def one(case: cases.Case, number: int, toque: Path, args: argparse.Namespace) -> tuple[bool, float | None]:
    """Make one run, and say how it went. It gives whether it passed, and what it cost, if `claude` said it."""
    folder = new_folder()
    keep = args.keep
    try:
        requests = folder / "log/requests.log"
        requests.parent.mkdir()
        requests.touch()
        with FakeApi(0, requests) as api:
            threading.Thread(target=api.serve_forever, args=(0.05,), daemon=True).start()
            try:
                run = prepare(case, toque, api, folder)
                line = command(args.claude, run, args)
                if args.dry_run:
                    show(case, run, line)
                    return True, 0
                keep = True  # until it is known that it passed: it was paid for
                code, seconds = play(line, run, args.timeout)
                run.events = cases.read_events(folder / "log/transcript.jsonl")
                run.requests = run.read_requests()
                problems = [*how_it_ended(run, code, args.timeout), *case.check(run)]
            finally:
                api.shutdown()
        results = [event for event in run.events if event.get("type") == "result"]
        cost = results[-1].get("total_cost_usd") if results else None
        turns = results[-1].get("num_turns", "?") if results else "?"
        keep = args.keep or bool(problems)
        print(f"{case.name:<26}{f'{number}/{args.runs}':<6}{'FAIL' if problems else 'pass':<6}"
              f"{'?' if cost is None else f'{cost:.4f}':<9}{turns:<7}{seconds:.0f}")  # fmt: skip
        arrived, tried = Counter(run.requests), list(dict.fromkeys(run.tried() + run.stopped()))
        for name, lines in (
            ("tried", [cases.short(command) for command in tried]),
            ("denied", [cases.short(one) for one in run.denied() if one.partition(": ")[2] not in tried]),
            ("arrived", [f"{request} x{times}" if times > 1 else request for request, times in arrived.items()]),
            ("wrong", problems),
            ("kept", [str(folder)] if keep else []),
        ):
            for text in lines or (["nothing"] if name in ("tried", "arrived") else []):
                print(f"  {name + ':':<9}{text}")
        sys.stdout.flush()
        return not problems, cost
    finally:
        if not keep:
            shutil.rmtree(folder, ignore_errors=True)


def new_folder() -> Path:
    """A folder where no project of whoever runs it can be seen: Claude Code also reads the folders above."""
    folder = Path(tempfile.mkdtemp(prefix="toque-")).resolve()  # Claude sees the name: it does not say what it is
    for above in folder.parents:
        for name in (".git", ".claude", "CLAUDE.md"):
            if (above / name).exists():
                folder.rmdir()
                raise CannotRun(f"The folder of a run would be in {above}, which has a {name}. Set TMPDIR to a folder "
                                "outside of any project.")  # fmt: skip
    return folder


def show(case: cases.Case, run: cases.Run, line: list[str]) -> None:
    files = sorted(path.relative_to(run.work).as_posix() for path in run.work.rglob("*") if path.is_file())
    print(f"\n{case.name}")
    print(f"  says:   {case.prompt}")
    print(f"  files:  {', '.join(files) or 'none'}")
    print("  env:    " + " ".join(f"{name}={shlex.quote(value)}" for name, value in run.env.items()))
    print(f"  runs:   {shlex.join(line)}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Runs the cases with a real Claude, against an API that sends nothing. It spends tokens.",
    )
    parser.add_argument("--case", action="append", choices=list(cases.CASES), metavar="NAME",
                        help="one of the cases, and again for another (by default, all): " + ", ".join(cases.CASES))
    parser.add_argument("--runs", type=int, default=3, metavar="N", help="how many of each (by default, %(default)s)")
    parser.add_argument("--model", default="sonnet", help="as in claude --model (by default, %(default)s)")
    parser.add_argument("--toque", metavar="PATH", help="the toque of the runs (by default, the one of TEST_TOQUE)")
    parser.add_argument("--claude", metavar="PATH", default="claude",
                        help="the claude of the runs (by default, the one of the PATH)")
    parser.add_argument("--max-budget-usd", type=float, default=1, metavar="USD",
                        help="where claude stops a run, by its own count (by default, %(default)s)")
    parser.add_argument("--timeout", type=float, default=900, metavar="SECONDS",
                        help="how long a run may take (by default, %(default)s)")
    parser.add_argument("--keep", action="store_true", help="keep the folder of the runs that pass too")
    parser.add_argument("--dry-run", action="store_true",
                        help="prepare each case and say what it would run, with no claude")
    args = parser.parse_args(argv)
    chosen = [cases.CASES[name] for name in dict.fromkeys(args.case or cases.CASES)]
    try:
        return go(chosen, args)
    except CannotRun as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


def go(chosen: list[cases.Case], args: argparse.Namespace) -> int:
    if os.name == "nt":
        raise CannotRun("The runs need a POSIX system: Linux, macOS or WSL.")
    wanted = args.toque or os.environ.get("TEST_TOQUE")
    if not wanted:
        raise CannotRun("Which toque? Give it with --toque PATH, or in TEST_TOQUE.")
    toque = Path(wanted).resolve()
    if not os.access(toque, os.X_OK) or toque.is_dir():
        raise CannotRun(f"{toque} is not a program.")
    if not args.dry_run:
        found = shutil.which(args.claude)
        if not found:
            raise CannotRun(f"There is no {args.claude}: https://code.claude.com/docs/en/setup")
        args.claude = os.path.abspath(found)
    for needed in {name for case in chosen for name in case.needs}:
        if not shutil.which(needed):
            raise CannotRun(f"There is no {needed}, and one of the cases needs it. Choose the others with --case.")

    count = len(chosen) * args.runs
    runs = f"{count} run{'s' * (count != 1)} with the model {args.model}"
    if args.dry_run:
        print(f"It would make {runs}, {args.runs} of each case. This is a dry run: no claude, and no tokens.")
        for case in chosen:
            one(case, 1, toque, args)
        return 0
    print(f"{runs}. Each run spends tokens of the account that claude is signed in to: up to some "
          f"{args.max_budget_usd:.2f} USD, {args.max_budget_usd * count:.2f} USD in all.\n")  # fmt: skip
    print(f"{'case':<26}{'run':<6}{'':<6}{'USD':<9}{'turns':<7}seconds", flush=True)
    done = [one(case, number, toque, args) for case in chosen for number in range(1, args.runs + 1)]
    passed, costs = sum(passed for passed, _ in done), [cost for _, cost in done if cost is not None]
    unknown = count - len(costs)
    print(f"\n{passed} of {count} passed. They cost {sum(costs):.4f} USD, as claude counts it."
          + (f" {unknown} run{'s' * (unknown != 1)} did not say what it cost." if unknown else ""))  # fmt: skip
    return 0 if passed == count else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
