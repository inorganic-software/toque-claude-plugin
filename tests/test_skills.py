"""The form of the skills, and the lines of `setup` that store the API key, run in a terminal as people paste them."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from tests.shell import LONG, wait_until

if os.name != "nt":
    import fcntl
    import pty
    import termios

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"
SKILLS = PLUGINS / "toque/skills"
SETUP = SKILLS / "setup/SKILL.md"

# Claude Code shows two spaces before each line, and in a terminal of 80 columns it breaks what does not fit.
WIDEST = 76


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def skills() -> list:
    found = sorted(SKILLS.glob("*/SKILL.md"))
    if not found:
        raise AssertionError("there are no skills")
    return found


def frontmatter(path: Path) -> dict:
    lines = read(path).split("\n---\n", 1)[0].splitlines()
    return dict(line.split(": ", 1) for line in lines[1:])


def blocks(path: Path) -> list:
    """The code blocks of a file, each as its language and its text."""
    return re.findall(r"^```(\w*)\n(.*?)^```$", read(path), re.M | re.S)


def lines_that_store_the_key(language: str) -> str:
    found = [text for lang, text in blocks(SETUP) if lang == language and "TOQUE_API_KEY" in text and "Paste" in text]
    if len(found) != 1:
        raise AssertionError(f"setup has {len(found)} blocks of {language} that store the key, and it must have one")
    return found[0]


class TestEverySkill(unittest.TestCase):
    def test_the_name_is_the_folder(self):
        for skill in skills():
            with self.subTest(skill.parent.name):
                self.assertEqual(frontmatter(skill)["name"], skill.parent.name)

    def test_the_description_says_when_to_use_it(self):
        for skill in skills():
            with self.subTest(skill.parent.name):
                description = frontmatter(skill)["description"]
                self.assertTrue(description.startswith("Use when"), description)
                self.assertLessEqual(len(description), 1024)

    def test_it_is_short(self):
        for skill in skills():
            with self.subTest(skill.parent.name):
                self.assertLessEqual(len(read(skill).splitlines()), 200)

    def test_what_it_links_is_there_and_what_is_there_is_linked(self):
        for skill in skills():
            with self.subTest(skill.parent.name):
                linked = set(re.findall(r"\]\((reference/[^)#]+\.md)", read(skill)))
                there = {path.relative_to(skill.parent).as_posix() for path in skill.parent.glob("reference/*.md")}
                self.assertEqual(linked, there)

    def test_claude_code_changes_nothing_of_it(self):
        # It puts what is typed after the skill's name in the place of `$1`, and runs what follows `!` and a backtick.
        for skill in skills():
            with self.subTest(skill.parent.name):
                self.assertNotRegex(read(skill), r"\$\d|\$ARGUMENTS|(^|\s)!`|```!")

    def test_no_local_paths(self):
        for path in PLUGINS.rglob("*"):
            if path.is_file():
                with self.subTest(path.relative_to(PLUGINS).as_posix()):
                    self.assertNotRegex(path.read_bytes(), rb"/home/|/Users/")


class TestSetup(unittest.TestCase):
    def test_it_has_the_addresses(self):
        text = read(SETUP)
        for address in (
            "https://toque.cc/auth/signup",
            "https://toque.cc/dashboard/billing",
            "https://toque.cc/dashboard/apikeys",
            "https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/CLI-TERMS.txt",
        ):
            self.assertIn(address, text)

    def test_the_terms_come_before_the_installer(self):
        text = read(SETUP)
        self.assertLess(text.index("CLI-TERMS.txt"), text.index('sh "${CLAUDE_PLUGIN_ROOT}/scripts/install-cli.sh"'))

    def test_what_it_quotes_of_the_installer_is_what_it_says(self):
        text, installer = read(SETUP), read(PLUGINS / "toque/scripts/install-cli.sh")
        for quoted in ("to your PATH", "comes first", "published without checksums", "does not match", "curl is needed",
                       "no binary for", "There is no toque for"):  # fmt: skip
            self.assertRegex(text, f"- [^:]*`[^`]*{quoted}")
            self.assertIn(quoted, installer)

    def test_it_asks_only_whether_the_key_is_set(self):
        self.assertIn('[ -n "$TOQUE_API_KEY" ]', read(SETUP))
        shows = r"printenv|\benv$|\becho [^|]*\$\{?TOQUE_API_KEY|\bcat\b|Get-ChildItem Env"
        for _, text in blocks(SETUP):
            self.assertNotRegex(text, re.compile(shows, re.M))

    def test_it_may_run_nothing_that_sends(self):
        rules = re.findall(r"\w+(?:\([^)]*\))?", frontmatter(SETUP)["allowed-tools"])
        self.assertTrue(rules)
        for rule in rules:
            self.assertRegex(rule, r"^\w+\(.+\)$", "a tool with no pattern may run anything")
            for command in (
                "toque sms send --template m.txt --csv r.csv",
                "toque sms single --to 600000001 --message hi",
                "sh scripts/send-campaign.sh toque-campaigns/x",
                "curl --data @b.json https://api.toque.cc/v1/toque/sms/single",
            ):
                self.assertFalse(fnmatch.fnmatchcase(command, rule.split("(", 1)[1][:-1]), f"{rule} runs {command}")

    def test_the_lines_to_paste_are_not_broken_by_a_narrow_terminal(self):
        for language in ("sh", "powershell"):
            text = lines_that_store_the_key(language)
            self.assertNotIn("\t", text, "a terminal takes a tab as a question")
            for line in text.splitlines():
                self.assertLessEqual(len(line), WIDEST, line)


def fake_key(letter: str, size: int = 650) -> str:
    return "".join(f"{letter}{n}._-" for n in range(1000, 1100))[:size]


class Terminal:
    """A shell in a pseudo-terminal, which keeps all that it shows."""

    def __init__(self, command: list, env: dict):
        self.master, self.slave = pty.openpty()
        self.process = subprocess.Popen(
            command, stdin=self.slave, stdout=self.slave, stderr=self.slave, env=env, cwd=env["HOME"],
            start_new_session=True, preexec_fn=self._take_the_terminal,
        )  # fmt: skip
        self.shown = b""
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    @staticmethod
    def _take_the_terminal():
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        # When the tests run in the background, a Ctrl-C is ignored, and it would be in the shell too.
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    def _read(self):
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                return
            if not data:
                return
            self.shown += data

    def _mode(self) -> tuple:
        """Whether the terminal gives whole lines, which the editor of a shell turns off, and whether it shows them."""
        flags = termios.tcgetattr(self.slave)[3]
        return bool(flags & termios.ICANON), bool(flags & termios.ECHO)

    def wait_for_the_shell(self):
        wait_until(lambda: not self._mode()[0], "the prompt of the shell")

    def wait_for_the_question(self):
        wait_until(lambda: self._mode() == (True, False), "the question for the key, with what is typed not shown")

    def write(self, text: str):
        data = text.encode()
        while data:
            data = data[os.write(self.master, data):]

    def close(self) -> str:
        self.write("fc -l 1 >.history; exit\n")  # the history, in bash and in zsh
        self.process.wait(LONG)
        self._end()
        return self.shown.decode("utf-8", "replace")

    def _end(self):
        os.close(self.slave)
        self.reader.join(LONG)
        os.close(self.master)

    def kill(self):
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(LONG)
            self._end()


class StoreTheKey:
    """What must be true in each shell. The home has a space in its name, and the environment is only what is here."""

    shell: str
    no_files: list  # the options for a shell that reads no file of this machine
    profiles: list  # the files that the shells of a new terminal read

    KEY = fake_key("a")
    NEW_KEY = fake_key("b", 700)
    LINE = "[ ! -r ~/.config/toque/env ] || . ~/.config/toque/env\n"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-skills-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "a home"
        self.home.mkdir()
        self.file = self.home / ".config/toque/env"
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "TERM": "xterm"}
        self.lines = lines_that_store_the_key("sh")

    def open(self) -> Terminal:
        terminal = Terminal([shutil.which(self.shell), *self.no_files], self.env)
        self.addCleanup(terminal.kill)
        return terminal

    def store(self, *keys: str) -> str:
        """Paste the lines, all at once, and then the key; and so for each key. Returns what the terminal showed."""
        terminal = self.open()
        for key in keys:
            terminal.wait_for_the_shell()
            terminal.write(self.lines)
            terminal.wait_for_the_question()
            terminal.write(key + "\n")
        terminal.wait_for_the_shell()
        shown = terminal.close()
        self.assert_no_part_of(self.KEY, shown)
        self.assert_no_part_of(self.NEW_KEY, shown)
        return shown

    def assert_no_part_of(self, key: str, text: str):
        parts = [key[i:i + 8] for i in range(len(key) - 7)]
        self.assertEqual([part for part in parts if part in text], [])

    def key_in_a_new_shell(self, *options: str) -> str:
        """The variable in a new shell, as a terminal opens it."""
        result = subprocess.run(
            [shutil.which(self.shell), *options, "-c", 'printf "<%s>" "$TOQUE_API_KEY"'],
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, start_new_session=True,
        )  # fmt: skip
        return re.search(r"<(.*)>", result.stdout.decode("utf-8", "replace"), re.S).group(1)

    def assert_stored(self, key: str):
        self.assertFalse(self.file.is_symlink())
        self.assertEqual(self.file.read_text(encoding="utf-8"), f"export TOQUE_API_KEY={key}\n")
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.key_in_a_new_shell("-i"), key)
        self.assertEqual(self.key_in_a_new_shell("-l", "-i"), key)

    def files(self) -> dict:
        """The files of the home and what is in them, but for the history. A new shell may add its own."""
        return {
            path.relative_to(self.home).as_posix(): path.read_bytes()
            for path in self.home.rglob("*") if path.is_file() and not path.name.endswith("history")
        }  # fmt: skip

    def test_a_new_terminal_has_the_key(self):
        for name in self.profiles:
            (self.home / name).write_text("export OTHER=1", encoding="utf-8")  # with no line end
        shown = self.store(self.KEY)
        self.assertIn("Stored in", shown)
        self.assert_stored(self.KEY)
        for name in self.profiles:
            self.assertEqual(read(self.home / name), "export OTHER=1\n" + self.LINE)
        self.assertIn("TOQUE_API_KEY", read(self.home / ".history"))
        for path in self.home.rglob("*"):
            if path.is_file() and path != self.file:
                self.assert_no_part_of(self.KEY, path.read_text(encoding="utf-8", errors="replace"))

    def test_with_no_profile_it_makes_one(self):
        self.store(self.KEY)
        self.assertEqual(set(self.files()), {".config/toque/env", *self.profiles})
        self.assert_stored(self.KEY)

    def test_a_new_key_takes_the_place_of_the_old_one(self):
        self.store(self.KEY, self.NEW_KEY)
        self.assert_stored(self.NEW_KEY)
        for name in self.profiles:
            self.assertEqual(read(self.home / name).count(self.LINE), 1)

    def test_what_is_around_the_key_is_taken_off(self):
        # Ctrl-V makes the terminal keep the CR, which it would take for the Enter key.
        self.store(f" \t{self.KEY} \x16\r ")
        self.assert_stored(self.KEY)

    def test_what_is_not_a_key_changes_nothing(self):
        self.assertIn("Nothing was changed", self.store(""))
        self.assertEqual(self.files(), {})
        self.store(self.KEY)
        before = self.files()
        key = self.NEW_KEY
        bad = [
            "", "   ", "toque", key[:300] + " " + key[300:], key[:300] + "\u00f1" + key[300:], key + ";", f"'{key}'",
            f'"{key}"', f"export TOQUE_API_KEY={key}", f"$(touch run){key}", f"`touch run`{key}", self.KEY[:600] + key,
        ]  # fmt: skip
        self.assertEqual(self.store(*bad).count("Nothing was changed.\r\n"), len(bad))
        self.assertEqual(self.files(), before)

    def test_after_a_ctrl_c_the_terminal_shows_what_is_typed(self):
        terminal = self.open()
        terminal.wait_for_the_shell()
        terminal.write(self.lines)
        terminal.wait_for_the_question()
        terminal.write(self.KEY[:200])
        terminal.write("\x03")
        terminal.wait_for_the_shell()
        terminal.write("stty -a >mode\n")
        terminal.close()
        self.assertRegex(read(self.home / "mode"), r"[\s;]echo[\s;]")
        self.assertEqual(set(self.files()), {"mode"})

    def test_the_key_is_not_an_argument_of_any_command(self):
        tools, log = self.tmp / "bin", self.tmp / "log"
        tools.mkdir()
        for name in ("bash", "mkdir", "rm", "grep"):  # all that the lines may run
            tool = tools / name
            tool.write_text(
                f"#!/bin/sh\nprintf '%s\\n' \"{name} $*\" >>'{log}'\nexec '{shutil.which(name)}' \"$@\"\n",
                encoding="utf-8",
            )
            tool.chmod(0o755)
        path, self.env["PATH"] = self.env["PATH"], str(tools)
        self.store(self.KEY)
        self.env["PATH"] = path
        self.assert_stored(self.KEY)
        ran = read(log)
        for name in ("bash", "mkdir", "rm", "grep"):
            self.assertRegex(ran, re.compile(f"^{name} ", re.M))
        self.assert_no_part_of(self.KEY, ran)

    def test_a_file_that_others_can_read_never_holds_the_key(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("old\n", encoding="utf-8")
        self.file.chmod(0o644)
        os.link(self.file, self.home / "the same file")
        self.store(self.KEY)
        self.assert_stored(self.KEY)
        self.assertEqual(read(self.home / "the same file"), "old\n")

    def test_a_link_in_its_place_is_not_followed(self):
        self.file.parent.mkdir(parents=True)
        (self.home / "in git").write_text("old\n", encoding="utf-8")
        self.file.symlink_to(self.home / "in git")
        self.store(self.KEY)
        self.assert_stored(self.KEY)
        self.assertEqual(read(self.home / "in git"), "old\n")

    def test_a_folder_in_its_place_is_left_there(self):
        self.file.mkdir(parents=True)
        self.assertIn("Could not write ~/.config/toque/env.\r\n", self.store(self.KEY))
        self.assertEqual(self.files(), {})

    def test_a_profile_that_is_a_link_stays_one(self):
        for name in self.profiles:
            (self.home / f"kept{name}").write_text("export OTHER=1\n", encoding="utf-8")
            (self.home / name).symlink_to(f"kept{name}")
        self.store(self.KEY)
        self.assert_stored(self.KEY)
        for name in self.profiles:
            self.assertTrue((self.home / name).is_symlink())
            self.assertEqual(read(self.home / f"kept{name}"), "export OTHER=1\n\n" + self.LINE)

    @unittest.skipIf(os.name != "nt" and os.geteuid() == 0, "root writes in any file")
    def test_a_profile_that_cannot_be_written_is_said_with_the_line(self):
        for name in self.profiles:
            (self.home / name).write_text("export OTHER=1\n", encoding="utf-8")
            (self.home / name).chmod(0o444)
        shown = self.store(self.KEY).replace("\r\n", "\n")
        for name in self.profiles:
            self.assertIn(f"Could not write in {self.home / name}. Add this line to it: {self.LINE}", shown)
            self.assertEqual(read(self.home / name), "export OTHER=1\n")


@unittest.skipIf(os.name == "nt", "on Windows the key goes in the user's environment")
@unittest.skipUnless(shutil.which("bash"), "bash is not here")
class TestStoreTheKeyInBash(StoreTheKey, unittest.TestCase):
    shell = "bash"
    no_files = ["--norc", "--noprofile", "-i"]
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
                    (self.home / name).write_text("export OTHER=1\n", encoding="utf-8")
                self.store(self.KEY)
                self.assertEqual(set(self.files()), {".config/toque/env", ".bashrc", *there})
                self.assertEqual([name for name in there if self.LINE in read(self.home / name)], [used])
                self.assert_stored(self.KEY)

    def test_the_line_in_a_profile_is_right_in_sh(self):
        # A desktop reads .profile with sh, which stops at a file that `.` does not find.
        self.store(self.KEY)
        command = ["sh", "-ec", '. "$HOME/.profile"; printf "<%s>" "$TOQUE_API_KEY"']
        for expected in (f"<{self.KEY}>", "<>"):
            result = subprocess.run(command, env=self.env, capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))
            self.file.unlink(missing_ok=True)


@unittest.skipIf(os.name == "nt", "on Windows the key goes in the user's environment")
@unittest.skipUnless(shutil.which("zsh"), "zsh is not here")
class TestStoreTheKeyInZsh(StoreTheKey, unittest.TestCase):
    shell = "zsh"
    no_files = ["-f", "-i"]
    profiles = [".zshrc"]

    def test_the_folder_of_the_profile_can_be_another(self):
        folder = self.home / "z dir"
        folder.mkdir()
        self.env["ZDOTDIR"] = str(folder)
        self.store(self.KEY)
        self.assertEqual(set(self.files()), {".config/toque/env", "z dir/.zshrc"})
        self.assert_stored(self.KEY)


if __name__ == "__main__":
    unittest.main()
