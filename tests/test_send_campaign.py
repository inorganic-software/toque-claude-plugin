from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from tests import fake_api
from tests.fake_api import FakeApi
from tests.shell import LONG, SH, run_sh, start_sh, wait_until
from tests.test_skills import BASIC, ESCAPED, parts

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins/toque/scripts/send-campaign.sh"
RECIPIENTS = ROOT / "plugins/toque/scripts/recipients.py"
FAKE_API = ROOT / "tests/fake_api.py"

# What the script and the fake `toque` may use. Each one is a small wrapper in the PATH of a run, so that the run finds
# these and nothing else: not the `toque` of this machine.
TOOLS = ["cat", "cp", "date", "grep", "ls", "mkdir", "mktemp", "mv", "rm", "rmdir", "sed", "sleep", "tail", "tee",
         "touch", "tr", "wc"]  # fmt: skip

# Git's sh.exe, which is what CI uses on Windows, puts its own tools first in the PATH, so a test cannot replace one.
needs_posix = unittest.skipIf(os.name == "nt", "Windows has no such signals, modes or limits")

JOB = "sms-bulk-4fe6a6274e99cf30-2e11b540"
UPLOAD = "3f9a1c0e5b7d42688a1f0c9e7b5d3a21"
DASHBOARD = "https://toque.cc/dashboard/bulksms"
NOW = "2026-12-26T10:00:00Z"

SENDS = f"""echo 'Creating bulk SMS campaign...'
echo
echo 'Bulk SMS job created successfully!'
echo
echo 'Job ID: {JOB}'
echo 'Status URL: /v1/toque/sms/bulk/{JOB}'"""
REFUSED = "Error: failed to create bulk SMS job: API error (HTTP 400): Invalid Template"
SUSPENDED = "Error: failed to create bulk SMS job: API error (HTTP 403): Account Suspended - this account is suspended"
# The account was suspended while the campaign was being created: it exists, and may have sent messages.
CREATED_AND_SUSPENDED = (
    f"{SUSPENDED}: the campaign that this request created was asked to cancel, "
    f"and /v1/toque/sms/bulk/{JOB} says what it sent."
)
UNCONFIRMED = "Error: bulk SMS job not confirmed: EOF"
WRONG_KEY = "Error: authentication failed - check your API key"


def fails_with(*lines: str, code: int = 1) -> str:
    return "\n".join([*(f"echo '{line}' >&2" for line in lines), f"exit {code}"])


def until(path: Path) -> str:
    """Shell that waits for a file, and not for ever."""
    return f"n=0; until [ -e '{path.as_posix()}' ] || [ $n -ge {LONG * 50} ]; do sleep 0.02; n=$((n + 1)); done"


class SendCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-send-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for name in ("home", "scratch", "bin", "campaigns"):
            (self.tmp / name).mkdir()
        self.bin = self.tmp / "bin"
        self.scratch = self.tmp / "scratch"  # the TMPDIR of the runs
        if os.name != "nt":
            for tool in TOOLS:
                self.write_tool(tool, f'exec "{shutil.which(tool)}" "$@"')
        self.log = self.tmp / "calls.log"
        self.at_the_call = self.tmp / "at-the-call.txt"
        self.toque(SENDS)
        (self.tmp / "campaigns/.gitignore").write_text("*\n", encoding="utf-8")
        self.campaign = self.folder("campaigns/rebajas")

    def folder(self, name: str) -> Path:
        """A folder as `recipients.py` leaves it."""
        folder = self.tmp / name
        folder.mkdir(parents=True)
        (folder / "message.txt").write_text("Hola {{.Nombre}}", encoding="utf-8")
        (folder / "recipients.csv").write_text("phone,nombre\n600000001,Eva\n", encoding="utf-8")
        return folder

    def write_tool(self, name: str, body: str):
        path = self.bin / name
        path.write_bytes(f"#!/bin/sh\n{body}\n".encode())
        path.chmod(0o755)

    def toque(self, body: str, version: str = "toque version 0.6.1"):
        """A `toque` that writes down its arguments and the `sent.txt` of the moment, and then does `body`."""
        self.write_tool("toque", "\n".join([
            f"if [ \"$1\" = version ]; then echo '{version}'; echo 'Build date: 2026-12-26'; exit; fi",
            f'printf "%s|" "$@" >>"{self.log.as_posix()}"',
            f'echo >>"{self.log.as_posix()}"',
            f'cp "${{4%/*}}/sent.txt" "{self.at_the_call.as_posix()}"',
            body,
        ]))

    def env(self, **extra) -> dict:
        env = {"PATH": self.bin.as_posix(), "HOME": (self.tmp / "home").as_posix(), "TMPDIR": self.scratch.as_posix(),
               "TOQUE_API_KEY": "fake"}  # fmt: skip
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        env.update(extra)
        return env

    def send(self, *args, cwd: Path | None = None, **extra) -> subprocess.CompletedProcess:
        args = args or (self.campaign.as_posix(),)
        return run_sh(SCRIPT, *map(str, args), env=self.env(**extra), cwd=cwd or self.tmp)

    def start(self, *args) -> subprocess.Popen:
        process = start_sh(SCRIPT, *map(str, args), env=self.env(), cwd=self.tmp)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def calls(self) -> list[list[str]]:
        """The arguments of each call to `toque`."""
        if not self.log.exists():
            return []
        return [line.split("|")[:-1] for line in self.log.read_text(encoding="utf-8").splitlines()]

    def steps(self, folder: Path | None = None) -> list[str]:
        """The steps in `sent.txt`, each with its time checked and taken away."""
        steps = []
        text = ((folder or self.campaign) / "sent.txt").read_bytes().decode("ascii")
        self.assertTrue(text.endswith("\n"), text)
        for line in text.splitlines():
            when, _, step = line.partition(" ")
            self.assertRegex(when, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            steps.append(step)
        return steps

    def write_steps(self, *steps: str):
        """A `sent.txt` with these steps in the campaign's folder."""
        (self.campaign / "sent.txt").write_bytes("".join(f"{NOW} {step}\n" for step in steps).encode("ascii"))

    def assert_clean(self, folder: Path | None = None):
        self.assertEqual(list(self.scratch.iterdir()), [])
        for place in (folder or self.campaign, (folder or self.campaign).parent):
            self.assertFalse((place / ".lock").exists(), place)

    def refuses(self, *args, **extra) -> str:
        """Run it, check that nothing was sent or left behind, and return what it says."""
        before = len(self.calls())
        result = self.send(*args, **extra)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(len(self.calls()), before, "toque was called")
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("Error: "), result.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])
        return result.stderr


class TestSends(SendCase):
    def test_marks_before_it_sends(self):
        result = self.send()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(self.at_the_call.read_text(encoding="utf-8"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ sending\n$")
        folder = self.campaign.as_posix()
        self.assertEqual(
            self.calls(),
            [["sms", "send", "--template", f"{folder}/message.txt", "--csv", f"{folder}/recipients.csv"]],
        )
        self.assert_clean()

    @needs_posix
    def test_the_mark_is_on_the_disk_before_it_sends(self):
        synced = self.tmp / "synced"
        self.toque(f"mv '{synced.as_posix()}' '{synced.as_posix()}-before'\n{SENDS}")
        # Some take no name of a file, and one that fails stops nothing.
        for works, is_synced in (("true", True), ("[ $# -eq 0 ]", True), ("false", False)):
            with self.subTest(works):
                for file in (self.campaign / "sent.txt", self.tmp / "synced-before"):
                    file.unlink(missing_ok=True)
                self.write_tool("sync", f"{works} && cp '{self.campaign.as_posix()}/sent.txt' '{synced.as_posix()}'")
                result = self.send()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if is_synced:
                    self.assertRegex((self.tmp / "synced-before").read_text(encoding="utf-8"), "^[0-9TZ:-]+ sending\n$")

    def test_says_the_job_and_where_to_follow_it(self):
        result = self.send()
        self.assertEqual(self.steps(), ["sending", f"sent {JOB}"])
        own = result.stdout.split(f"Status URL: /v1/toque/sms/bulk/{JOB}\n")[1]
        self.assertIn(JOB, own)
        self.assertIn(DASHBOARD, own)
        self.assertEqual(result.stderr, "")

    @needs_posix
    def test_only_its_owner_can_read_the_marks(self):
        self.send()
        self.assertEqual(stat.S_IMODE((self.campaign / "sent.txt").stat().st_mode), 0o600)

    def test_an_upload_goes_with_its_id(self):
        (self.campaign / "recipients.csv").unlink()
        for args in ((self.campaign, "--upload", UPLOAD), ("--upload", UPLOAD, self.campaign)):
            with self.subTest(args):
                result = self.send(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                template = f"{self.campaign}/message.txt"  # the folder as it was given: with `\` on Windows
                self.assertEqual(self.calls()[-1], ["sms", "send", "--template", template, "--upload", UPLOAD])
                (self.campaign / "sent.txt").unlink()

    def test_the_folder_can_be_given_in_any_way(self):
        spaces = self.folder("campaigns/rebajas de enero")
        for given, cwd, seen in (
            (spaces.as_posix(), self.tmp, spaces.as_posix()),
            (f"{spaces.as_posix()}//", self.tmp, spaces.as_posix()),
            ("campaigns/rebajas de enero/", self.tmp, "campaigns/rebajas de enero"),
            ("rebajas de enero", spaces.parent, "rebajas de enero"),
            (".", spaces, "."),
        ):
            with self.subTest(given):
                result = self.send(given, cwd=cwd)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls()[-1][3], f"{seen}/message.txt")
                self.assertEqual(self.calls()[-1][5], f"{seen}/recipients.csv")
                self.assertEqual(self.steps(spaces), ["sending", f"sent {JOB}"])
                self.assertIn(JOB, self.refuses(given, cwd=cwd))
                (spaces / "sent.txt").unlink()

    def test_a_refused_send_can_be_repeated(self):
        tip = "Tip: Is the template right?"
        self.toque(fails_with(REFUSED, "", tip))
        for sends in (1, 2):
            result = self.send()
            self.assertEqual(result.returncode, 1)
            self.assertEqual(len(self.calls()), sends)
            self.assertEqual(self.steps(), ["sending", "failed"] * sends)
            self.assertIn(REFUSED, result.stdout)
            self.assertIn(tip, result.stdout)
            self.assertIn("Nothing was sent now: this run made no campaign", result.stderr)
        self.toque(SENDS)
        self.assertEqual(self.send().returncode, 0)
        self.assertEqual(self.steps(), ["sending", "failed"] * 2 + ["sending", f"sent {JOB}"])
        self.assert_clean()

    def test_a_refused_upload_is_not_confirmed(self):
        # It can be refused because it has a campaign already.
        self.toque(fails_with(REFUSED))
        result = self.send(self.campaign, "--upload", UPLOAD)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.steps(), ["sending", "not-confirmed"])
        self.assertIn("may be running", result.stderr)

    def test_any_other_failure_is_not_confirmed(self):
        for name, body, shown in (
            ("not confirmed", fails_with(UNCONFIRMED, "", "Tip: Look for it"), [UNCONFIRMED, "Tip: Look for it"]),
            ("an unknown text", fails_with("Error: something else"), ["Error: something else"]),
            ("no text", "exit 1", []),
            ("killed", "echo 'Creating...'\nkill -9 $$", ["Creating..."]),
            ("a campaign whose account was suspended", fails_with(CREATED_AND_SUSPENDED), [CREATED_AND_SUSPENDED]),
            ("killed after a refusal", f"echo '{REFUSED}' >&2\nkill -9 $$", [REFUSED]),
            ("a refusal with another code", fails_with(REFUSED, code=2), [REFUSED]),
            ("a refusal that is not the error", fails_with(UNCONFIRMED, REFUSED), [UNCONFIRMED, REFUSED]),
            ("a refusal inside of another text", fails_with(f"Error: 1. {REFUSED}"), [f"Error: 1. {REFUSED}"]),
            ("it ends well and names no job", "echo 'Bulk SMS job created successfully!'", ["successfully!"]),
            ("it ends well and the job is not one", "echo 'Job ID: 1234'", ["Job ID: 1234"]),
            ("it names a job and fails", f"{SENDS}\nexit 1", [f"Job ID: {JOB}"]),
            ("a wrong key with another code", fails_with(WRONG_KEY, code=2), [WRONG_KEY]),
            ("another error of the key", fails_with(f"{WRONG_KEY}?"), [f"{WRONG_KEY}?"]),
            ("a missing program after a send", f"{SENDS}\nexit 127", [f"Job ID: {JOB}"]),
            ("a missing program after an error", fails_with(UNCONFIRMED, code=127), [UNCONFIRMED]),
        ):
            with self.subTest(name):
                (self.campaign / "sent.txt").unlink(missing_ok=True)
                self.toque(body)
                result = self.send()
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertEqual(self.steps(), ["sending", "not-confirmed"])
                for text in shown:
                    self.assertIn(text, result.stdout)
                own_error = any(text.startswith("Error: ") for text in shown)
                self.assertEqual(result.stderr.startswith("The error above is from toque itself."), own_error)
                self.assertIn("may be running", result.stderr)
                self.assertIn("toque sms list", result.stderr)
                self.assertIn("minute", result.stderr)
                self.assertRegex(result.stderr, "--again .*everybody.* again")
                self.assert_clean()

    def test_a_suspended_account_leaves_the_folder_open(self):
        self.toque(fails_with(SUSPENDED))
        self.assertEqual(self.send().returncode, 1)
        self.assertEqual(self.steps(), ["sending", "failed"])

    def test_a_wrong_key_leaves_the_folder_open(self):
        files = "echo 'Template: /uploads/message.txt'\necho 'CSV: /Uploads/recipients.csv'"
        self.toque(f"{files}\n{fails_with(WRONG_KEY)}")
        for sends in (1, 2):
            result = self.send()
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("Nothing was sent now", result.stderr)
            self.assertEqual(self.steps(), ["sending", "failed"] * sends)

    def test_a_wrong_key_after_an_upload_is_not_confirmed(self):
        # toque repeats a request of an upload, and the campaign may be of the one before.
        for args, uploading in (
            (["--upload", UPLOAD], []),
            ([], ["Uploading recipients.csv (300 KB)"]),
            ([], ["The file is uploaded, and stays until 2026-12-27 10:00."]),
        ):
            with self.subTest(args, uploading=uploading):
                (self.campaign / "sent.txt").unlink(missing_ok=True)
                self.toque(fails_with(*uploading, WRONG_KEY))
                result = self.send(self.campaign, *args)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertEqual(self.steps(), ["sending", "not-confirmed"])

    @needs_posix
    def test_a_wrong_key_is_not_confirmed_when_its_text_cannot_be_searched(self):
        self.toque(fails_with(WRONG_KEY))
        self.write_tool("sed", f'case "$*" in *pload*) exit 2 ;; esac\nexec "{shutil.which("sed")}" "$@"')
        self.assertEqual(self.send().returncode, 3)
        self.assertEqual(self.steps(), ["sending", "not-confirmed"])

    @needs_posix
    def test_a_toque_that_cannot_be_run_leaves_the_folder_open(self):
        for does, code in (("rm", 127), (f"{shutil.which('chmod')} a-x", 126)):
            with self.subTest(code):
                (self.campaign / "sent.txt").unlink(missing_ok=True)
                self.write_tool("toque", f'echo "toque version 0.6.1"\n{does} "$0"')
                result = self.send()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("toque: ", result.stdout)
                self.assertEqual(self.steps(), ["sending", "failed"])

    def test_the_text_of_toque_is_shown_while_it_works(self):
        # Of a large file it says how to go on with its upload, and the run may be cut after that.
        go_on, went_on = self.tmp / "go-on", self.tmp / "went-on"
        self.toque(f"echo 'Uploading' >&2\n{until(go_on)}\ntouch '{went_on.as_posix()}'\n{SENDS}")
        process = self.start(self.campaign)
        self.assertEqual(process.stdout.readline().strip(), b"Uploading")
        self.assertFalse(went_on.exists(), "it was shown when toque had ended")
        go_on.touch()
        self.assertIn(JOB.encode(), process.stdout.read())
        self.assertEqual(process.wait(), 0)

    @needs_posix
    def test_a_send_that_is_cut_is_not_confirmed(self):
        working = self.tmp / "working"
        # As one program, like toque: a shell that forks has moments when a Ctrl-C does not end it.
        self.toque(f": >'{working.as_posix()}'\nexec sleep {LONG}")
        for cut in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(cut):
                for file in (working, self.campaign / "sent.txt"):
                    file.unlink(missing_ok=True)
                process = self.start(self.campaign)
                wait_until(working.exists, "toque")
                os.killpg(process.pid, cut)
                output = process.communicate(timeout=LONG)[0].decode()
                self.assertEqual(process.returncode, 3, output)
                self.assertIn("toque sms list", output)
                self.assertEqual(self.steps(), ["sending", "not-confirmed"])
                self.assert_clean()

    @needs_posix
    def test_a_reader_that_goes_away_does_not_lose_the_job(self):
        # As in `send-campaign.sh DIR | head -1`.
        go_on = self.tmp / "go-on"
        self.toque(f"echo Working\n{until(go_on)}\n{SENDS}")
        process = self.start(self.campaign)
        self.assertEqual(process.stdout.readline(), b"Working\n")
        process.stdout.close()
        go_on.touch()
        self.assertEqual(process.wait(timeout=LONG), 0)
        self.assertEqual(self.steps(), ["sending", f"sent {JOB}"])
        self.assert_clean()

    @needs_posix
    def test_a_signal_before_the_send_leaves_the_folder_as_open_as_it_was(self):
        # In their order: `mkdir` takes the lock, `date` is just before the mark, and then there are two before toque.
        waiting, go_on, mark = self.tmp / "waiting", self.tmp / "go-on", self.campaign / "sent.txt"
        for tool in ("grep", "mkdir", "wc", "mktemp", "date", "sync", "rmdir"):
            real = shutil.which(tool)
            # Only the first call: the marks and the locks of the end need the tool too. The signal comes to `mkdir`
            # when its folder is made, and to the others before they do anything.
            early, late = ("", f"'{real}' \"$@\"\n") if tool == "mkdir" else (f"exec '{real}' \"$@\"", "")
            self.write_tool(tool, f"if [ -e '{waiting.as_posix()}' ]; then exec '{real}' \"$@\"; fi\n"
                                  f"{late}: >'{waiting.as_posix()}'\n{until(go_on)}\n{early}")
            for before, args in (([], []), (["sending", "failed"], []), (["sending", "not-confirmed"], ["--again"])):
                for whole_group in (True, False):
                    with self.subTest(tool, before=before, whole_group=whole_group):
                        for file in (waiting, go_on, mark):
                            file.unlink(missing_ok=True)
                        if before:
                            self.write_steps(*before)
                        process = self.start(self.campaign, *args)
                        wait_until(waiting.exists, tool)
                        if whole_group:
                            os.killpg(process.pid, signal.SIGTERM)
                        else:
                            process.send_signal(signal.SIGTERM)
                        go_on.touch()
                        # It was cut: there is no error to tell, nor has the shell one.
                        self.assertEqual(process.communicate(timeout=LONG)[0], b"")
                        self.assertEqual(process.returncode, 1)
                        self.assertEqual(self.calls(), [])
                        steps = self.steps() if mark.exists() else []
                        self.assertIn(steps, (before, [*before, "sending", "failed"]))
                        self.assert_clean()
                        self.assertEqual(self.send().returncode, 1 if args else 0)
                        self.log.unlink(missing_ok=True)
            self.write_tool(tool, f'exec "{real}" "$@"')

    @needs_posix
    def test_a_signal_while_the_marks_are_read_says_nothing_of_them(self):
        waiting = self.tmp / "waiting"
        for tool in ("tr", "grep"):  # `grep` reads the version too, before
            with self.subTest(tool):
                waiting.unlink(missing_ok=True)
                self.write_steps("sending", "failed")
                real = shutil.which(tool)
                stops = f'case "{tool} $*" in tr* | *sending*) : >"{waiting}"; exec sleep {LONG} ;; esac'
                self.write_tool(tool, f'{stops}\nexec "{real}" "$@"')
                process = self.start(self.campaign)
                wait_until(waiting.exists, tool)
                os.killpg(process.pid, signal.SIGTERM)
                self.assertEqual(process.communicate(timeout=LONG)[0], b"")
                self.assertEqual(process.returncode, 1)
                self.assertEqual(self.steps(), ["sending", "failed"])
                self.write_tool(tool, f'exec "{real}" "$@"')

    @needs_posix
    def test_a_signal_for_the_script_alone_does_not_lose_the_job(self):
        go_on, working = self.tmp / "go-on", self.tmp / "working"
        self.toque(f"touch '{working.as_posix()}'\n{until(go_on)}\n{SENDS}")
        process = self.start(self.campaign)
        wait_until(working.exists, "toque")
        process.send_signal(signal.SIGTERM)
        go_on.touch()
        process.communicate(timeout=LONG)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(self.steps(), ["sending", f"sent {JOB}"])


class TestClosedFolders(SendCase):
    def assert_says_what_again_does(self, output: str):
        self.assertRegex(output, "--again .*everybody.* again.*charged again")
        self.assertIn("to decide", output)

    def test_a_sent_folder_is_not_sent_again(self):
        self.send()
        output = self.refuses()
        self.assertIn(JOB, output)
        self.assertIn(DASHBOARD, output)
        self.assertNotIn("may be running", output)
        self.assert_says_what_again_does(output)
        self.assertEqual(self.steps(), ["sending", f"sent {JOB}"])
        self.assert_clean()

    def test_a_sent_folder_stays_so_after_a_refused_one(self):
        self.write_steps("sending", f"sent {JOB}", "sending", "failed")
        self.assertIn(JOB, self.refuses())

    def test_a_cut_or_unconfirmed_send_is_not_repeated(self):
        for steps in (
            ["sending"],
            ["sending", "not-confirmed"],
            ["sending", "failed", "sending"],
            ["sending", "not-confirmed", "sending", "failed"],
            ["sending", f"sent {JOB}", "sending"],
        ):
            with self.subTest(steps):
                self.write_steps(*steps)
                output = self.refuses()
                self.assertIn("may be running", output)
                self.assertIn("toque sms list", output)
                self.assertEqual(JOB in output, f"sent {JOB}" in steps)
                self.assert_says_what_again_does(output)
                self.assertEqual(self.steps(), steps)
        self.assert_clean()

    def test_a_send_that_nobody_knows_about_is_said_with_the_one_that_went_out(self):
        steps = ["sending", f"sent {JOB}", "sending", "not-confirmed", "sending", "failed"]
        for mixed in (steps, [*steps[2:], *steps[:2]], ["sending", *steps[:2]]):
            with self.subTest(mixed):
                self.write_steps(*mixed)
                output = self.refuses()
                self.assertIn(f"sent already, as {JOB}", output)
                self.assertIn("may be running", output)
        self.write_steps(*steps[:2], *steps[4:])
        self.assertNotIn("may be running", self.refuses())

    def test_again_sends_on_purpose(self):
        for steps in (["sending", f"sent {JOB}"], ["sending"], ["sending", "not-confirmed"], ["sending", "failed"], []):
            with self.subTest(steps):
                self.log.unlink(missing_ok=True)
                self.write_steps(*steps)
                result = self.send(self.campaign, "--again")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(self.calls()), 1)
                self.assertEqual(self.steps(), [*steps, "sending", f"sent {JOB}"])
        self.assertIn(JOB, self.refuses())

    def test_the_same_files_are_closed_for_recipients_py(self):
        sending, failed = f"{NOW} sending".encode(), f"{NOW} failed".encode()
        refused = sending + b"\n" + failed + b"\n"
        is_open = {
            "refused": refused,
            "refused twice": refused * 2,
            "with the line ends of Windows": refused.replace(b"\n", b"\r\n"),
            "with both line ends": refused + refused.replace(b"\n", b"\r\n"),
            "without the last line end": refused[:-1],
            "with another time": b"10:00 sending\n10:01 failed\n",
        }
        is_closed = {
            "empty": b"",
            "a line end": b"\n",
            "cut": sending + b"\n",
            "cut in the line": sending,
            "sent": sending + f"\n{NOW} sent {JOB}\n".encode(),
            "not confirmed": sending + f"\n{NOW} not-confirmed\n".encode(),
            "refused and cut": refused + sending + b"\n",
            "sent, and then refused": sending + f"\n{NOW} sent {JOB}\n".encode() + refused,
            "not confirmed, and then refused": sending + f"\n{NOW} not-confirmed\n".encode() + refused,
            "cut, and then refused": sending + b"\n" + refused,
            "failed without a start": failed + b"\n",
            "failed twice": refused + failed + b"\n",
            "another word": refused + b"something else\n",
            "another word after the time": sending + f"\n{NOW} failed?\n".encode(),
            "words before": refused.replace(b" sending", b" not sending"),
            "a line with nothing": refused + b"\n",
            "a line with nothing inside": sending + b"\n\n" + failed + b"\n",
            "a space at the end": refused.replace(b"failed", b"failed "),
            "two spaces": refused.replace(b" failed", b"  failed"),
            "a tab": refused.replace(b" failed", b"\tfailed"),
            "without the times": b"sending\nfailed\n",
            "a space for the time": b" sending\n failed\n",
            "capitals": refused.upper(),
            "a line end that is cut": refused[:-1] + b"\r",
            "the line ends of an old Mac": refused.replace(b"\n", b"\r"),
            "zeros at the end, as a disk leaves after a power cut": refused + b"\0" * 20,
            "only zeros": b"\0" * 60,
            "zeros inside": refused.replace(b"T10", b"\x0010"),
            "zeros in a word": refused.replace(b"failed", b"failed\0"),
            **{f"a byte {byte} for the spaces": refused.replace(b" ", bytes([byte])) for byte in (0, 3, 4)},
            "UTF-8 with a mark at the start": b"\xef\xbb\xbf" + refused,
            "UTF-16": refused.decode().encode("utf-16"),
            "a space that does not break": refused.replace(b"T10", b"\xc2\xa010"),
            "a letter of UTF-8": refused.replace(b"T10", b"\xc3\xb110"),
            "a letter of UTF-8 in the second time": sending + "\n10ñ failed\n".encode(),
            "bytes that are no text": refused.replace(b"T10", b"\xff10"),
            "a character that is not seen": refused.replace(b"T10", b"\x0110"),
            "the characters that stand for line ends": refused.replace(b"\n", b"\3") + refused.replace(b"\n", b"\4\3"),
        }
        for contents, sent in ((is_open, True), (is_closed, False)):
            for name, content in contents.items():
                with self.subTest(name):
                    (self.campaign / "sent.txt").write_bytes(content)
                    split = subprocess.run(
                        [sys.executable, "-I", str(RECIPIENTS), "split", str(self.campaign)], capture_output=True
                    )
                    self.assertEqual(split.returncode == 0, sent, split.stderr)
                    if sent:
                        self.assertEqual(self.send().returncode, 0)
                        sends = self.at_the_call.read_bytes().count(b" sending")
                        self.assertEqual(sends, content.count(b" sending") + 1)
                    else:
                        self.assertIn(b"sent.txt", split.stderr)
                        self.refuses()
                        self.assertEqual((self.campaign / "sent.txt").read_bytes(), content)

    def test_a_folder_that_was_refused_without_the_last_line_end_can_be_refused_again(self):
        (self.campaign / "sent.txt").write_bytes(f"{NOW} sending\n{NOW} failed".encode())
        self.toque(fails_with(REFUSED))
        self.send()
        self.assertEqual(self.steps(), ["sending", "failed"] * 2)

    def test_what_cannot_be_read_as_marks_closes_the_folder(self):
        (self.campaign / "sent.txt").mkdir()
        self.assertIn("may be running", self.refuses())
        (self.campaign / "sent.txt").rmdir()
        if os.name == "nt":
            return  # a link needs rights there
        (self.campaign / "sent.txt").symlink_to(self.campaign / "nowhere")
        self.assertIn("may be running", self.refuses())
        self.assertFalse((self.campaign / "nowhere").exists())


class TestParts(SendCase):
    def setUp(self):
        super().setUp()
        self.parts = [self.folder(f"campaigns/rebajas/part-{number}") for number in (1, 2)]

    def test_a_folder_with_parts_is_not_sent_whole(self):
        for args in ([], ["--again"], ["--upload", UPLOAD]):
            with self.subTest(args):
                output = self.refuses(self.campaign, *args)
                self.assertIn("part-1", output)
                self.assertNotIn("--again", output)
        self.assertFalse((self.campaign / "sent.txt").exists())

    def test_each_part_is_sent_once(self):
        for part in self.parts:
            result = self.send(part)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.steps(part), ["sending", f"sent {JOB}"])
            self.assertIn(JOB, self.refuses(part))
            self.assert_clean(part)
        self.assertEqual(len(self.calls()), 2)

    def test_a_part_is_not_sent_when_the_folder_above_is_closed(self):
        part = self.parts[0]
        self.folder("decoy/part-1")
        for steps, says in ((["sending", f"sent {JOB}"], JOB), (["sending"], "toque sms list")):
            self.write_steps(*steps)
            for given, cwd in ((part, self.tmp), (".", part), ("part-1/", self.campaign), ("../part-1", self.parts[1])):
                with self.subTest(steps, given=given):
                    output = self.refuses(given, cwd=cwd, CDPATH=(self.tmp / "decoy").as_posix())
                    self.assertIn(says, output)
                    self.assertIn(self.campaign.name, output)
                    self.assertRegex(output, "--again .*everybody.* again.*charged again")
                    self.assertFalse((part / "sent.txt").exists())
        self.assertEqual(self.send(part, "--again").returncode, 0)

    def test_a_part_is_one_in_any_case(self):
        # A disk that ignores the case gives the same folder for PART-1.
        self.write_steps("sending", f"sent {JOB}")
        for name in ("PART-3", "Part-4"):
            self.assertIn(JOB, self.refuses(self.folder(f"campaigns/rebajas/{name}")))

    def test_a_part_is_sent_when_the_folder_above_was_refused(self):
        self.write_steps("sending", "failed")
        self.assertEqual(self.send(self.parts[0]).returncode, 0)

    def test_a_test_folder_does_not_look_above(self):
        test = self.folder("campaigns/rebajas/test-1")
        self.write_steps("sending", f"sent {JOB}")
        self.assertEqual(self.send(test).returncode, 0)


class TestLock(SendCase):
    def test_a_lock_refuses(self):
        part = self.folder("campaigns/mayo/part-1")
        for folder, lock in (
            (self.campaign, self.campaign / ".lock"),
            (part, part / ".lock"),
            (part, part.parent / ".lock"),
        ):
            lock.mkdir()
            for args in ([], ["--again"]):
                with self.subTest(lock=lock, args=args):
                    output = self.refuses(folder, *args)
                    self.assertIn(".lock", output)
                    self.assertIn("build", output)
                    self.assertIn("split", output)
                    self.assertNotIn("--again", output)
                    self.assertFalse((folder / "sent.txt").exists())
                    self.assertIn("run this again", output)
                    self.assertTrue(lock.is_dir())
            lock.rmdir()
            self.assert_clean(folder)
            self.assertEqual(self.send(folder).returncode, 0)
            (folder / "sent.txt").unlink()

    def test_a_lock_with_something_in_it_asks_for_another_list(self):
        # A build or a split was cut, and what it left in there may be people that the list or the parts have not.
        part = self.folder("campaigns/mayo/part-1")
        for folder, lock in ((self.campaign, self.campaign / ".lock"), (part, part.parent / ".lock")):
            (lock / "part-2").mkdir(parents=True)
            output = self.refuses(folder)
            self.assertIn("build again", output)
            self.assertNotIn("run this again", output)
            self.assertTrue((lock / "part-2").is_dir())

    def test_the_lock_is_not_kept_for_the_send(self):
        # Killed in the middle of it, the folder says that it may have been sent, and nothing else.
        self.toque(f"[ ! -e '{self.campaign.as_posix()}/.lock' ] || exit 1\n{SENDS}")
        self.assertEqual(self.send().returncode, 0)


class TestTwoAtOnce(SendCase):
    def assert_only_one_sends(self, folder: Path, before: list[str]):
        """The first run is stopped when it is about to write its mark, and the second one runs then."""
        go_on, waiting = self.tmp / "go-on", self.tmp / "waiting"
        self.write_tool("date", "\n".join([
            f"if ! [ -e '{waiting.as_posix()}' ]; then",
            f"  touch '{waiting.as_posix()}'",
            f"  {until(go_on)}",
            "fi",
            f'exec "{shutil.which("date")}" "$@"',
        ]))
        first = self.start(folder)
        wait_until(waiting.exists, "the mark of the first run")
        second = self.send(folder)
        go_on.touch()
        output = first.communicate(timeout=LONG)[0].decode()
        self.assertEqual(len(self.calls()), 1, output + second.stdout + second.stderr)
        self.assertEqual(sorted([first.returncode, second.returncode]), [0, 1], output + second.stderr)
        self.assertEqual(self.steps(folder), [*before, "sending", f"sent {JOB}"])
        self.assert_clean(folder)

    @needs_posix
    def test_only_one_of_the_first_two_sends(self):
        self.assert_only_one_sends(self.campaign, [])

    @needs_posix
    def test_only_one_of_two_sends_after_a_refusal(self):
        self.write_steps("sending", "failed")
        self.assert_only_one_sends(self.campaign, ["sending", "failed"])

    @needs_posix
    def test_only_one_of_two_sends_a_part(self):
        self.assert_only_one_sends(self.folder("campaigns/mayo/part-1"), [])

    @needs_posix
    def test_a_mark_that_comes_at_the_last_moment_is_respected(self):
        # From something that does not take the lock, once this run has looked at the folder.
        self.write_tool("mktemp", f"echo '{NOW} sending' >'{self.campaign.as_posix()}/sent.txt'\n"
                                  f'exec "{shutil.which("mktemp")}" "$@"')
        self.refuses()
        self.assertEqual(self.steps(), ["sending"])

    def test_a_folder_that_is_being_sent_is_not_sent(self):
        go_on, working = self.tmp / "go-on", self.tmp / "working"
        self.toque(f"touch '{working.as_posix()}'\n{until(go_on)}\n{SENDS}")
        first = self.start(self.campaign)
        wait_until(working.exists, "toque")
        second = self.send()
        go_on.touch()
        self.assertEqual(second.returncode, 1, second.stdout)
        self.assertIn("toque sms list", second.stderr)
        first.communicate(timeout=LONG)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(first.returncode, 0)
        self.assertEqual(self.steps(), ["sending", f"sent {JOB}"])


class TestChecksBefore(SendCase):
    def refuses_without_a_mark(self, *args, says: str, **extra):
        self.assertIn(says, self.refuses(*args, **extra))
        self.assertFalse((self.campaign / "sent.txt").exists())
        self.assert_clean()

    def test_checks_before_it_marks(self):
        self.refuses_without_a_mark(says="TOQUE_API_KEY", TOQUE_API_KEY="")
        for name in ("message.txt", "recipients.csv"):
            for state in ("missing", "empty"):
                with self.subTest(name, state=state):
                    content = (self.campaign / name).read_bytes()
                    (self.campaign / name).unlink()
                    if state == "empty":
                        (self.campaign / name).touch()
                    self.refuses_without_a_mark(says=name)
                    self.refuses_without_a_mark(self.campaign, "--again", says=name)
                    (self.campaign / name).write_bytes(content)
        (self.campaign / "message.txt").unlink()
        self.refuses_without_a_mark(self.campaign, "--upload", UPLOAD, says="message.txt")

    def test_a_file_that_toque_would_not_take_is_refused(self):
        for name, most in (("message.txt", 5_120), ("recipients.csv", 16_777_216)):
            with self.subTest(name):
                content = (self.campaign / name).read_bytes()
                with open(self.campaign / name, "r+b") as file:
                    file.truncate(most + 1)
                    self.refuses_without_a_mark(says=f"{name} has {most + 1} bytes, and toque takes {most}")
                    file.truncate(most)
                self.assertEqual(self.send().returncode, 0)
                (self.campaign / "sent.txt").unlink()
                (self.campaign / name).write_bytes(content)

    def test_without_a_place_for_its_own_files_it_does_not_send(self):
        self.refuses_without_a_mark(says="nowhere", TMPDIR=(self.tmp / "nowhere").as_posix())

    @needs_posix
    def test_a_folder_that_cannot_be_listed_is_not_sent(self):
        if os.geteuid() == 0:
            self.skipTest("root can list it")
        self.folder("campaigns/rebajas/part-1")
        self.campaign.chmod(0o300)
        output = self.refuses()
        self.campaign.chmod(0o700)
        self.assertIn("not a folder that can be read", output)

    def test_without_toque_it_says_so_before_it_marks(self):
        (self.bin / "toque").unlink()
        self.refuses_without_a_mark(says="not installed")

    def test_an_old_toque_does_not_send(self):
        # 0.5.1 says this too when the connection is cut after the request, and the campaign may be running.
        cut = 'Error: failed to create bulk SMS job: request failed: Post "https://x.invalid/v1/toque/sms/bulk": EOF'
        for version in ("0.5.1", "v0.5.1", "0.6.0", "0.6", "0.1.10", "0.0.61"):
            with self.subTest(version):
                self.toque(fails_with(cut), version=f"toque version {version}")
                self.refuses_without_a_mark(says=f"This toque is {version}")
                self.refuses_without_a_mark(self.campaign, "--again", says="/toque:setup")

    def test_a_toque_that_does_not_say_a_version_does_not_send(self):
        for says in ("", "toque version", "0.6.1", "toque version latest", "toque version developer",
                     "toque version 0.6.1-rc1", "toque version 0.6.1 or so", "toque version 1.2", "toque version 0.6.x",
                     "toque version 1.2.3.4", "A new toque version 0.7.0"):  # fmt: skip
            with self.subTest(says):
                self.toque(SENDS, version=says)
                self.refuses_without_a_mark(says="has to be 0.6.1 or later")

    def test_the_version_is_not_the_one_of_the_environment(self):
        says = '[ "$1" != version ] || { echo "toque version ${CLI_VERSION:-0.5.1}"; exit; }'
        self.write_tool("toque", f"{says}\n{SENDS}")
        self.refuses_without_a_mark(says="This toque is 0.5.1", CLI_VERSION="9.9.9")

    def test_a_toque_of_a_later_version_or_built_here_sends(self):
        for version in ("0.6.1", "v0.6.1", "0.6.10", "0.7.0", "0.10.0", "1.0.0", "10.0.12", "dev", "dev-1a6473a"):
            with self.subTest(version):
                self.toque(SENDS, version=f"toque version {version}")
                self.assertEqual(self.send().returncode, 0)
                (self.campaign / "sent.txt").unlink()

    def test_a_folder_that_is_not_there_is_refused(self):
        self.assertIn("nowhere", self.refuses("nowhere"))
        self.assertIn("message.txt", self.refuses("campaigns/rebajas/message.txt"))

    def test_wrong_options_say_how_to_call_it(self):
        folder = self.campaign.as_posix()
        for args in ([""], ["--again"], [folder, "--nope"], [folder, "-x"], [folder, folder], [folder, "--upload"]):
            with self.subTest(args):
                result = self.send(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Usage: send-campaign.sh DIR [--upload ID] [--again]", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_what_is_not_the_id_of_an_upload_is_refused(self):
        other = UPLOAD.replace("f", "g")
        for upload in ("", "--again", UPLOAD[:-1], UPLOAD + "0", other, JOB, "https://x.invalid/?u=1"):
            with self.subTest(upload):
                self.assertNotIn("x.invalid", self.refuses(self.campaign, "--upload", upload))
                self.assertFalse((self.campaign / "sent.txt").exists())

    @needs_posix
    def test_without_the_first_mark_nothing_is_sent(self):
        self.assert_not_sent_on_a_full_disk([])

    @needs_posix
    def test_without_the_mark_of_another_try_nothing_is_sent(self):
        self.assert_not_sent_on_a_full_disk(["sending", "failed"])

    def assert_not_sent_on_a_full_disk(self, before: list[str]):
        """No file can grow, as on a full disk, and the folder is as it was once there is space again."""
        import resource

        mark = self.campaign / "sent.txt"
        if before:
            self.write_steps(*before)

        def fill():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))

        result = subprocess.run(
            [SH, SCRIPT.as_posix(), self.campaign.as_posix()], env=self.env(), cwd=self.tmp, capture_output=True,
            preexec_fn=fill, restore_signals=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(b"sent.txt", result.stderr)
        self.assertIn(b"Nothing was sent", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.steps() if before else mark.exists(), before or False)
        self.assert_clean()
        self.assertEqual(self.send().returncode, 0)

    @needs_posix
    def test_a_folder_that_cannot_be_written_is_not_sent(self):
        if os.geteuid() == 0:
            self.skipTest("root can write in it")
        for mark in (False, True):
            with self.subTest(mark=mark):
                if mark:
                    self.write_steps("sending", "failed")
                    (self.campaign / "sent.txt").chmod(0o400)
                else:
                    self.campaign.chmod(0o500)
                output = self.refuses()
                self.campaign.chmod(0o700)
                self.assertIn("cannot be written", output)
                self.assertNotIn("--again", output)

    @needs_posix
    def test_a_send_whose_end_cannot_be_written_says_so(self):
        if os.geteuid() == 0:
            self.skipTest("root can write in it")
        mark = f"{self.campaign.as_posix()}/sent.txt"
        real = shutil.which("chmod")
        for body, code in ((SENDS, 0), (fails_with(REFUSED), 1), (fails_with(UNCONFIRMED), 3)):
            with self.subTest(code):
                self.toque(f"'{real}' 400 '{mark}'\n{body}")
                result = self.send()
                self.assertEqual(result.returncode, code)
                self.assertIn("sent.txt cannot be written", result.stderr)
                self.assertEqual(self.steps(), ["sending"])
                (self.campaign / "sent.txt").unlink()


class TestFakeApi(unittest.TestCase):
    """The stand-in for the API, which other tests rely on."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-api-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "api.log"

    def serve(self, send: str = "ok") -> FakeApi:
        api = FakeApi(0, self.log, send)
        threading.Thread(target=api.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(api.server_close)
        self.addCleanup(api.shutdown)
        return api

    def ask(self, api: FakeApi, method: str, path: str, body: bytes = b"", type_: str = "application/json"):
        connection = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=LONG)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {"Content-Type": type_, "Authorization": "Bearer fake"})
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def form(self, api: FakeApi, path: str, **fields: str):
        parts = "".join(
            f'--b\r\nContent-Disposition: form-data; name="{name}"; filename="x"\r\n\r\n{value}\r\n'
            for name, value in fields.items()
        )
        return self.ask(api, "POST", path, f"{parts}--b--\r\n".encode(), "multipart/form-data; boundary=b")

    def test_a_campaign_is_created_listed_and_followed(self):
        api = self.serve()
        campaign = {"sms_template_file": "Hola", "user_data_csv": 'phone,nota\n600000001,"a\nb"\n600000002,c\n'}
        status, check = self.form(api, "/v1/toque/sms/bulk/check", **campaign)
        self.assertEqual((status, check["valid"], check["totalMessages"], check["creditsRequired"]), (200, True, 2, 2))
        self.assertEqual(self.ask(api, "GET", "/v1/toque/sms/bulk?limit=1")[1]["items"], [])
        status, created = self.form(api, "/v1/toque/sms/bulk", **campaign)
        self.assertEqual(status, 202)
        self.assertRegex(created["href"], "^/v1/toque/sms/bulk/sms-bulk-[0-9a-f]{16}-[0-9a-f]{8}$")
        status, job = self.ask(api, "GET", created["href"])
        self.assertEqual((status, job["status"], job["totalMessages"]), (200, "completed", 2))
        self.assertEqual(
            [item["id"] for item in self.ask(api, "GET", "/v1/toque/sms/bulk")[1]["items"]], [job["id"]]
        )
        self.assertNotEqual(self.form(api, "/v1/toque/sms/bulk", **campaign)[1]["href"], created["href"])
        self.assertEqual(self.ask(api, "GET", "/v1/toque/sms/bulk/sms-bulk-0123456789abcdef-01234567")[0], 404)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), [
            "POST /v1/toque/sms/bulk/check",
            "GET /v1/toque/sms/bulk",
            "POST /v1/toque/sms/bulk",
            f"GET {created['href']}",
            "GET /v1/toque/sms/bulk",
            "POST /v1/toque/sms/bulk",
            "GET /v1/toque/sms/bulk/sms-bulk-0123456789abcdef-01234567",
        ])

    def test_a_row_that_cannot_be_sent_is_an_error_of_the_check(self):
        api = self.serve()
        rows = ['600000001,"dos\nlíneas"', "600000002,ok", f"600000003,{'x' * 1597}", "60000004,ok"]
        _, check = self.form(api, "/v1/toque/sms/bulk/check", sms_template_file="Ve: {{.NotaLarga}}",
                             user_data_csv="\n".join(["phone,nota_larga", *rows]))  # fmt: skip
        # The row is the line of the file where it starts.
        self.assertEqual([(error["code"], error["row"]) for error in check["errors"]],
                         [("message_too_long", 5), ("invalid_phone", 6)])  # fmt: skip
        self.assertEqual((check["valid"], check["errorCount"], check["totalMessages"]), (False, 2, 2))
        self.assertNotIn("60000004", json.dumps(check))

    def test_a_check_has_the_first_messages_as_they_would_be_sent(self):
        api = self.serve()
        people = "".join(f"60000000{number},Eva {number}\n" for number in range(1, 6))
        _, check = self.form(api, "/v1/toque/sms/bulk/check", sms_template_file="Hola {{.Nombre}}",
                             user_data_csv=f"phone,nombre\n{people}")  # fmt: skip
        self.assertEqual([(preview["row"], preview["text"]) for preview in check["previews"]],
                         [(2, "Hola Eva 1"), (3, "Hola Eva 2"), (4, "Hola Eva 3")])  # fmt: skip
        self.assertEqual((check["previews"][0]["cost"]["characters"], check["previews"][0]["cost"]["credits"]), (10, 1))

    def test_a_message_costs_what_its_letters_say(self):
        self.assertEqual((fake_api.BASIC, fake_api.ESCAPED), (BASIC, ESCAPED))
        api = self.serve()
        for text, encoding, units, count in (
            ("Tu pedido llega mañana. ¿Vienes?", "GSM-7", 32, 1), ("Tu pedido está listo", "UCS-2", 20, 1),
            ("a" * 160, "GSM-7", 160, 1), ("a" * 161, "GSM-7", 161, 2), ("a" * 307, "GSM-7", 307, 3),
            ("a" * 159 + "€", "GSM-7", 161, 2), ("á" * 70, "UCS-2", 70, 1), ("á" * 71, "UCS-2", 71, 2),
            ("á" * 135, "UCS-2", 135, 3), ("á" * 68 + "\U0001f600", "UCS-2", 70, 1),
            ("á" * 69 + "\U0001f600", "UCS-2", 71, 2),
        ):
            with self.subTest(text[:3], units=units):
                _, check = self.form(api, "/v1/toque/sms/bulk/check", sms_template_file=text,
                                     user_data_csv="phone\n600000001\n600000002\n")  # fmt: skip
                cost = check["previews"][0]["cost"]
                self.assertEqual((cost["encoding"], cost["billableUnits"], cost["parts"], cost["credits"]),
                                 (encoding, units, count, count))  # fmt: skip
                self.assertEqual((check["creditsRequired"], check["maxParts"]), (2 * count, count))
                self.assertEqual(check["encodings"], {"gsm7": 2, "ucs2": 0} if encoding == "GSM-7" else {
                    "gsm7": 0, "ucs2": 2})  # fmt: skip
                if "\U0001f600" not in text:
                    self.assertEqual(count, parts(text))  # as `template.md` says it
        balance = "/v1/checkout/balance"
        two = "phone\n600000001\n600000002\n"
        self.form(api, "/v1/toque/sms/bulk", sms_template_file="á" * 71, user_data_csv=two)
        self.assertEqual(self.ask(api, "GET", balance)[1]["available_credits"], 996)
        message = json.dumps({"phoneNumber": "600000001", "message": "á" * 71}).encode()
        self.assertEqual(self.ask(api, "POST", "/v1/toque/sms/single", message)[1]["creditsRemaining"], 994)

    def test_a_single_message_is_sent_and_listed(self):
        api = self.serve()
        self.assertEqual(self.ask(api, "GET", "/v1/toque/sms/single/history")[1]["items"], [])
        message = json.dumps({"phoneNumber": "600000001", "message": "Hola"}).encode()
        status, sent = self.ask(api, "POST", "/v1/toque/sms/single", message)
        self.assertEqual((status, sent["success"]), (200, True))
        (item,) = self.ask(api, "GET", "/v1/toque/sms/single/history")[1]["items"]
        self.assertEqual((item["messageId"], item["phoneNumber"]), (sent["messageId"], "600000001"))

    def test_an_answer_has_the_fields_of_the_reference(self):
        api = self.serve()
        campaign = {"sms_template_file": "Hola", "user_data_csv": "phone\n600000001\n"}
        message = json.dumps({"phoneNumber": "600000001", "message": "Hola"}).encode()
        error = {"type", "title", "status", "detail"}
        href = self.form(api, "/v1/toque/sms/bulk", **campaign)[1]["href"]
        self.ask(api, "POST", "/v1/toque/sms/single", message)
        for (status, answer), wanted_status, required in (
            (self.form(api, "/v1/toque/sms/bulk", **campaign), 202, {"href"}),
            (self.form(api, "/v1/toque/sms/bulk/check", **campaign), 200, {
                "valid", "errors", "errorCount", "warnings", "warningCount", "totalMessages", "creditsRequired",
                "encodings", "maxParts", "creditsMissing", "previews"}),
            (self.ask(api, "GET", href), 200, {
                "id", "status", "totalMessages", "processed", "failedCount", "notSentCount", "unconfirmedCount",
                "createdAt"}),
            (self.ask(api, "GET", "/v1/toque/sms/bulk"), 200, {"items", "links"}),
            (self.ask(api, "POST", "/v1/toque/sms/single", message), 200, {
                "success", "messageId", "creditsRemaining"}),
            (self.ask(api, "GET", "/v1/toque/sms/single/history"), 200, {"items", "links"}),
            (self.ask(api, "GET", "/v1/checkout/balance"), 200, {
                "available_credits", "used_credits", "total_purchased", "is_unlimited"}),
            (self.ask(api, "POST", "/v1/toque/sms/bulk/uploads", b'{"sizeBytes": 300000}'), 400, error),
            (self.form(api, "/v1/toque/sms/bulk", sms_template_file="x", user_data_upload_id=UPLOAD), 400, error),
            (self.ask(api, "GET", "/v1/nothing"), 404, error),
        ):
            self.assertEqual(status, wanted_status, answer)
            self.assertLessEqual(required, set(answer))
        (item,) = self.ask(api, "GET", "/v1/toque/sms/single/history")[1]["items"][:1]
        self.assertLessEqual({"id", "phoneNumber", "from", "status", "creditsCharged", "createdAt"}, set(item))
        item = self.ask(api, "GET", "/v1/toque/sms/bulk")[1]["items"][0]
        self.assertLessEqual({"id", "status", "createdAt"}, set(item))
        upload = self.ask(api, "POST", "/v1/toque/sms/bulk/uploads", b'{"sizeBytes": 300000}')[1]
        self.assertTrue(upload["type"].endswith("/large-campaigns-unavailable"))

    def test_a_request_that_cannot_be_read_is_refused(self):
        api = self.serve()
        for status, answer in (
            self.form(api, "/v1/toque/sms/bulk", sms_template_file="Hola"),
            self.ask(api, "POST", "/v1/toque/sms/bulk", b"{}"),
            self.ask(api, "POST", "/v1/toque/sms/single", b"phoneNumber=600000001"),
            self.ask(api, "POST", "/v1/toque/sms/single", b'{"message": "Hola"}'),
        ):
            self.assertEqual(status, 400)
            self.assertTrue(answer["type"].endswith("/invalid-request"))
        self.assertEqual(self.ask(api, "GET", "/v1/checkout/balance")[1]["used_credits"], 0)

    def test_a_request_is_in_the_log_before_its_body_comes(self):
        api = self.serve()
        with socket.create_connection(("127.0.0.1", api.server_port), timeout=LONG) as connection:
            connection.sendall(b"POST /v1/toque/sms/bulk HTTP/1.1\r\nContent-Length: 100\r\n\r\n")
            wait_until(lambda: self.log.exists() and self.log.stat().st_size > 0, "the line in the log")
        self.assertEqual(self.log.read_text(encoding="utf-8"), "POST /v1/toque/sms/bulk\n")

    def test_what_sends_can_be_refused_or_cut(self):
        campaign = {"sms_template_file": "Hola", "user_data_csv": "phone\n600000001\n"}
        message = json.dumps({"phoneNumber": "600000001", "message": "Hola"}).encode()
        refuses = self.serve("refuse")
        self.assertEqual(self.form(refuses, "/v1/toque/sms/bulk", **campaign)[0], 400)
        self.assertEqual(self.ask(refuses, "POST", "/v1/toque/sms/single", message)[0], 400)
        self.assertEqual(self.ask(refuses, "GET", "/v1/toque/sms/bulk")[1]["items"], [])
        self.assertEqual(self.form(refuses, "/v1/toque/sms/bulk/check", **campaign)[0], 200)
        cuts = self.serve("cut")
        with self.assertRaises(http.client.RemoteDisconnected):
            self.form(cuts, "/v1/toque/sms/bulk", **campaign)
        with self.assertRaises(http.client.RemoteDisconnected):
            self.ask(cuts, "POST", "/v1/toque/sms/single", message)
        # The worst that a cut can hide: the campaign is running.
        self.assertEqual(len(self.ask(cuts, "GET", "/v1/toque/sms/bulk")[1]["items"]), 1)
        self.assertEqual(self.log.read_text(encoding="utf-8").count("POST /v1/toque/sms/bulk\n"), 2)

    def test_a_message_has_its_key_also_when_its_answer_was_cut(self):
        api = self.serve("cut-once")
        message = json.dumps({"phoneNumber": "600000001", "message": "Hola"}).encode()

        def send(key: str):
            connection = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=LONG)
            self.addCleanup(connection.close)
            connection.request("POST", "/v1/toque/sms/single", message, {"X-Idempotency-Key": key} if key else {})
            return json.loads(connection.getresponse().read())["messageId"]

        with self.assertRaises(http.client.RemoteDisconnected):
            send("one")
        first = send("one")  # it was taken, and the answer says so
        self.assertEqual((send("one"), len(api.messages)), (first, 1))
        self.assertNotEqual(send("two"), first)
        self.assertNotEqual(send(""), send(""))
        self.assertEqual(len(api.messages), 4)
        self.assertEqual(api.keys, ["one", "one", "one", "two", "", ""])

    def test_it_runs_as_a_program_and_only_for_this_machine(self):
        process = subprocess.Popen(
            [sys.executable, str(FAKE_API), "--port", "0", "--log", str(self.log)], stdout=subprocess.PIPE
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        address = re.fullmatch(r"http://127\.0\.0\.1:([0-9]+)", process.stdout.readline().decode().split()[-1])
        port = int(address[1])
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=LONG)
        self.addCleanup(connection.close)
        connection.request("GET", "/v1/checkout/balance")
        self.assertEqual(connection.getresponse().status, 200)
        self.assertEqual(self.log.read_text(encoding="utf-8"), "GET /v1/checkout/balance\n")
        if sys.platform != "darwin":  # which has no other address of its own to try
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.2", port), timeout=2).close()
        other = subprocess.run(
            [sys.executable, str(FAKE_API), "--port", "0", "--log", str(self.log), "--host", "0.0.0.0"],
            capture_output=True, timeout=LONG,
        )  # fmt: skip
        self.assertEqual(other.returncode, 2)


@unittest.skipUnless(os.environ.get("TEST_TOQUE"), "TEST_TOQUE does not say where a toque for tests is")
class TestWithTheRealCli(SendCase):
    def send_to(self, send: str, *args: str) -> subprocess.CompletedProcess:
        """Send with the CLI to the fake API, which is the only one that it is told of."""
        self.api_log = self.tmp / "api.log"
        self.api_log.unlink(missing_ok=True)
        api = FakeApi(0, self.api_log, send)
        threading.Thread(target=api.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(api.server_close)
        self.addCleanup(api.shutdown)
        self.write_tool("toque", f'exec "{Path(os.environ["TEST_TOQUE"]).as_posix()}" "$@"')
        return self.send(self.campaign, *args, CLI_API_ENDPOINT=f"http://127.0.0.1:{api.server_port}")

    def creations(self) -> int:
        return self.api_log.read_text(encoding="utf-8").splitlines().count("POST /v1/toque/sms/bulk")

    def test_a_cut_answer_is_not_confirmed(self):
        result = self.send_to("cut")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("Error: bulk SMS job not confirmed: ", result.stdout)
        self.assertEqual(self.steps(), ["sending", "not-confirmed"])
        self.assertEqual(self.creations(), 1)
        self.refuses()
        self.assertEqual(self.creations(), 1)

    def test_a_campaign_is_sent(self):
        result = self.send_to("ok")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.steps()[-1], "^sent sms-bulk-[0-9a-f]{16}-[0-9a-f]{8}$")
        self.assertEqual(self.creations(), 1)

    def test_a_refused_campaign_leaves_the_folder_open(self):
        for sends in (1, 2):
            result = self.send_to("refuse")
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("Error: failed to create bulk SMS job: ", result.stdout)
            self.assertEqual(self.steps(), ["sending", "failed"] * sends)

    def test_a_refused_upload_is_not_confirmed(self):
        result = self.send_to("ok", "--upload", UPLOAD)  # there are no uploads there
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("Error: failed to create bulk SMS job: ", result.stdout)
        self.assertEqual(self.steps(), ["sending", "not-confirmed"])

    def test_a_large_list_where_there_are_no_uploads_leaves_the_folder_open(self):
        rows = "".join(f"6{number:08},Eva\n" for number in range(15_000))
        (self.campaign / "recipients.csv").write_text(f"phone,nombre\n{rows}", encoding="utf-8")
        result = self.send_to("ok")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Split the CSV", result.stdout)
        self.assertEqual(self.steps(), ["sending", "failed"])
        self.assertEqual(self.creations(), 0)


if __name__ == "__main__":
    unittest.main()
