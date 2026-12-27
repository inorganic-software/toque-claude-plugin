from __future__ import annotations

import hashlib
import http.server
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path

from tests.shell import LONG, SH, run_sh, start_sh, wait_until

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/toque/scripts/install-cli.sh"

# What the script may use. Each one is copied into the PATH of a run as a small wrapper, so that the run finds these
# and nothing else: not the `toque` of this machine, and only the checksum tool that a test wants.
TOOLS = ["curl", "sed", "mktemp", "mv", "cp", "rm", "rmdir", "mkdir", "chmod", "cat", "head", "tr", "cut", "cmp",
         "dirname", "grep", "sleep"]  # fmt: skip
CHECKSUM_TOOLS = ["sha256sum", "shasum"]  # a system has one of them, or both

# Git's sh.exe, which is what CI uses on Windows, puts its own tools first in the PATH: the fake `uname`, the spy `curl`
# and the missing tools of these tests are not what the script finds there. A test that needs them is skipped.
needs_posix = unittest.skipIf(os.name == "nt", "Git's sh.exe puts its own tools first in the PATH")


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
        if os.name == "nt":
            return  # Git's own tools are first in the PATH there, and Python's PATH may not have them
        for tool in TOOLS:
            self.assertTrue(self.wrap(tool), f"{tool} is not here, and the script needs it")
        self.assertTrue(any([self.wrap(tool) for tool in CHECKSUM_TOOLS]), "neither sha256sum nor shasum is here")

    def wrap(self, tool: str) -> bool:
        real = shutil.which(tool)
        if real is not None:
            self.write_tool(tool, f'exec "{Path(real).as_posix()}" "$@"')
        return real is not None

    def remove_checksum_tools(self):
        for tool in CHECKSUM_TOOLS:
            (self.bin / tool).unlink(missing_ok=True)

    def write_tool(self, name: str, body: str):
        path = self.bin / name
        path.write_bytes(f"#!/bin/sh\n{body}\n".encode())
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
    @needs_posix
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

    @needs_posix
    def test_the_default_folder_is_in_the_home(self):
        self.bucket.publish()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".local/bin/toque").is_file())
        self.assertIn(f"Add {self.home.as_posix()}/.local/bin to your PATH", result.stdout)

    @needs_posix
    def test_a_binary_whose_name_has_no_version_is_downloaded_by_the_name_in_the_metadata(self):
        self.bucket.publish(names={"linux-amd64": "toque-linux-amd64"})
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    @needs_posix
    def test_the_version_comes_from_the_metadata_whatever_the_order(self):
        self.bucket.publish(
            metadata='{"environment": "x",\n"binaries": {\n"linux-amd64": "toque-0.6.1-linux-amd64"\n},\n"version": "0.6.1"}'
        )
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    @needs_posix
    def test_an_old_version_in_the_metadata_is_installed_from_its_own_folder(self):
        self.bucket.publish(version="0.5.9")
        self.bucket.publish(version="0.6.1", latest=False)
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertIn("Installed toque 0.5.9", result.stdout)

    @needs_posix
    def test_works_with_shasum(self):
        self.remove_checksum_tools()
        if not self.wrap("shasum"):
            self.skipTest("shasum is not here")
        self.bucket.publish()
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    @needs_posix
    def test_a_relative_folder_is_named_in_full(self):
        self.bucket.publish()
        result = self.install("--dir", "mine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Add {self.tmp.as_posix()}/mine to your PATH", result.stdout)


    def test_installs_toque_exe_on_windows(self):
        # CI's Windows: the real uname and tools of Git, and the binary of the test as a toque.exe.
        if os.name != "nt":
            self.skipTest("only on Windows")
        self.bucket.publish()
        target = self.tmp / "d"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["toque.exe"])

    def test_the_binary_is_found_only_in_the_binaries_of_the_metadata(self):
        self.bucket.publish()
        self.bucket.write(
            "latest/metadata.json",
            '{\n  "other": {\n    "linux-amd64": "toque-evil",\n    "windows-amd64": "toque-evil"\n  },\n'
            '  "binaries": {\n    "linux-amd64": "toque-0.6.1-linux-amd64",\n'
            '    "windows-amd64": "toque-0.6.1-windows-amd64.exe"\n  },\n'
            '  "later": {\n    "linux-amd64": "toque-evil"\n  },\n  "version": "0.6.1"\n}\n',
        )
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_checksums_written_on_windows_or_with_no_line_end_are_read(self):
        content = fake_binary()
        for sums in [
            f"{sha256(content)}  toque-0.6.1-linux-amd64\r\n{sha256(content)}  toque-0.6.1-windows-amd64.exe\r\n",
            f"{sha256(content)} *toque-0.6.1-linux-amd64\n{sha256(content)} *toque-0.6.1-windows-amd64.exe\n",
            f"{'0' * 64}  other\n{sha256(content)}  toque-0.6.1-windows-amd64.exe\n{sha256(content)}  toque-0.6.1-linux-amd64",
            f"{sha256(content).upper()}  toque-0.6.1-linux-amd64\n{sha256(content).upper()}  toque-0.6.1-windows-amd64.exe",
        ]:
            with self.subTest(sums=sums):
                self.bucket.publish(content=content)
                (self.bucket.root / "cli/versions/0.6.1/SHA256SUMS").write_bytes(sums.encode())
                result = self.install("--dir", (self.tmp / "d").as_posix())
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_folder_with_spaces_is_installed_in(self):
        self.bucket.publish()
        target = self.tmp / "my tools" / "a b"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["toque.exe" if os.name == "nt" else "toque"])

    @needs_posix
    def test_a_backslash_in_the_temporary_folder_does_not_spoil_the_checksum(self):
        # sha256sum writes a backslash before the hash when the file name has one.
        scratch = self.tmp / "back\\slash"
        scratch.mkdir()
        self.bucket.publish()
        result = self.install("--dir", (self.tmp / "d").as_posix(), TMPDIR=scratch.as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(scratch.iterdir()), [])


class TestPath(InstallCase):
    @needs_posix
    def test_says_when_the_folder_is_not_in_the_path(self):
        self.bucket.publish()
        target = self.tmp / "d"
        result = self.install("--dir", target.as_posix())
        self.assertIn(f"Add {target.as_posix()} to your PATH", result.stdout)

    @needs_posix
    def test_says_nothing_when_the_folder_is_in_the_path(self):
        self.bucket.publish()
        target = self.tmp / "d"
        target.mkdir()
        result = self.install("--dir", target.as_posix(), PATH=f"{target.as_posix()}:{self.bin.as_posix()}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("PATH", result.stdout)
        self.assertNotIn("PATH", result.stderr)

    @needs_posix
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

    @needs_posix
    def test_says_nothing_of_another_toque_that_is_the_same_file(self):
        self.bucket.publish()
        target = self.tmp / "d"
        target.mkdir()
        result = self.install("--dir", target.as_posix(), PATH=f"{target.as_posix()}:{self.bin.as_posix()}")
        self.assertNotIn("comes first", result.stdout)


    @needs_posix
    def test_a_system_without_cmp_does_not_say_that_the_new_toque_comes_second(self):
        self.bucket.publish()
        (self.bin / "cmp").unlink()
        target = self.tmp / "d"
        target.mkdir()
        result = self.install("--dir", target.as_posix(), PATH=f"{target.as_posix()}:{self.bin.as_posix()}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("comes first", result.stdout)

    @needs_posix
    def test_a_system_without_cmp_says_nothing_of_a_toque_that_it_cannot_compare(self):
        self.bucket.publish()
        (self.bin / "cmp").unlink()
        old = self.tmp / "old"
        old.mkdir()
        (old / "toque").write_bytes(fake_binary("0.1.0"))
        (old / "toque").chmod(0o755)
        target = self.tmp / "d"
        result = self.install("--dir", target.as_posix(), PATH=f"{old.as_posix()}:{self.bin.as_posix()}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("comes first", result.stdout)

    @needs_posix
    def test_the_folder_is_compared_with_the_path_by_its_full_name(self):
        self.bucket.publish()
        for args, entry in [(["--dir", "."], f"{self.tmp.as_posix()}/"), (["--dir", "d/"], f"{self.tmp.as_posix()}//d/")]:
            with self.subTest(args=args):
                (self.tmp / "d").mkdir(exist_ok=True)
                result = self.install(*args, PATH=f"{entry}:{self.bin.as_posix()}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("PATH", result.stdout)
                self.assertNotIn("comes first", result.stdout)
                self.assertIn(f"Installed toque 0.6.1 in {self.tmp.as_posix()}", result.stdout)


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

    @needs_posix
    def test_the_checksum_is_the_one_of_the_name_and_not_of_another_line(self):
        self.bucket.publish()
        sums = self.bucket.root / "cli/versions/0.6.1/SHA256SUMS"
        sums.write_text(f"{'0' * 64}  toque-0.6.1-linux-amd64\n{sha256(fake_binary())}  toque-0.6.1-linux-arm64\n")
        self.refuse(expect="checksum")

    def test_no_checksums_installs_nothing(self):
        self.bucket.publish(sums=False)
        result = self.refuse(expect="published without checksums")
        self.assertIn("later version will have them", result.stderr)

    @needs_posix
    def test_a_version_that_does_not_list_the_binary_installs_nothing(self):
        self.bucket.publish()
        (self.bucket.root / "cli/versions/0.6.1/SHA256SUMS").write_text(f"{'a' * 64}  other\n")
        self.refuse(expect="does not list toque-0.6.1-linux-amd64")

    @needs_posix
    def test_an_unknown_platform_says_so(self):
        self.bucket.publish()
        self.platform("FreeBSD", "amd64")
        self.refuse(expect="FreeBSD amd64")

    @needs_posix
    def test_an_unknown_architecture_says_so(self):
        self.bucket.publish()
        self.platform("Linux", "i686")
        self.refuse(expect="Linux i686")

    @needs_posix
    def test_a_platform_the_version_has_no_binary_for_says_so(self):
        self.bucket.publish(names={"darwin-arm64": "toque-0.6.1-darwin-arm64"})
        self.refuse(expect="no binary for linux-amd64")

    @needs_posix
    def test_a_failed_install_keeps_the_old_one(self):
        # The old one must stay when the download is complete and good, but the new one does not run here.
        self.bucket.publish(content=fake_binary(exit_code=1))
        self.refuse(expect="does not run")

    @needs_posix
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

    @needs_posix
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

    @needs_posix
    def test_a_missing_tool_is_said_before_anything(self):
        (self.bin / "curl").unlink()
        self.refuse(expect="curl")

    @needs_posix
    def test_no_checksum_tool_is_said_before_anything(self):
        self.remove_checksum_tools()
        self.refuse(expect="sha256sum or shasum")

    def test_a_folder_that_was_not_there_is_not_left_when_it_fails(self):
        self.bucket.publish(sum_of="0" * 64)
        target = self.tmp / "new" / "deeper"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.tmp / "new").exists())

    @needs_posix
    def test_a_folder_that_was_not_there_is_not_left_when_the_binary_does_not_run(self):
        self.bucket.publish(content=fake_binary(exit_code=1))
        target = self.tmp / "new" / "deeper"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.tmp / "new").exists())
        result = self.install("--dir", f"{self.tmp.as_posix()}/other/./deeper/")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.tmp / "other").exists())

    def test_a_folder_where_toque_goes_is_refused(self):
        self.bucket.publish()
        target = self.tmp / "d"
        (target / "elsewhere").mkdir(parents=True)
        for name in ["toque.exe"] if os.name == "nt" else ["toque"]:
            with self.subTest(a="folder", name=name):
                (target / name).mkdir()
                result = self.install("--dir", target.as_posix())
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(result.stdout, "")
                self.assertIn("is a folder", result.stderr)
                self.assertIn("Choose another folder with --dir", result.stderr)
                self.assertNotIn("Remove", result.stderr)  # the folder may be the user's own work
                self.assertEqual(list((target / name).iterdir()), [])
                (target / name).rmdir()
        if os.name == "nt":
            return  # a link needs rights there
        (target / "toque").symlink_to(target / "elsewhere", target_is_directory=True)
        with self.subTest(a="link to a folder"):
            result = self.install("--dir", target.as_posix())
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("is a folder", result.stderr)
            self.assertEqual(list((target / "elsewhere").iterdir()), [])
            self.assertEqual(self.leftovers(), [])

    @needs_posix
    def test_a_folder_that_cannot_be_made_says_so_and_does_not_wait_for_ever(self):
        # What dirname does for a drive that is not there: it gives back what it was given.
        self.bucket.publish()
        self.write_tool("dirname", 'printf "%s\\n" "$1"')
        try:
            result = subprocess.run(
                [SH, SCRIPT.as_posix(), "--dir", "/nowhere/tools"],
                env=self.env(), cwd=self.tmp, capture_output=True, timeout=LONG,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            self.fail("the script waits for ever")
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot be made", result.stderr.decode())
        self.assertEqual(self.leftovers(), [])

    @needs_posix
    def test_what_a_failed_mkdir_made_is_removed(self):
        self.bucket.publish()
        real = shutil.which("mkdir")
        self.write_tool("mkdir", f'if [ "$1" = -p ]; then "{Path(real).as_posix()}" "$(dirname "$2")"; exit 1; fi\nexec "{Path(real).as_posix()}" "$@"')
        result = self.install("--dir", (self.tmp / "new" / "deeper").as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not make the folder", result.stderr)
        self.assertFalse((self.tmp / "new").exists())

    @needs_posix
    def test_no_folder_is_made_when_the_one_to_install_in_is_there(self):
        # On Windows, `mkdir -p missing/../projects` makes `missing`, with `projects` there.
        self.bucket.publish()
        self.write_tool("mkdir", f': >"{(self.tmp / "called").as_posix()}"\nexit 1')
        (self.tmp / "d").mkdir()
        result = self.install("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([path.name for path in (self.tmp / "d").iterdir()], ["toque"])
        self.assertFalse((self.tmp / "called").exists())

    def test_a_folder_with_dotdot_after_one_that_is_not_there_is_refused(self):
        # It would be checked as one folder and made as another. Not on Windows, where `missing/..` is nothing, with
        # `missing` there or not: the folder is the one that is seen, and toque goes in it.
        self.bucket.publish()
        (self.tmp / "projects" / "toque").mkdir(parents=True)
        (self.tmp / "empty").mkdir()
        before = sorted(self.tmp.iterdir())
        for name, there in (("projects", ["toque"]), ("empty", [])):
            with self.subTest(dir=f"missing/../{name}"):
                result = self.install("--dir", f"{self.tmp.as_posix()}/missing/../{name}")
                if os.name == "nt":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    there = [*there, "toque.exe"]
                else:
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("..", result.stderr)
                self.assertEqual(sorted(path.name for path in (self.tmp / name).iterdir()), there)
                self.assertEqual(self.leftovers(), [])
        self.assertEqual(sorted(self.tmp.iterdir()), before)
        self.assertEqual(list((self.tmp / "projects" / "toque").iterdir()), [])

    def test_a_dotdot_in_a_folder_that_is_there_is_resolved(self):
        self.bucket.publish(content=fake_binary(exit_code=1))
        (self.tmp / "empty").mkdir()
        (self.tmp / "other").mkdir()
        result = self.install("--dir", f"{self.tmp.as_posix()}/other/../empty")
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not run", result.stderr)
        self.assertTrue((self.tmp / "empty").is_dir())

    @needs_posix
    def test_a_folder_that_cannot_be_entered_is_named(self):
        self.bucket.publish()
        self.write_tool("mkdir", "exit 0")  # says it made it
        target = self.tmp / "ghost"
        result = self.install("--dir", target.as_posix())
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"Could not enter the folder {target.as_posix()}.", result.stderr)

    def test_wrong_options_say_how_to_call_it(self):
        for args in (["--nope"], ["--dir"], ["--dir", ""], ["extra"]):
            with self.subTest(args=args):
                result = self.install(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Usage: install-cli.sh [--dir DIR]", result.stderr)
                self.assertEqual(result.stdout, "")

    @needs_posix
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

    @needs_posix
    def test_a_redirect_cannot_go_down_to_http(self):
        log = self.spy_curl()
        self.install("--dir", (self.tmp / "d").as_posix(), TOQUE_CLI_ASSETS_URL="https://example.invalid/cli/")
        line = log.read_text().splitlines()[0]
        self.assertIn("--proto =https", line)
        self.assertIn("--proto-redir =https", line)
        self.assertIn("https://example.invalid/cli/latest/metadata.json", line)  # and the slash at the end is gone

    @needs_posix
    def test_a_test_address_in_http_is_not_forced_to_https(self):
        log = self.spy_curl()
        self.install("--dir", (self.tmp / "d").as_posix())
        self.assertNotIn("--proto", log.read_text())


@needs_posix
class TestInterrupt(InstallCase):
    def setUp(self):
        super().setUp()
        self.running = self.tmp / "running"
        # What a program does that never ends. A shell that forks has moments when a Ctrl-C does not end it.
        self.never_ends = f": >'{self.running.as_posix()}'\nexec sleep {LONG}"

    def interrupt(self, *args):
        """Start the script, and send it a Ctrl-C when it waits for the program that never ends."""
        process = start_sh(SCRIPT, *args, env=self.env(), cwd=self.tmp)
        wait_until(self.running.exists, "the program that never ends")
        os.killpg(process.pid, signal.SIGINT)
        process.communicate(timeout=LONG)
        self.assertNotEqual(process.returncode, 0)

    def test_ctrl_c_removes_the_temporary_folder(self):
        self.write_tool("curl", self.never_ends)
        self.interrupt("--dir", (self.tmp / "d").as_posix())
        self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.tmp / "d").exists())

    def test_ctrl_c_removes_the_file_that_is_staged_next_to_the_old_one(self):
        # The new binary is in the folder, checked, and its `version` never ends.
        self.bucket.publish(content=f"#!/bin/sh\n{self.never_ends}\n".encode())
        target = self.tmp / "d"
        target.mkdir()
        (target / "toque").write_bytes(b"old")
        self.interrupt("--dir", target.as_posix())
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["toque"])
        self.assertEqual((target / "toque").read_bytes(), b"old")
        self.assertEqual(self.leftovers(), [])

    def test_ctrl_c_removes_the_folder_that_was_made_for_the_staged_file(self):
        self.bucket.publish(content=f"#!/bin/sh\n{self.never_ends}\n".encode())
        target = self.tmp / "new" / "d"
        self.interrupt("--dir", target.as_posix())
        self.assertFalse((self.tmp / "new").exists())
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
