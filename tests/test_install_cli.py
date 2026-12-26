from __future__ import annotations

import hashlib
import http.server
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from functools import partial
from pathlib import Path

from tests.shell import SH, run_sh

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/toque/scripts/install-cli.sh"

# What the script may use. Each one is copied into the PATH of a run as a small wrapper, so that the run finds these
# and nothing else: not the `toque` of this machine, and only the checksum tool that a test wants.
TOOLS = ["curl", "sed", "mktemp", "mv", "cp", "rm", "rmdir", "mkdir", "chmod", "cat", "head", "tr", "cut", "cmp",
         "dirname", "grep", "sleep"]  # fmt: skip
CHECKSUM_TOOLS = ["sha256sum", "shasum"]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fake_binary(version: str = "0.6.1", exit_code: int = 0) -> bytes:
    return f"#!/bin/sh\necho 'toque version {version}'\nexit {exit_code}\n".encode()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Bucket:
    """A folder served over HTTP on 127.0.0.1, laid out as the public bucket is."""

    def __init__(self, root: Path):
        self.root = root
        handler = partial(QuietHandler, directory=str(root))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/cli"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def write(self, path: str, data: bytes | str):
        target = self.root / "cli" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode())

    def publish(self, version="0.6.1", names=None, content=None, sums=True, sum_of=None, metadata=None, latest=True):
        """Publish a version with a binary for every platform. `sum_of` is what SHA256SUMS says, if not the truth."""
        names = names or {
            f"{os_}-{arch}": f"toque-{version}-{os_}-{arch}" + (".exe" if os_ == "windows" else "")
            for os_, arch in [("darwin", "arm64"), ("darwin", "amd64"), ("linux", "amd64"), ("linux", "arm64"),
                              ("windows", "amd64")]  # fmt: skip
        }
        content = fake_binary(version) if content is None else content
        lines = []
        for name in names.values():
            if not name or "/" in name or name.startswith("."):
                continue
            self.write(f"versions/{version}/{name}", content)
            lines.append(f"{sum_of or sha256(content)}  {name}")
        if sums:
            self.write(f"versions/{version}/SHA256SUMS", "\n".join(lines) + "\n")
        if latest:
            if metadata is None:
                binaries = ",\n".join(f'    "{k}": "{v}"' for k, v in names.items())
                metadata = (
                    f'{{\n  "binaries": {{\n{binaries}\n  }},\n  "version": "{version}"\n}}\n'
                )
            self.write("latest/metadata.json", metadata)


class InstallCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-install-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "served").mkdir()
        self.bucket = Bucket(self.tmp / "served")
        self.addCleanup(self.bucket.close)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.scratch = self.tmp / "scratch"  # the TMPDIR of the runs
        self.scratch.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.platform("Linux", "x86_64")
        for tool in TOOLS:
            self.wrap(tool)
        self.wrap("sha256sum")

    def wrap(self, tool: str):
        real = shutil.which(tool)
        if real is None:
            self.skipTest(f"{tool} is not here")
        self.write_tool(tool, f'exec "{Path(real).as_posix()}" "$@"')

    def write_tool(self, name: str, body: str):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", newline="\n")
        path.chmod(0o755)

    def platform(self, system: str, machine: str):
        self.write_tool("uname", f'case $1 in -s) echo {system} ;; -m) echo {machine} ;; esac')

    def env(self, **extra) -> dict:
        env = {"PATH": self.bin.as_posix(), "HOME": self.home.as_posix(), "TMPDIR": self.scratch.as_posix(),
               "TOQUE_CLI_ASSETS_URL": self.bucket.url}  # fmt: skip
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        env.update(extra)
        return env

    def install(self, *args, **extra):
        return run_sh(SCRIPT, *args, env=self.env(**extra), cwd=self.tmp)

    def leftovers(self) -> list:
        return sorted(p.name for p in self.scratch.iterdir())


class TestInstalls(InstallCase):
    def test_installs_the_binary_of_the_platform(self):
        cases = [
            ("Linux", "x86_64", "linux-amd64", "toque"),
            ("Linux", "amd64", "linux-amd64", "toque"),
            ("Linux", "aarch64", "linux-arm64", "toque"),
            ("Linux", "arm64", "linux-arm64", "toque"),
            ("Darwin", "x86_64", "darwin-amd64", "toque"),
            ("Darwin", "arm64", "darwin-arm64", "toque"),
            ("MINGW64_NT-10.0-22631", "x86_64", "windows-amd64", "toque.exe"),
            ("MSYS_NT-10.0-22631", "aarch64", "windows-amd64", "toque.exe"),  # an ARM Windows runs the amd64 one
        ]  # fmt: skip
        for system, machine, key, installed in cases:
            with self.subTest(system=system, machine=machine):
                self.bucket.publish(content=fake_binary("0.6.1") + f"# {key}\n".encode())
                self.platform(system, machine)
                target = self.tmp / f"dir-{system}-{machine}"
                result = self.install("--dir", target.as_posix())
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertIn(f"Installed toque 0.6.1 in {target.as_posix()}/{installed}", result.stdout)
                self.assertIn("toque version 0.6.1", result.stdout)
                self.assertEqual(sorted(p.name for p in target.iterdir()), [installed])
                self.assertIn(f"# {key}".encode(), (target / installed).read_bytes())
                self.assertEqual(self.leftovers(), [])

    def test_the_default_folder_is_in_the_home(self):
        self.bucket.publish()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".local/bin/toque").is_file())
        self.assertIn(f"Add {self.home.as_posix()}/.local/bin to your PATH", result.stdout)

    def test_a_binary_whose_name_has_no_version_is_downloaded_by_the_name_in_the_metadata(self):
        self.bucket.publish(names={"linux-amd64": "toque-linux-amd64"})
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_version_comes_from_the_metadata_whatever_the_order(self):
        self.bucket.publish(
            metadata='{"environment": "x",\n"binaries": {\n"linux-amd64": "toque-0.6.1-linux-amd64"\n},\n"version": "0.6.1"}'
        )
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_old_version_in_the_metadata_is_installed_from_its_own_folder(self):
        self.bucket.publish(version="0.5.9")
        self.bucket.publish(version="0.6.1", latest=False)
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertIn("Installed toque 0.5.9", result.stdout)

    def test_works_with_shasum(self):
        (self.bin / "sha256sum").unlink()
        self.wrap("shasum")
        self.bucket.publish()
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_relative_folder_is_named_in_full(self):
        self.bucket.publish()
        result = self.install("--dir", "mine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Add {self.tmp.as_posix()}/mine to your PATH", result.stdout)


class TestPath(InstallCase):
    def test_says_when_the_folder_is_not_in_the_path(self):
        self.bucket.publish()
        target = self.tmp / "d"
        result = self.install("--dir", target.as_posix())
        self.assertIn(f"Add {target.as_posix()} to your PATH", result.stdout)

    def test_says_nothing_when_the_folder_is_in_the_path(self):
        self.bucket.publish()
        target = self.tmp / "d"
        target.mkdir()
        result = self.install("--dir", target.as_posix(), PATH=f"{target.as_posix()}:{self.bin.as_posix()}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("PATH", result.stdout)
        self.assertNotIn("PATH", result.stderr)

    def test_says_when_another_toque_comes_first(self):
        self.bucket.publish()
        old = self.tmp / "old"
        old.mkdir()
        (old / "toque").write_bytes(fake_binary("0.1.0"))
        (old / "toque").chmod(0o755)
        target = self.tmp / "d"
        target.mkdir()
        path = f"{old.as_posix()}:{target.as_posix()}:{self.bin.as_posix()}"
        result = self.install("--dir", target.as_posix(), PATH=path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Another toque, {old.as_posix()}/toque, comes first in your PATH", result.stdout)
        self.assertNotIn("Add ", result.stdout)

    def test_says_nothing_of_another_toque_that_is_the_same_file(self):
        self.bucket.publish()
        target = self.tmp / "d"
        target.mkdir()
        result = self.install("--dir", target.as_posix(), PATH=f"{target.as_posix()}:{self.bin.as_posix()}")
        self.assertNotIn("comes first", result.stdout)


class TestRefuses(InstallCase):
    def refuse(self, *args, expect: str, **extra):
        """Run and check it failed, said `expect` on stderr alone, and left the folder as it was."""
        target = self.tmp / "d"
        target.mkdir(exist_ok=True)
        (target / "toque").write_bytes(b"old")
        result = self.install("--dir", target.as_posix(), *args, **extra)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(expect, result.stderr)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["toque"])
        self.assertEqual((target / "toque").read_bytes(), b"old")
        self.assertEqual(self.leftovers(), [])
        return result

    def test_a_wrong_checksum_installs_nothing(self):
        self.bucket.publish(sum_of="0" * 64)
        self.refuse(expect="checksum")

    def test_the_checksum_is_the_one_of_the_name_and_not_of_another_line(self):
        self.bucket.publish()
        sums = self.bucket.root / "cli/versions/0.6.1/SHA256SUMS"
        sums.write_text(f"{'0' * 64}  toque-0.6.1-linux-amd64\n{sha256(fake_binary())}  toque-0.6.1-linux-arm64\n")
        self.refuse(expect="checksum")

    def test_no_checksums_installs_nothing(self):
        self.bucket.publish(sums=False)
        result = self.refuse(expect="published without checksums")
        self.assertIn("later version will have them", result.stderr)

    def test_a_version_that_does_not_list_the_binary_installs_nothing(self):
        self.bucket.publish()
        (self.bucket.root / "cli/versions/0.6.1/SHA256SUMS").write_text(f"{'a' * 64}  other\n")
        self.refuse(expect="does not list toque-0.6.1-linux-amd64")

    def test_an_unknown_platform_says_so(self):
        self.bucket.publish()
        self.platform("FreeBSD", "amd64")
        self.refuse(expect="FreeBSD amd64")

    def test_an_unknown_architecture_says_so(self):
        self.bucket.publish()
        self.platform("Linux", "i686")
        self.refuse(expect="Linux i686")

    def test_a_platform_the_version_has_no_binary_for_says_so(self):
        self.bucket.publish(names={"darwin-arm64": "toque-0.6.1-darwin-arm64"})
        self.refuse(expect="no binary for linux-amd64")

    def test_a_failed_install_keeps_the_old_one(self):
        # The old one must stay when the download is complete and good, but the new one does not run here.
        self.bucket.publish(content=fake_binary(exit_code=1))
        self.refuse(expect="does not run")

    def test_a_binary_that_cannot_be_downloaded_installs_nothing(self):
        self.bucket.publish()
        (self.bucket.root / "cli/versions/0.6.1/toque-0.6.1-linux-amd64").unlink()
        self.refuse(expect="toque-0.6.1-linux-amd64")

    def test_a_server_that_does_not_answer_says_so(self):
        self.bucket.close()
        self.refuse(expect="Could not download", TOQUE_CLI_ASSETS_URL=self.bucket.url)

    def test_what_the_metadata_puts_in_an_address_is_refused(self):
        bad_versions = ["../x", "1/2", "1 2", "1?x=y", "$(id)", "", ".", "..", "-x", "1%2f2"]
        for version in bad_versions:
            with self.subTest(version=version):
                self.bucket.publish(metadata=f'{{\n"version": "{version}",\n"binaries": {{\n'
                                    f'"linux-amd64": "toque-linux-amd64"\n}}\n}}\n')  # fmt: skip
                self.refuse(expect="version")

    def test_what_the_metadata_puts_in_a_file_name_is_refused(self):
        for name in ["../toque", "a/b", "a b", "a;b", "a$b", ".hidden", "-rf", "a`b`"]:
            with self.subTest(name=name):
                self.bucket.publish(names={"linux-amd64": name})
                self.refuse(expect="binary name")

    def test_metadata_without_a_version_is_refused(self):
        self.bucket.publish(metadata='{\n"binaries": {\n"linux-amd64": "toque-linux-amd64"\n}\n}\n')
        self.refuse(expect="version")

    def test_a_metadata_that_is_not_json_is_refused(self):
        self.bucket.publish(metadata="<html>not here</html>")
        self.refuse(expect="version")

    def test_an_address_that_is_not_http_is_refused(self):
        self.refuse(expect="https://", TOQUE_CLI_ASSETS_URL="file:///etc")

    def test_a_missing_tool_is_said_before_anything(self):
        (self.bin / "curl").unlink()
        self.refuse(expect="curl")

    def test_no_checksum_tool_is_said_before_anything(self):
        (self.bin / "sha256sum").unlink()
        self.refuse(expect="sha256sum or shasum")

    def test_a_folder_that_was_not_there_is_not_left_when_it_fails(self):
        self.bucket.publish(sum_of="0" * 64)
        target = self.tmp / "new" / "deeper"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.tmp / "new").exists())

    def test_a_folder_that_was_not_there_is_not_left_when_the_binary_does_not_run(self):
        self.bucket.publish(content=fake_binary(exit_code=1))
        target = self.tmp / "new" / "deeper"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.tmp / "new").exists())

    def test_wrong_options_say_how_to_call_it(self):
        for args in (["--nope"], ["--dir"], ["--dir", ""], ["extra"]):
            with self.subTest(args=args):
                result = self.install(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Usage: install-cli.sh [--dir DIR]", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_without_a_home_and_without_a_folder_it_says_so(self):
        env = self.env()
        del env["HOME"]
        result = run_sh(SCRIPT, env=env, cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--dir", result.stderr)


class TestDownloads(InstallCase):
    def spy_curl(self):
        log = self.tmp / "curl.log"
        self.write_tool("curl", f'echo "$*" >> "{log.as_posix()}"\nexit 7')
        return log

    def test_a_redirect_cannot_go_down_to_http(self):
        log = self.spy_curl()
        self.install("--dir", (self.tmp / "d").as_posix(), TOQUE_CLI_ASSETS_URL="https://example.invalid/cli/")
        line = log.read_text().splitlines()[0]
        self.assertIn("--proto =https", line)
        self.assertIn("--proto-redir =https", line)
        self.assertIn("https://example.invalid/cli/latest/metadata.json", line)  # and the slash at the end is gone

    def test_a_test_address_in_http_is_not_forced_to_https(self):
        log = self.spy_curl()
        self.install("--dir", (self.tmp / "d").as_posix())
        self.assertNotIn("--proto", log.read_text())


@unittest.skipIf(os.name == "nt", "signals as in POSIX")
class TestInterrupt(InstallCase):
    def test_ctrl_c_removes_the_temporary_folder(self):
        # The metadata never comes: curl waits on a program that sleeps.
        self.write_tool("curl", 'sleep 30\nexit 7')
        process = subprocess.Popen(
            [SH, SCRIPT.as_posix(), "--dir", (self.tmp / "d").as_posix()],
            env=self.env(),
            cwd=self.tmp,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        deadline = time.monotonic() + 10
        while not self.leftovers() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertNotEqual(self.leftovers(), [], "the script made no temporary folder")
        os.killpg(process.pid, signal.SIGINT)
        process.communicate(timeout=20)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.tmp / "d").exists())


if __name__ == "__main__":
    unittest.main()
