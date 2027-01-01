import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import release

PLUGIN_JSON = Path("plugins/toque/.claude-plugin/plugin.json")

CHANGELOG = """# Changelog

## 0.1.1 (2027-01-02)

- Second.

## 0.1.0 (2026-12-26)

- First.
"""


def make_root(version, changelog=CHANGELOG):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    manifest = root / PLUGIN_JSON
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "toque", "version": version}))
    (root / "plugins/toque/CHANGELOG.md").write_text(changelog)
    return tmp, root


class CheckTest(unittest.TestCase):
    def check(self, version, base, changed, changelog=CHANGELOG):
        tmp, root = make_root(version, changelog)
        self.addCleanup(tmp.cleanup)
        release.check(root, base, changed)

    def test_a_change_in_the_plugin_needs_a_higher_version(self):
        changed = ["plugins/toque/README.md"]
        with self.assertRaises(release.ReleaseError):
            self.check("0.1.0", "0.1.0", changed)
        self.check("0.1.1", "0.1.0", changed)
        with self.assertRaises(release.ReleaseError):
            self.check("0.0.9", "0.1.0", changed)

    def test_versions_compare_as_numbers(self):
        changelog = "## 0.10.0 (2027-02-01)\n\n- Ten.\n"
        self.check("0.10.0", "0.9.0", ["plugins/toque/README.md"], changelog)

    def test_a_change_outside_the_plugin_needs_none(self):
        self.check("0.1.0", "0.1.0", ["README.md", ".github/workflows/ci.yml"])

    def test_the_version_is_in_the_changelog(self):
        with self.assertRaises(release.ReleaseError) as caught:
            self.check("0.1.2", "0.1.1", ["plugins/toque/README.md"])
        self.assertIn("0.1.2", str(caught.exception))

    def test_the_first_release_has_no_base(self):
        self.check("0.1.0", None, ["plugins/toque/README.md"])


class ChangelogSectionTest(unittest.TestCase):
    def test_a_section_ends_at_the_next_version(self):
        section = release.changelog_section(CHANGELOG, "0.1.1")
        self.assertIn("Second.", section)
        self.assertNotIn("First.", section)
        self.assertNotIn("##", section)
        with self.assertRaises(release.ReleaseError):
            release.changelog_section(CHANGELOG, "0.1")


class PluginVersionTest(unittest.TestCase):
    def test_reads_the_manifest(self):
        tmp, root = make_root("0.3.4")
        self.addCleanup(tmp.cleanup)
        self.assertEqual(release.plugin_version(root), "0.3.4")


SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "release.py"


class CommandTest(unittest.TestCase):
    """Runs release.py in a temporary git repository."""

    def setUp(self):
        tmp, self.root = make_root("0.1.0")
        self.addCleanup(tmp.cleanup)
        self.git("init", "-q", "-b", "main")
        self.commit("first")

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=self.root, check=True, capture_output=True,
        )

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.root, capture_output=True, text=True,
        )

    def test_version_prints_the_version(self):
        result = self.run_script("version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "0.1.0")

    def test_a_base_ref_that_does_not_exist_fails(self):
        result = self.run_script("check", "--base", "origin/nowhere")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("origin/nowhere", result.stderr)

    def test_a_base_without_the_plugin_is_the_first_release(self):
        (self.root / "plugins/toque").rename(self.root / "elsewhere")
        self.commit("move the plugin away")
        (self.root / "elsewhere").rename(self.root / "plugins/toque")
        self.commit("add the plugin")
        result = self.run_script("check", "--base", "HEAD~1")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_edition_for_the_directory_needs_a_higher_version_of_its_own(self):
        edition = self.root / "directory/toque"
        (edition / ".claude-plugin").mkdir(parents=True)
        manifest = edition / ".claude-plugin/plugin.json"
        manifest.write_text(json.dumps({"name": "toque", "version": "0.1.0"}))
        (edition / "CHANGELOG.md").write_text(CHANGELOG)
        self.commit("the edition")
        self.git("branch", "base")
        (edition / "README.md").write_text("x")
        self.commit("a change with the same version")
        result = self.run_script("check", "--base", "base")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("directory/toque", result.stderr)
        manifest.write_text(json.dumps({"name": "toque", "version": "0.1.1"}))
        self.commit("its version")
        result = self.run_script("check", "--base", "base")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_file_name_with_a_space_is_one_path(self):
        self.git("branch", "base")
        (self.root / "docs").mkdir()
        (self.root / "docs/a plugins").mkdir()
        (self.root / "docs/a plugins/toque").mkdir()
        (self.root / "docs/a plugins/toque/x.md").write_text("x")
        self.commit("docs")
        result = self.run_script("check", "--base", "base")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
