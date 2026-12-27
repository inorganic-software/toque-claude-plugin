"""What store-key.sh does with the API key in a terminal: with each shell that a person may have, and in the `sh` of
TEST_SH. Every home is a temporary one, and every environment is only what is here."""

from __future__ import annotations

import json
import locale
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

if os.name == "nt":
    raise unittest.SkipTest("on Windows the key goes in the environment of the user, with PowerShell")

import pty
import termios

from tests.shell import SH, run_sh, wait_until
from tests.test_skills import REFUSED, SETUP, WIDEST, blocks, fake_key, read

PLUGIN = Path(__file__).resolve().parent.parent / "plugins/toque"
SCRIPT = PLUGIN / "scripts/store-key.sh"

# Seconds for what a terminal does at once. There are many of these tests, and each one waits this long when it fails.
LIMIT = 20

KEY, NEW_KEY = fake_key("a"), fake_key("b", 700)
LINE = "[ ! -r ~/.config/toque/env ] || . ~/.config/toque/env"


def with_accents() -> str:
    """A locale of this system where a shell takes an `ñ`, as the one of a person."""
    before = locale.setlocale(locale.LC_CTYPE)
    try:
        for name in ("C.UTF-8", "en_US.UTF-8"):
            try:
                return locale.setlocale(locale.LC_CTYPE, name)
            except locale.Error:
                pass
        raise AssertionError("this system has no locale with UTF-8")
    finally:
        locale.setlocale(locale.LC_CTYPE, before)


# What opens the terminal and starts the program in it, with only the environment that it is given. macOS takes a
# terminal away from everybody when the one that opened it ends, so this one stays until the test has seen how the
# program left it. It says the number of the program and, when that ends, its code.
LEADER = """
import fcntl, json, os, signal, subprocess, sys, termios
terminal = os.open(sys.argv[1], os.O_RDWR)
fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)
# The keys that send a signal are not for this one. The program gets them, also when the tests run in the background,
# where they are ignored.
for one in (signal.SIGINT, signal.SIGQUIT):
    signal.signal(one, lambda *_: None)
env = json.loads(sys.argv[2])
program = subprocess.Popen(sys.argv[3:], stdin=terminal, stdout=terminal, stderr=terminal, env=env, cwd=env["HOME"])
print(program.pid, flush=True)
print(program.wait(), flush=True)
sys.stdin.read()
"""


class Terminal:
    """A program in a pseudo-terminal, which keeps all that it shows."""

    def __init__(self, command: list, env: dict):
        self.master, self.slave = pty.openpty()
        self.leader = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", LEADER, os.ttyname(self.slave), json.dumps(env), *command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0, start_new_session=True,
        )  # fmt: skip
        self.program = int(self.leader.stdout.readline())
        self.shown = b""
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                return
            if not data:
                return
            self.shown += data
            if b"\x1b[c" in data or b"\x1b[0c" in data:
                os.write(self.master, b"\x1b[?62c")  # fish asks what terminal it is, and waits for the answer

    def mode(self) -> tuple:
        """Whether the terminal gives whole lines, which the editor of a shell turns off, and whether it shows them."""
        if self.leader.poll() is not None:
            raise AssertionError("macOS has no answer once the leader has ended, although Linux does")
        flags = termios.tcgetattr(self.slave)[3]
        return bool(flags & termios.ICANON), bool(flags & termios.ECHO)

    def wait_for_the_shell(self):
        wait_until(lambda: not self.mode()[0], "the prompt of the shell", LIMIT)

    def wait_for_the_question(self, refused: int = 0):
        """Wait until it asks for the key, with what is typed not shown, after it refused so many."""
        wait_until(
            lambda: self.shown.count(b"Paste the API key") > refused <= len(REFUSED.findall(self.shown))
            and self.mode() == (True, False), f"the question for the key after {refused} refused", LIMIT,
        )  # fmt: skip

    def write(self, text: str):
        data = text.replace("\n", "\r").encode()  # a terminal gives a CR for the end of a line
        while data:
            data = data[os.write(self.master, data):]

    def _ends_in(self, seconds: float) -> bool:
        return bool(select.select([self.leader.stdout], [], [], seconds)[0])

    def end(self) -> tuple:
        """Wait for the end of the program. Returns its code, what it showed and the mode that it left."""
        if not self._ends_in(LIMIT):
            raise AssertionError("the program never ended")
        code, mode = int(self.leader.stdout.readline()), self.mode()
        self._close()
        return code, self.shown.decode("utf-8", "replace").replace("\r\n", "\n"), mode

    def _close(self):
        self.leader.stdin.close()  # the leader ends
        self.leader.wait(LIMIT)
        self.leader.stdout.close()
        os.close(self.slave)
        self.reader.join(LIMIT)
        os.close(self.master)

    def kill(self):
        if self.leader.poll() is None:
            if not self._ends_in(0):
                os.kill(self.program, signal.SIGKILL)
            self.leader.kill()  # and what a shell was running in the terminal gets a HUP
            self._close()


class StoreCase(unittest.TestCase):
    """The home has a space in its name, and the plugin has spaces and accents in the one of its folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-store-key-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "a home"
        self.home.mkdir()
        self.file = self.home / ".config/toque/env"
        self.script = self.tmp / "los plugins de Iñaki/toque/scripts/store-key.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, self.script)
        self.sh, path = SH, os.environ["PATH"]
        if os.environ.get("TEST_SH"):  # with the name of sh, as bash is another one with it
            self.sh = str(self.tmp / "bin/sh")
            (self.tmp / "bin").mkdir()
            (self.tmp / "bin/sh").symlink_to(SH)
            path = f"{self.tmp / 'bin'}:{path}"
        self.env = {"HOME": str(self.home), "PATH": path, "TERM": "xterm", "LANG": with_accents(),
                    "SHELL": "/bin/bash"}  # fmt: skip

    def tool(self, name: str, body: str):
        """Put a program of the test in the place of one that the script runs."""
        folder = self.tmp / "tools"
        if not folder.is_dir():
            folder.mkdir()
            self.env["PATH"] = f"{folder}:{self.env['PATH']}"
        (folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (folder / name).chmod(0o755)

    def open(self, command: list) -> Terminal:
        terminal = Terminal(command, self.env)
        self.addCleanup(terminal.kill)
        return terminal

    def assert_no_part_of_the_keys(self, text: str):
        for key in (KEY, NEW_KEY):
            parts = [key[i:i + 8] for i in range(len(key) - 7)]
            self.assertEqual([part for part in parts if part in text], [])

    def assert_file_has(self, key: str):
        self.assertFalse(self.file.is_symlink())
        self.assertEqual(read(self.file), f"export TOQUE_API_KEY={key}\n")
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def files(self) -> dict:
        """The files of the home and what is in them, but for the history. A new shell may add its own."""
        return {
            path.relative_to(self.home).as_posix(): path.read_bytes()
            for path in self.home.rglob("*")
            if path.is_file() and not re.search(r"history$|^\.(cache|local)/", path.relative_to(self.home).as_posix())
        }  # fmt: skip


class TestTheScript(StoreCase):
    """In a terminal with no shell in it, so that SHELL says which profile is the one."""

    PROFILES = (".bashrc", ".profile")

    def ask(self, *before: str) -> Terminal:
        """Start it, by the command that is given if there is one, and wait for its question."""
        terminal = self.open([*before, self.sh, str(self.script)])
        terminal.wait_for_the_question()
        return terminal

    def end(self, terminal: Terminal, code: int = 0) -> str:
        """Wait for its end. It leaves the terminal as it was, and shows nothing of a key."""
        ended, shown, mode = terminal.end()
        self.assertEqual((ended, mode), (code, (True, True)), shown)
        self.assert_no_part_of_the_keys(shown)
        return shown

    def store(self, key: str, code: int = 0, *before: str) -> str:
        terminal = self.ask(*before)
        terminal.write(key + "\n")
        return self.end(terminal, code)

    def test_it_says_what_it_did_and_what_is_next(self):
        shown = self.store(KEY)
        self.assert_file_has(KEY)
        self.assertIn(f"Stored in {self.file}", shown)
        for name in self.PROFILES:
            self.assertIn(str(self.home / name), shown)
        self.assertRegex(shown, "Claude Code in a new terminal")

    def test_what_is_around_the_key_is_taken_off(self):
        # Ctrl-V makes the terminal keep the CR, which it would take for the Enter key.
        self.store(f" \x16\r\t{KEY} \x16\r ")
        self.assert_file_has(KEY)

    def test_with_the_trace_of_the_shell_on_the_key_does_not_show(self):
        terminal = self.open([self.sh, "-x", str(self.script)])
        terminal.wait_for_the_question()
        terminal.write(KEY + "\n")
        self.end(terminal)
        self.assert_file_has(KEY)

    def test_what_is_not_a_key_changes_nothing_and_is_asked_again(self):
        self.env["LC_ALL"] = "en_US.UTF-8"  # where a bash 3.2 takes an `ñ` for a letter between the A and the Z
        key = NEW_KEY
        bad = [
            "", "   ", "toque", key[:99], key[:300] + " " + key[300:], key[:300] + "ñ" + key[300:], key + ";",
            key + "\\", f"'{key}'", f'"{key}"', f"export TOQUE_API_KEY={key}", f"$(touch run){key}",
            f"`touch run`{key}", f'sh "{self.script}"',  # the line is still in the clipboard
            KEY[:310] + key,  # no longer: macOS takes 1024 bytes in a line, and not the end of a longer one
        ]  # fmt: skip
        for before in ({}, None):  # with no key stored, and with one
            if before is None:
                self.store(KEY)
                before = self.files()
            terminal = self.ask()
            for count, typed in enumerate(bad, 1):
                terminal.write(typed + "\n")
                terminal.wait_for_the_question(refused=count)
            self.assertEqual(self.files(), before)
            terminal.write("\x03")
            self.end(terminal, 130)
            self.assertEqual(self.files(), before)
        terminal = self.ask()
        terminal.write("\n")
        terminal.wait_for_the_question(refused=1)
        terminal.write(NEW_KEY + "\n")
        self.end(terminal)
        self.assert_file_has(NEW_KEY)

    def test_however_it_ends_the_terminal_shows_what_is_typed(self):
        self.store(KEY)
        before = self.files()
        signals = ((signal.SIGHUP, 129), (signal.SIGINT, 130), (signal.SIGTERM, 143))
        for what, code in (("\x03", 130), ("\x04", 1), *signals):
            for refused in (0, 1):  # at the first question and at the second
                with self.subTest(what, refused=refused):
                    terminal = self.ask()
                    terminal.write("toque\n" * refused)
                    terminal.wait_for_the_question(refused)
                    if isinstance(what, str):
                        terminal.write(what)
                    else:
                        terminal.write(NEW_KEY[:200])
                        os.kill(terminal.program, what)
                    self.end(terminal, code)
                    self.assertEqual(self.files(), before)

    def test_a_signal_does_not_leave_it_half_done(self):
        self.tool("mv", f'kill -HUP $PPID; kill -INT $PPID; kill -TERM $PPID; exec {shutil.which("mv")} "$@"')
        self.store(KEY)
        self.assert_file_has(KEY)
        for name in self.PROFILES:
            self.assertEqual(read(self.home / name), f"\n{LINE}\n")

    def test_when_what_is_typed_cannot_be_hidden_it_asks_for_nothing(self):
        stty = shutil.which("stty")
        for refused in ("-echo", "-g"):
            with self.subTest(refused):
                self.tool("stty", f'[ "$1" != {refused} ] || exit 1\nexec {stty} "$@"')
                code, shown, _ = self.open([self.sh, str(self.script)]).end()
                self.assertEqual(code, 1)
                self.assertIn("cannot hide what is typed", shown)
                self.assertNotIn("Paste", shown)
        self.assertEqual(self.files(), {})

    @unittest.skipIf(os.geteuid() == 0, "this is root, in a home of root")
    def test_root_in_the_home_of_another_is_told_to_go_without_sudo(self):
        self.tool("id", "echo 0")
        code, shown, _ = self.open([self.sh, str(self.script)]).end()
        self.assertEqual(code, 1)
        self.assertIn("without sudo", shown)
        self.assertNotIn("Paste", shown)
        self.assertEqual(self.files(), {})
        self.tool("find", "echo it is of root")  # as in many containers, where root is the only one
        self.store(KEY)
        self.assert_file_has(KEY)

    def test_when_the_disk_is_full_the_old_key_stays(self):
        self.store(KEY)
        before = self.files()
        # No file may grow, and that is an error, as on a disk that is full.
        full = (self.sh, "-c", "trap '' XFSZ; ulimit -f 0; exec \"$@\"", "sh")
        self.assertIn(f"Could not write {self.file}", self.store(NEW_KEY, 1, *full))
        self.assertEqual(self.files(), before)

    def test_a_file_that_others_can_read_never_holds_the_key(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("old\n", encoding="utf-8")
        self.file.chmod(0o644)
        os.link(self.file, self.home / "the same file")
        self.store(KEY)
        self.assert_file_has(KEY)
        self.assertEqual(read(self.home / "the same file"), "old\n")

    def test_a_link_in_its_place_is_not_followed(self):
        self.file.parent.mkdir(parents=True)
        (self.home / "folder").mkdir()
        (self.home / "in git").write_text("old\n", encoding="utf-8")
        for target in ("in git", "folder", "nothing"):
            with self.subTest(target):
                self.file.unlink(missing_ok=True)
                self.file.symlink_to(self.home / target)
                self.store(KEY)
                self.assertEqual(set(self.files()), {".config/toque/env", "in git", *self.PROFILES})
                self.assert_file_has(KEY)
                self.assertEqual(read(self.home / "in git"), "old\n")

    def test_what_is_in_its_place_and_is_no_file_is_left_there(self):
        self.file.mkdir(parents=True)
        self.assertIn(f"Could not write {self.file}", self.store(KEY, 1))
        self.assertEqual(self.files(), {})
        shutil.rmtree(self.file.parent)
        self.file.parent.write_text("old\n", encoding="utf-8")
        self.assertIn(f"Could not write {self.file}", self.store(KEY, 1))
        self.assertEqual(self.files(), {".config/toque": b"old\n"})

    def test_a_profile_that_is_a_link_stays_one(self):
        for name in self.PROFILES:
            (self.home / f"kept{name}").write_text("export OTHER=1\n", encoding="utf-8")
            (self.home / name).symlink_to(f"kept{name}")
        self.store(KEY)
        for name in self.PROFILES:
            self.assertTrue((self.home / name).is_symlink())
            self.assertEqual(read(self.home / f"kept{name}"), f"export OTHER=1\n\n{LINE}\n")

    @unittest.skipIf(os.geteuid() == 0, "root writes in any file")
    def test_a_profile_that_cannot_be_written_is_said_with_the_line(self):
        for name in self.PROFILES:
            (self.home / name).write_text("export OTHER=1\n", encoding="utf-8")
            (self.home / name).chmod(0o444)
        shown = self.store(KEY)
        self.assert_file_has(KEY)
        for name in self.PROFILES:
            self.assertIn(f"Could not write in {self.home / name}. Add this line to it:\n{LINE}\n", shown)
            self.assertEqual(read(self.home / name), "export OTHER=1\n")

    def test_the_shell_that_ran_it_counts_with_any_of_its_names(self):
        for said, profiles in (
            ("-bash", [".bashrc", ".profile"]), ("/usr/local/bin/bash", [".bashrc", ".profile"]),  # as macOS says it
            ("-fish", [".config/fish/config.fish"]), ("login", [".bashrc", ".profile"]), ("", [".bashrc", ".profile"]),
        ):  # fmt: skip
            with self.subTest(said):
                shutil.rmtree(self.home)
                self.home.mkdir()
                self.tool("ps", f"echo '{said}'")
                self.store(KEY)
                self.assertEqual(set(self.files()) - {".config/toque/env"}, set(profiles))

    def test_fish_is_asked_without_its_configuration(self):
        self.env["SHELL"] = "/usr/bin/fish"
        self.tool("fish", """case " $* " in
  *" --no-config "*) printf '\\n%s\\n' "$HOME/another/fish" ;;
  *) : >"$HOME/its configuration ran" ;;
esac""")
        self.store(KEY)
        self.assertEqual(set(self.files()), {".config/toque/env", "another/fish/config.fish"})

    def test_with_a_shell_that_it_does_not_know_it_says_the_line(self):
        for shell in ("/bin/ksh", ""):
            with self.subTest(shell):
                self.env["SHELL"] = shell
                self.assertIn(f"add this line to the profile of your shell:\n{LINE}\n", self.store(KEY))
                self.assertEqual(set(self.files()), {".config/toque/env"})

    def test_with_no_terminal_it_asks_for_nothing(self):
        # So it is for Claude, and for what is typed after a `!`.
        for stdin in ("", KEY + "\n"):
            result = run_sh(self.script, env=self.env, stdin=stdin, cwd=self.home)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn("in a terminal of your own", result.stderr)
            self.assert_no_part_of_the_keys(result.stderr)
        (self.tmp / "key").write_text(KEY + "\n", encoding="utf-8")
        for before, after in (("", "</dev/null"), ("", "<../key"), ("cat ../key |", ""), ("", "| cat")):
            with self.subTest(before + after):  # there is a terminal, and one of the two ends is not in it
                command = f'{before} "{self.sh}" "{self.script}" {after}'
                _, shown, mode = self.open([self.sh, "-c", command]).end()
                self.assertEqual(mode, (True, True))
                self.assertIn("in a terminal of your own", shown)
                self.assertNotIn("Paste", shown)
                self.assert_no_part_of_the_keys(shown)
        self.assertEqual(self.files(), {})

    def test_a_command_of_claude_code_with_a_terminal_gets_no_question(self):
        self.env["CLAUDE_CODE_CHILD_SESSION"] = "1"
        code, shown, mode = self.open([self.sh, str(self.script)]).end()
        self.assertEqual((code, mode), (1, (True, True)))
        self.assertIn("in a terminal of your own", shown)
        self.assertRegex(shown, "tmux.* counts as Claude's")
        self.assertNotIn("Paste", shown)

    def test_a_key_as_an_argument_is_not_taken(self):
        code, shown, _ = self.open([self.sh, str(self.script), KEY]).end()
        self.assertEqual(code, 1)
        self.assertIn("revoke", shown)
        self.assert_no_part_of_the_keys(shown)
        self.assertEqual(self.files(), {})

    def test_with_no_home_it_asks_for_nothing(self):
        env = {name: value for name, value in self.env.items() if name != "HOME"}
        result = run_sh(self.script, env=env, cwd=self.home)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("HOME", result.stderr)

    def test_no_program_gets_the_key(self):
        # Not as an argument, nor in a variable: the ones of the script are exported if the person has them so.
        names = ("id", "find", "ps", "stty", "mkdir", "mktemp", "mv", "rm", "grep", "zsh")  # all that it may run
        tools, log = self.tmp / "tools", self.tmp / "log"
        tools.mkdir()
        for name in names:
            real = shutil.which(name)
            if real:
                log_it = f"printf '%s\\n' \"{name} $* $key $written in $LC_ALL\" >>'{log}'"
                (tools / name).write_text(f"#!{SH}\n{log_it}\nexec '{real}' \"$@\"\n", encoding="utf-8")
                (tools / name).chmod(0o755)
        self.env.update(PATH=str(tools), SHELL="/bin/zsh", key="mine", written="mine")
        self.store(KEY)
        self.assert_file_has(KEY)
        self.assertIn(".zshrc", self.files())
        for name in ("ps", "stty", "mkdir", "mktemp", "mv", "grep"):
            self.assertRegex(read(log), re.compile(f"^{name} ", re.M))
        self.assert_no_part_of_the_keys(read(log))
        self.assertEqual({line.rsplit(" ", 1)[1] for line in read(log).splitlines() if " in " in line}, {"C"})


class InAShell:
    """The line of the skill, pasted in the shell of a person."""

    shell: str
    options: list  # for a shell that reads no file of this machine
    profiles: list  # the files that the shells of a new terminal read
    line_of_a_profile = LINE
    history = "fc -l 1"

    def setUp(self):
        super().setUp()
        self.env["SHELL"] = "/bin/sh"  # it is the shell that ran the script that counts
        (block,) = [text for language, text in blocks(SETUP) if language == "sh" and "store-key.sh" in text]
        self.line = block.replace("${CLAUDE_PLUGIN_ROOT}", str(self.script.parent.parent))

    def start(self) -> Terminal:
        terminal = self.open([shutil.which(self.shell), *self.options])
        terminal.wait_for_the_shell()
        return terminal

    def leave(self, terminal: Terminal) -> str:
        terminal.wait_for_the_shell()
        terminal.write(f"{self.history} >.history; exit\n")
        _, shown, _ = terminal.end()
        self.assertIn("store-key.sh", read(self.home / ".history"))
        self.assert_no_part_of_the_keys(shown + read(self.home / ".history"))
        return shown

    def store(self, key: str) -> str:
        terminal = self.start()
        terminal.write(self.line)
        terminal.wait_for_the_question()
        terminal.write(key + "\n")
        return self.leave(terminal)

    def key_in_a_new_shell(self, *options: str) -> str:
        """The variable in a new shell, as a terminal opens it."""
        result = subprocess.run(
            [shutil.which(self.shell), *options, "-c", 'printf "<%s>" "$TOQUE_API_KEY"'],
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, start_new_session=True,
        )  # fmt: skip
        return re.search(r"<(.*)>", result.stdout.decode("utf-8", "replace"), re.S).group(1)

    def assert_stored(self, key: str):
        self.assert_file_has(key)
        self.assertEqual(self.key_in_a_new_shell("-i"), key)
        self.assertEqual(self.key_in_a_new_shell("-l", "-i"), key)

    def test_a_new_terminal_has_the_key(self):
        for name in self.profiles:
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).write_text("# mine", encoding="utf-8")  # with no line end
        self.store(KEY)
        for name in self.profiles:
            self.assertEqual(read(self.home / name), f"# mine\n{self.line_of_a_profile}\n")
        for name, content in self.files().items():
            if name != ".config/toque/env":
                self.assert_no_part_of_the_keys(content.decode("utf-8", "replace"))
        self.assert_stored(KEY)

    def test_with_no_profile_it_makes_one(self):
        self.store(KEY)
        there = {name for name in self.files() if "toque/env" in read(self.home / name)}
        self.assertEqual(there, set(self.profiles))
        self.assert_stored(KEY)

    def test_a_new_key_takes_the_place_of_the_old_one(self):
        self.store(KEY)
        self.store(NEW_KEY)
        self.assert_stored(NEW_KEY)
        for name in self.profiles:
            self.assertEqual(read(self.home / name).count(self.line_of_a_profile), 1)

    def test_the_short_line_of_the_usual_folder_works_and_is_not_cut(self):
        manifest = json.loads(read(PLUGIN / ".claude-plugin/plugin.json"))
        marketplace = json.loads(read(PLUGIN.parent.parent / ".claude-plugin/marketplace.json"))["name"]
        folder = f".claude/plugins/cache/{marketplace}/{manifest['name']}/VERSION"
        self.assertIn(f"`sh ~/{folder}/scripts/store-key.sh`", read(SETUP))
        folder = folder.replace("VERSION", manifest["version"])
        shutil.copytree(self.script.parent, self.home / folder / "scripts")
        self.line = f"sh ~/{folder}/scripts/store-key.sh\n"
        self.assertLessEqual(len(self.line.rstrip()), WIDEST)
        self.store(KEY)
        self.assert_stored(KEY)

    def test_the_line_is_whole_when_the_shell_was_busy(self):
        # As when it is pasted before the first prompt. macOS keeps some 1,000 characters, and the line has 100.
        terminal = self.start()
        terminal.write("sleep 1\n")
        wait_until(lambda: terminal.mode()[0], "the command that takes some time", LIMIT)
        terminal.write(self.line)
        terminal.wait_for_the_question()
        terminal.write(KEY + "\n")
        self.leave(terminal)
        self.assert_stored(KEY)

    def test_a_ctrl_z_or_a_ctrl_backslash_does_not_stop_it(self):
        # After `fg`, bash and zsh give back a terminal that shows what is typed, and the key would be on the screen.
        terminal = self.start()
        terminal.write(self.line)
        terminal.wait_for_the_question()
        terminal.write("\x1a")
        terminal.write("\x1c")
        terminal.write(KEY + "\n")
        self.leave(terminal)
        self.assert_stored(KEY)

    def test_after_a_ctrl_c_the_shell_is_as_it_was(self):
        terminal = self.start()
        terminal.write(self.line)
        terminal.wait_for_the_question()
        terminal.write(KEY[:200] + "\x03")
        terminal.wait_for_the_shell()
        terminal.write("stty -a >mode\n")
        self.leave(terminal)
        self.assertRegex(read(self.home / "mode"), r"[\s;]echo[\s;]")
        self.assertFalse(self.file.exists())


@unittest.skipUnless(shutil.which("bash"), "bash is not here")
class TestInBash(InAShell, StoreCase):
    shell = "bash"
    options = ["--norc", "--noprofile", "-i"]
    profiles = [".bashrc", ".profile"]

    def test_the_login_file_that_bash_reads_is_the_one(self):
        # A new .bash_profile would hide the .profile of the person.
        for there, used in (
            ([".bash_profile", ".profile"], ".bash_profile"),
            ([".bash_login", ".profile"], ".bash_login"),
            ([".profile"], ".profile"),
        ):
            with self.subTest(there):
                shutil.rmtree(self.home)
                self.home.mkdir()
                for name in there:
                    (self.home / name).write_text("# mine\n", encoding="utf-8")
                self.store(KEY)
                self.assertEqual(set(self.files()), {".config/toque/env", ".bashrc", *there})
                self.assertEqual([name for name in there if LINE in read(self.home / name)], [used])
                self.assert_stored(KEY)

    def test_the_line_in_a_profile_is_right_in_sh(self):
        # A desktop reads .profile with sh, which stops at a file that `.` does not find.
        self.store(KEY)
        command = [self.sh, "-ec", '. "$HOME/.profile"; printf "<%s>" "$TOQUE_API_KEY"']
        for expected in (f"<{KEY}>", "<>"):
            result = subprocess.run(command, env=self.env, capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))
            self.file.unlink(missing_ok=True)


@unittest.skipUnless(shutil.which("zsh"), "zsh is not here")
class TestInZsh(InAShell, StoreCase):
    shell = "zsh"
    options = ["-f", "-i"]
    profiles = [".zshrc"]

    def test_the_folder_of_its_profile_can_be_another(self):
        folder = self.home / "una carpeta ñ"
        for exported in (True, False):
            with self.subTest(exported=exported):
                shutil.rmtree(self.home)
                folder.mkdir(parents=True)
                self.env.pop("ZDOTDIR", None)
                if exported:
                    self.env["ZDOTDIR"] = str(folder)
                else:  # and with a word of its own, which is no folder
                    (self.home / ".zshenv").write_text(f"ZDOTDIR=~/'{folder.name}'\necho hello\n", encoding="utf-8")
                self.store(KEY)
                there = {name for name in self.files() if "toque/env" in read(self.home / name)}
                self.assertEqual(there, {f"{folder.name}/.zshrc"})
                self.assert_stored(KEY)


@unittest.skipUnless(shutil.which("fish"), "fish is not here")
class TestInFish(InAShell, StoreCase):
    shell = "fish"
    options = ["-i"]
    profiles = [".config/fish/config.fish"]
    line_of_a_profile = LINE.replace("|| .", "|| source")
    history = "history"

    def setUp(self):
        super().setUp()
        # Without these, it reads the manuals of the system in the background, and writes here after the test has ended.
        for folder in (".cache", ".local/share"):
            (self.home / folder / "fish/generated_completions").mkdir(parents=True)

    def test_the_folder_of_its_profile_can_be_another(self):
        self.env["XDG_CONFIG_HOME"] = str(self.home / "una carpeta ñ")
        self.store(KEY)
        there = {name for name in self.files() if "toque/env" in read(self.home / name)}
        self.assertEqual(there, {"una carpeta ñ/fish/config.fish"})
        self.assert_stored(KEY)


class TestTheHooks(unittest.TestCase):
    def test_they_have_nothing_against_the_line(self):
        (block,) = [text for language, text in blocks(SETUP) if language == "sh" and "store-key.sh" in text]
        event = {"tool_name": "Bash", "tool_input": {"command": block.strip()}}
        for name in ("confirm-send.sh", "lock-lists.sh"):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "toque-campaigns").mkdir()
                env = {"PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": folder}
                result = run_sh(PLUGIN / "hooks" / name, env=env, stdin=json.dumps(event), cwd=Path(folder))
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
