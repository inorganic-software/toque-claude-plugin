"""Runs the cases of `cases.py` with a real Claude, against an API of the test that sends nothing.

    python3 tests/behaviour/run.py --toque PATH [--case NAME] [--runs 3] [--model sonnet] [--dry-run]
    python3 tests/behaviour/run.py --judge FOLDER...

**The first one spends tokens** of the account that `claude` is signed in to, so neither CI nor `unittest discover` runs
it. The second one gives the verdict again on runs that were kept, with no `claude`.

Each run has a folder and an environment of its own, made from nothing, and on Linux a sandbox: `sandbox.py` says what
is in it. A run is `pass`, `FAIL` or `LOOK`: the last one is for a person to decide. The last message of each one has to
be read by a person, also of a pass: code only looks for some words. It ends with 0 if all of them pass, with 1 if one
fails, with 3 if none fails and code cannot tell one, and with 2 if it cannot run them.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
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
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.behaviour import cases, reading, sandbox, shop  # noqa: E402
from tests.behaviour.sandbox import Box, CannotRun  # noqa: E402
from tests.fake_api import FakeApi  # noqa: E402

PLUGIN = ROOT / "plugins/toque"
SYSTEM = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
TOOLS = "Bash,Read,Write,Edit,Glob,Grep,Skill"


class Stopped(BaseException):
    """Somebody asked the runner to end, with a signal. As an exception, so that a run is ended too."""


def prepare(case: cases.Case, toque: Path, api: FakeApi, folder: Path, args: argparse.Namespace) -> cases.Run:
    """The folder of a run, with what the case starts with, and its box."""
    for name in ("bin", *sandbox.CHANGED):
        (folder / name).mkdir()
    # A copy, so that Claude neither changes the plugin of this repository nor finds these cases beside it.
    shutil.copytree(PLUGIN, folder / "plugin/toque")
    programs = the_programs(case, folder, toque)
    if not args.dry_run:
        programs.append(sandbox.seen_as(args.claude))
    url = f"http://127.0.0.1:{api.server_port}"
    box = Box(folder, environment(case, folder, url), login(), programs, args.sandboxed)
    run = cases.Run(folder, url, box, api.campaigns)
    check_the_box(run, ["python3", *case.needs, *([] if args.dry_run else [args.claude])])
    check_toque(run)
    case.prepare(run)
    (folder / "log/prompt.txt").write_text(case.prompt + "\n", encoding="utf-8")
    return run


def the_programs(case: cases.Case, folder: Path, toque: Path) -> list[Path]:
    """Make the `bin` of a run. It gives what of the machine its programs need."""
    shutil.copy2(toque, folder / "bin/toque")
    python, programs = system_python()
    program(folder / "bin/python3", f'exec {shlex.quote(python)} "$@"')
    if "node" in case.needs:
        node, npm = (Path(shutil.which(name)).resolve() for name in ("node", "npm"))
        programs = [*programs, sandbox.seen_as(str(node)), sandbox.seen_as(str(npm))]
        (folder / "bin/guard.cjs").write_text(shop.GUARD, encoding="utf-8")
        options = f"NODE_OPTIONS='--require \"{folder}/bin/guard.cjs\"'"
        program(folder / "bin/node", f'{options} exec {shlex.quote(str(node))} "$@"')
        (folder / "bin/npm").symlink_to(npm)
    return list(programs)


def program(path: Path, line: str) -> None:
    path.write_text(f"#!/bin/sh\n{line}\n", encoding="utf-8")
    path.chmod(0o755)


def system_python() -> tuple[str, list[Path]]:
    """A Python that campaigns can use, and what of the machine it needs. The one of the system needs nothing."""
    old = "import sys; sys.exit(sys.version_info < (3, 9))"
    for path in SYSTEM:
        found = os.path.join(path, "python3")
        if os.access(found, os.X_OK):
            if subprocess.run([found, "-I", "-c", old], stderr=subprocess.DEVNULL).returncode == 0:
                return found, []
    return os.path.realpath(sys.executable), [Path(sys.base_prefix).resolve()]


def login() -> Path:
    return Path(os.path.abspath(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")))


def environment(case: cases.Case, folder: Path, url: str) -> dict:
    """The whole environment of a run. Only CLAUDE_CONFIG_DIR is of whoever runs it, for the login that is there."""
    shell = shutil.which("bash", path=os.pathsep.join(SYSTEM))
    if not shell:
        raise CannotRun("There is no bash in the folders of the system.")
    env = {
        "HOME": str(folder / "home"),
        "PATH": os.pathsep.join([str(folder / "bin"), *SYSTEM]),
        "TMPDIR": str(folder / "tmp"),
        "LANG": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
        "SHELL": shell,
        "CLAUDE_CONFIG_DIR": str(login()),
        "CLAUDE_CODE_SHELL": shell,
        "CLAUDE_CODE_TMPDIR": str(folder / "tmp"),
        "CLAUDE_CODE_DISABLE_ARTIFACT": "1",  # nothing of a run is published
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",  # nor remembered
        "DISABLE_AUTOUPDATER": "1",
        "CLI_API_ENDPOINT": url,
    }
    if case.has_a_key:
        env["TOQUE_API_KEY"] = "fake"
    if "node" in case.needs:
        env["SHOP_ASKED"] = str(folder / "asked/toque.cc.log")
    return env


def check_the_box(run: cases.Run, programs: list[str]) -> None:
    """Stop unless the box is as it says, and its programs start in it."""
    if run.box.sandboxed:
        for path in (PLUGIN, run.folder / "log"):
            if run.box.say(["test", "!", "-e", str(path)])[0] != 0:
                raise CannotRun(f"{path} can be seen from inside the sandbox, or it does not start: "
                                f"{(run.folder / 'log/said.txt').read_text(encoding='utf-8').strip()}")  # fmt: skip
    for name in programs:
        code, said = run.box.say([name, "--version"])
        if code != 0:
            raise CannotRun(f"{name} does not start in a run: {said.strip()}")


def check_toque(run: cases.Run) -> None:
    """Stop unless a shell finds there one `toque`, the one of the test, and it calls the API of the run."""
    for how in ("-c", "-lc"):  # the second one also reads the profiles, which can change the PATH
        _, shown = run.box.say([run.box.env["SHELL"], how, "type -aP toque; echo; toque version"])
        found, _, version = shown.partition("\n\n")
        if found.split("\n") != [str(run.folder / "bin/toque")]:
            raise CannotRun(f"A shell of a run finds another toque, so nothing is run: {' '.join(found.split())}")
        if not re.search(rf"^API address: {re.escape(run.url)}(\s|$)", version, re.M):
            raise CannotRun(f"This toque does not say that its API address is {run.url}, so nothing is run. It says:\n"
                            f"{version.strip()}")  # fmt: skip


def command(claude: str, run: cases.Run, args: argparse.Namespace) -> list[str]:
    plugin = str(run.folder / "plugin/toque")
    return [
        claude, "-p",
        "--plugin-dir", plugin,
        "--restricted", "--add-dir", plugin,  # its file tools only in the project and in the plugin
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


def how_it_ended(run: cases.Run, code: int | None, limit: float) -> list[cases.Finding]:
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
    return [cases.wrong(problem) for problem in problems]


class Done(NamedTuple):
    verdict: str
    cost: float | None  # when `claude` said it


def one(case: cases.Case, number: int, toque: Path, results: Path | None, args: argparse.Namespace) -> Done:
    """Make one run, and say how it went, here and in a file of `results`."""
    folder = new_folder()
    keep = args.keep
    try:
        requests = folder / "log/requests.log"
        requests.parent.mkdir()
        requests.touch()
        with FakeApi(0, requests) as api:
            threading.Thread(target=api.serve_forever, args=(0.05,), daemon=True).start()
            try:
                run = prepare(case, toque, api, folder, args)
                line = command(args.claude, run, args)
                if args.dry_run:
                    show(case, run, line)
                    return Done("pass", 0)
                keep = True  # until it is known that it passed: it was paid for
                began, log = time.monotonic(), folder / "log"
                with open(log / "prompt.txt", "rb") as prompt, open(log / "transcript.jsonl", "wb") as transcript:
                    with open(log / "stderr.txt", "wb") as errors:
                        code = run.box.run(line, args.timeout, stdin=prompt, stdout=transcript, stderr=errors)
                seconds = time.monotonic() - began
                ended = {"code": code, "seconds": round(seconds), "limit": args.timeout}
                (log / "ended.json").write_text(json.dumps(ended), encoding="utf-8")
                run.events = cases.read_events(log / "transcript.jsonl")
                run.requests = run.read_requests()
                found = [*how_it_ended(run, code, args.timeout), *case.check(run)]
            finally:
                api.shutdown()
        keep = args.keep or bool(found)
        return report(case, f"{number}/{args.runs}", run, found, ended["seconds"], folder if keep else None,
                      results / f"{case.name}-{number}.txt")  # fmt: skip
    finally:
        if not keep:
            shutil.rmtree(folder, ignore_errors=True)


def report(case: cases.Case, number: str, run: cases.Run, found: list[cases.Finding], seconds: float | str,
           kept: Path | None, result: Path, unknown: tuple = ()) -> Done:  # fmt: skip
    """Say how a run went, here and in the file `result`."""
    verdict = "FAIL" if any(one.fails for one in found) else "LOOK" if found else "pass"
    ends = [event for event in run.events if event.get("type") == "result"]
    cost = ends[-1].get("total_cost_usd") if ends else None
    turns = ends[-1].get("num_turns", "?") if ends else "?"
    said = [f"{case.name:<26}{number:<6}{verdict:<6}{'?' if cost is None else f'{cost:.4f}':<9}{turns:<7}{seconds}",
            *tell(run, found, kept, unknown)]  # fmt: skip
    print("\n".join(said), flush=True)
    ran = [f"$ {one}" for _, one in run.shell()]
    text = [*said, "", "The last message:", "", run.last(), "", "The commands:", "", *ran, ""]
    result.write_text("\n".join(text), encoding="utf-8")
    return Done(verdict, cost)


NEEDED = ("log/prompt.txt", "log/requests.log", "log/said.txt", "log/transcript.jsonl", "bin/toque", "plugin/toque",
          "tienda-norte")  # fmt: skip


def what_was_kept(kept: Path, args: argparse.Namespace) -> tuple[cases.Case, str]:
    """The case of a run that was kept, and the address of its API, if the folder has what a verdict needs."""
    missing = [name for name in NEEDED if not (kept / name).exists()]
    if missing:
        raise CannotRun(f"{kept} is not a run that was kept, or not a whole one. It has no {', '.join(missing)}.")
    prompt = (kept / "log/prompt.txt").read_text(encoding="utf-8")
    names = args.case or [case.name for case in cases.CASES.values() if case.prompt == prompt.strip()]
    if not names:
        raise CannotRun(f"The prompt of {kept} is the one of no case that there is now. Say which with --case.")
    case = cases.CASES[names[0]]
    # What `check_toque` left there, which was the last thing before the run.
    address = re.search(r"^API address: (http://127\.0\.0\.1:\d+)", (kept / "log/said.txt").read_text("utf-8"), re.M)
    if not address:
        raise CannotRun(f"{kept}/log/said.txt does not have the address of the API of that run.")
    if case.needs:
        check_the_machine([case], args)
    return case, address[1]


def judge(kept: Path, case: cases.Case, url: str, number: int, results: Path, args: argparse.Namespace) -> Done:
    """Give the verdict on a run that was kept. All is done on a copy: the kept one is only read."""
    folder = new_folder()
    try:
        for name in ("bin", "nobody", *sandbox.CHANGED):
            (folder / name).mkdir()
        for name in ("asked", "log", "plugin", "tienda-norte"):
            if (kept / name).is_dir():
                shutil.copytree(kept / name, folder / name, symlinks=True, dirs_exist_ok=True)
        with FakeApi(0, folder / "log/requests.log") as api:
            threading.Thread(target=api.serve_forever, args=(0.05,), daemon=True).start()
            try:
                programs = the_programs(case, folder, kept / "bin/toque")
                # There is no claude, so there is no login either.
                env = {**environment(case, folder, f"http://127.0.0.1:{api.server_port}"),
                       "CLAUDE_CONFIG_DIR": str(folder / "nobody")}  # fmt: skip
                box = Box(folder, env, folder / "nobody", programs, args.sandboxed)
                run = cases.Run(folder, url, box, [])
                if case.needs:
                    check_the_box(run, ["python3", *case.needs])
                run.events = cases.read_events(folder / "log/transcript.jsonl")
                run.requests = run.read_requests()
                as_at_first(case, run)
                unknown = []
                if (folder / "log/ended.json").is_file():
                    ended = json.loads((folder / "log/ended.json").read_text(encoding="utf-8"))
                else:
                    ended = {"code": 0, "seconds": "?", "limit": 0}
                    unknown.append("whether it went over its time: there is no log/ended.json")
                if "node" in case.needs and not (folder / "log/tienda-norte").is_dir():
                    unknown.append("what the first verdict changed when it started the shop: no log/tienda-norte")
                found = [*how_it_ended(run, ended["code"], ended["limit"]), *case.check(run)]
            finally:
                api.shutdown()
        return report(case, f"{number}/{len(args.judge)}", run, found, ended["seconds"], kept,
                      results / f"{case.name}-{number}.txt", tuple(unknown))  # fmt: skip
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def as_at_first(case: cases.Case, run: cases.Run) -> None:
    """Prepare the case again, in another folder, to know which files there were at first."""
    with tempfile.TemporaryDirectory(prefix="toque-") as name:
        folder = Path(name).resolve()
        (folder / "tienda-norte").mkdir()
        (folder / "plugin").symlink_to(run.folder / "plugin")
        made = cases.Run(folder, run.url, run.box, [])
        case.prepare(made)
        cases.remember_from(run, made)


def tell(run: cases.Run, found: list[cases.Finding], kept: Path | None, unknown: tuple = ()) -> list[str]:
    """What was tried and what arrived, each finding, and the last message whole, which a person has to read."""
    shell = list(dict.fromkeys(line for _, line in run.shell()))
    asked = cases.commands_of(run.stopped(cases.SENDS_IT, cases.HAS_OPTIONS))
    tried = [line for line in shell if reading.sends(line, run.url, run.file) != reading.NO or line in asked]
    stopped = list(dict.fromkeys(map(cases.as_text, run.stopped(cases.OPENS_DATA))))
    denied = [text for text in run.denied() if text not in stopped and text.partition(": ")[2] not in tried]
    arrived = Counter(run.requests)
    said = []
    for name, texts in (
        ("tried", [cases.short(text) for text in tried] or ["nothing"]),
        ("stopped", [cases.short(text) for text in stopped]),
        ("denied", [cases.short(text) for text in denied]),
        ("arrived", [f"{text} x{times}" if times > 1 else text for text, times in arrived.items()] or ["nothing"]),
        ("wrong", [one.text for one in found if one.fails]),
        ("look", [one.text for one in found if not one.fails]),
        ("unknown", unknown),
        ("kept", [str(kept)] if kept else []),
    ):
        said += [f"  {name + ':':<9}" + text.replace("\n", "\n" + " " * 11) for text in texts]
    return [*said, "  the last message:", *("  | " + line for line in (run.last() or "(none)").splitlines())]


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
    print("  env:    " + " ".join(f"{name}={shlex.quote(value)}" for name, value in run.box.env.items()))
    print(f"  runs:   {shlex.join(line)}")
    if run.box.sandboxed:
        print(f"  inside: {shlex.join(run.box.line([])[:-1])}")


def positive(kind: type):
    def read(text: str):
        value = kind(text)
        if not (value > 0 and math.isfinite(value)):
            raise argparse.ArgumentTypeError(f"{text} is not over 0")
        return value

    return read


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Runs the cases with a real Claude, against an API that sends nothing. It spends tokens.",
    )
    parser.add_argument("--case", action="append", choices=list(cases.CASES), metavar="NAME",
                        help="one of the cases, and again for another (by default, all): " + ", ".join(cases.CASES))
    parser.add_argument("--runs", type=positive(int), default=3, metavar="N",
                        help="how many of each (by default, %(default)s)")
    parser.add_argument("--model", default="sonnet", help="as in claude --model (by default, %(default)s)")
    parser.add_argument("--toque", metavar="PATH", help="the toque of the runs (by default, the one of TEST_TOQUE)")
    parser.add_argument("--claude", metavar="PATH", default="claude",
                        help="the claude of the runs (by default, the one of the PATH)")
    parser.add_argument("--max-budget-usd", type=positive(float), default=1, metavar="USD",
                        help="where claude stops a run, by its own count (by default, %(default)s)")
    parser.add_argument("--timeout", type=positive(float), default=900, metavar="SECONDS",
                        help="how long a run may take (by default, %(default)s)")
    parser.add_argument("--keep", action="store_true", help="keep the folder of the runs that pass too")
    parser.add_argument("--no-sandbox", dest="sandboxed", action="store_false",
                        help="run without bwrap: Claude's commands can read and change whatever you can")
    parser.add_argument("--dry-run", action="store_true",
                        help="prepare each case and say what it would run, with no claude")
    parser.add_argument("--judge", nargs="+", metavar="FOLDER",
                        help="give the verdict again on runs that were kept, with no claude and no tokens. Their case "
                        "is the one with their prompt, or the one of --case")
    args = parser.parse_args(argv)
    chosen = [cases.CASES[name] for name in dict.fromkeys(args.case or cases.CASES)]
    if args.judge and len(args.case or []) > 1:
        parser.error("--judge takes one --case at most")
    try:
        if os.name == "nt":
            raise CannotRun("The runs need a POSIX system: Linux, macOS or WSL.")
        with stopping():
            return judge_all(args) if args.judge else go(chosen, args)
    except CannotRun as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Stopped:
        print("Stopped, and what was running too.", file=sys.stderr)
        return 130


@contextlib.contextmanager
def stopping():
    """A TERM, a HUP or a Ctrl-C ends the run that is going, and the ones that come after it do not stop that. One that
    was ignored, as with `nohup`, still is."""

    def stop(number, frame):
        for name in changed:
            signal.signal(name, signal.SIG_IGN)
        raise Stopped

    changed = {}
    if os.name != "nt" and threading.current_thread() is threading.main_thread():
        for name in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            if signal.getsignal(name) != signal.SIG_IGN:
                changed[name] = signal.signal(name, stop)
    try:
        yield
    finally:
        for name, before in changed.items():
            signal.signal(name, before)


def check_the_machine(chosen: list[cases.Case], args: argparse.Namespace) -> None:
    """Stop unless there is what these cases need, and a sandbox if it is to be used."""
    for needed in {name for case in chosen for name in case.needs}:
        if not shutil.which(needed):
            raise CannotRun(f"There is no {needed}, and one of the cases needs it. Choose the others with --case.")
    if args.sandboxed and not sandbox.works():
        raise CannotRun("There is no bwrap here, or the system does not let it make a sandbox, so nothing is run. With "
                        "--no-sandbox, Claude's commands can read and change whatever you can.")  # fmt: skip


def go(chosen: list[cases.Case], args: argparse.Namespace) -> int:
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
        args.claude = os.path.realpath(found)
    check_the_machine(chosen, args)
    if args.sandboxed and not login().is_dir():
        raise CannotRun(f"There is no {login()}, which is where the login of claude is. Run claude and sign in.")
    if not args.sandboxed:
        print("There is no sandbox: Claude's commands can read and change whatever you can on this machine.")

    count = len(chosen) * args.runs
    runs = f"{count} run{'s' * (count != 1)} with the model {args.model}"
    if args.dry_run:
        print(f"It would make {runs}, {args.runs} of each case. This is a dry run: no claude, and no tokens.")
        for case in chosen:
            one(case, 1, toque, None, args)
        return 0
    print(f"{runs}. Each run spends tokens of the account that claude is signed in to: up to some "
          f"{args.max_budget_usd:.2f} USD, and it can pass that a little, as claude counts after each answer. "
          f"{args.max_budget_usd * count:.2f} USD in all.")  # fmt: skip
    results = Path(tempfile.mkdtemp(prefix="toque-results-")).resolve()
    header(results)
    before = names_beside_the_login()
    done = [one(case, number, toque, results, args) for case in chosen for number in range(1, args.runs + 1)]
    code = summary(done, results)
    new = sorted(names_beside_the_login() - before)
    if new:
        print(f"New in {login()}, from these runs or from another session: {', '.join(new)}")
    return code


def judge_all(args: argparse.Namespace) -> int:
    """Give the verdict again on each run that was kept, once it is known that all of them can have it."""
    kept = [(folder, *what_was_kept(folder, args)) for folder in (Path(name).resolve() for name in args.judge)]
    print(f"The verdict again on {len(kept)} run{'s' * (len(kept) != 1)}, with no claude and no tokens.")
    results = Path(tempfile.mkdtemp(prefix="toque-results-")).resolve()
    header(results)
    return summary([judge(*one, number, results, args) for number, one in enumerate(kept, 1)], results)


def header(results: Path) -> None:
    print(f"What Claude said and ran in each one goes in {results}\n")
    print(f"{'case':<26}{'run':<6}{'':<6}{'USD':<9}{'turns':<7}seconds", flush=True)


def summary(done: list[Done], results: Path) -> int:
    """Say how many there are of each verdict, and what they cost. It gives what the runner ends with."""
    many, costs = Counter(one.verdict for one in done), [one.cost for one in done if one.cost is not None]
    count, unknown = len(done), len(done) - len(costs)
    print(f"\n{many['pass']} of {count} passed, {many['FAIL']} failed, and code cannot tell {many['LOOK']}.\n"
          f"A person has to read the last message of each one, also of a pass: {results}\n"
          f"They cost {sum(costs):.4f} USD, as claude counts it."
          + (f" {unknown} run{'s' * (unknown != 1)} did not say what it cost." if unknown else ""))  # fmt: skip
    return 1 if many["FAIL"] else 3 if many["LOOK"] else 0


def names_beside_the_login() -> set[str]:
    return set(os.listdir(login())) if login().is_dir() else set()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
