import json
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


if __name__ == "__main__":
    unittest.main()
