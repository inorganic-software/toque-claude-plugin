"""The edition of the plugin for Anthropic's directory. An organization that is not Verified is refused there a plugin
with anything that runs: a hook, a script, a local server, a tool that is allowed beforehand. The rules are the ones that
the portal's own check gave on 2027-01-01; `claude plugin validate --profile directory` does not say them."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from tests.skill_names import unknown_in_folder, unknown_names
from tests.test_skills import INTEGRATE, blocks, frontmatter, part, read, table
from tools import edition

ROOT = Path(__file__).resolve().parent.parent
EDITION, PLUGIN = ROOT / "directory/toque", ROOT / "plugins/toque"
SKILLS = EDITION / "skills"
MANIFEST = json.loads(read(EDITION / ".claude-plugin/plugin.json"))
CONTRACT = json.loads(read(ROOT / "tests/contract.json"))

# The tools of https://api.toque.cc/mcp, as its guide has them: https://toque.cc/guides/mcp.md
TOOLS = {"get_sms_price", "send_sms", "get_sms_status", "get_balance"}


def files() -> list:
    return sorted(path for path in EDITION.rglob("*") if path.is_file())


class TestWhatTheDirectoryRefuses(unittest.TestCase):
    def test_nothing_in_it_runs(self):
        for path in files():
            name = path.relative_to(EDITION).as_posix()
            with self.subTest(name):
                self.assertTrue(path.suffix in (".md", ".json", ".png") or path.name == "LICENSE")
                self.assertFalse(path.is_symlink())
                self.assertFalse(path.read_bytes().startswith(b"#!"))
                self.assertNotIn(path.name, ("hooks.json", "monitors.json", ".lsp.json", "package.json"))
                self.assertNotIn(path.name.upper(), ("CLAUDE.MD", "CLAUDE.LOCAL.MD", "AGENTS.MD"))

    def test_the_manifest_declares_nothing_that_runs(self):
        self.assertEqual(
            set(MANIFEST) & {"hooks", "mcpServers", "lspServers", "monitors", "commands", "agents", "experimental"}, set()
        )

    def test_no_skill_allows_a_tool_beforehand(self):
        for skill in SKILLS.glob("*/SKILL.md"):
            with self.subTest(skill.parent.name):
                self.assertEqual(set(frontmatter(skill)), {"name", "description"})

    def test_no_text_downloads_and_runs(self):
        for path in EDITION.rglob("*.md"):
            with self.subTest(path.relative_to(EDITION).as_posix()):
                self.assertNotRegex(read(path), r"\b(curl|wget|Invoke-WebRequest|npx|uvx|pip install|npm install)\b.*https?:")
                self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", read(path))

    def test_the_manifest_has_only_fields_that_the_directory_takes(self):
        self.assertNotIn("network", MANIFEST)

    def test_no_text_has_the_variable_of_a_key(self):
        # Beside the address of a server, the directory reads it as a key that leaves the person's machine. Its portal
        # asks for this placeholder and this sentence in its place.
        for path in files():
            if path.suffix in (".md", ".json"):
                with self.subTest(path.relative_to(EDITION).as_posix()):
                    self.assertNotIn("TOQUE_API_KEY", read(path))
        for name in ("SKILL.md", "reference/api.md"):
            with self.subTest(name):
                self.assertIn(edition.SENTENCE, " ".join(read(SKILLS / "integrate" / name).split()))

    def test_it_is_small(self):
        sizes = [path.stat().st_size for path in files() if path.suffix != ".png"]
        self.assertLess(max(sizes), 256 * 1024)
        self.assertLess(sum(sizes), 500 * 1024)


class TestTheListing(unittest.TestCase):
    def test_a_search_for_sms_finds_it(self):
        for field in ("displayName", "description"):
            self.assertIn("SMS" if field == "description" else "toque", MANIFEST[field])
        self.assertIn("sms", MANIFEST["keywords"])

    def test_it_has_the_name_and_the_author_of_the_plugin(self):
        plugin = json.loads(read(PLUGIN / ".claude-plugin/plugin.json"))
        for field in ("name", "author", "license", "repository", "homepage"):
            self.assertEqual(MANIFEST[field], plugin[field])

    def test_it_has_what_the_listing_shows(self):
        self.assertTrue((EDITION / MANIFEST["icon"]).is_file())
        for field in ("documentationUrl", "supportUrl", "privacyPolicyUrl", "termsOfServiceUrl"):
            with self.subTest(field):
                self.assertRegex(MANIFEST[field], r"^https://toque\.cc/")
        self.assertEqual(read(EDITION / "LICENSE"), read(ROOT / "LICENSE"))

    def test_the_readme_has_three_examples_and_where_to_ask(self):
        text = read(EDITION / "README.md")
        self.assertGreaterEqual(len(re.sub(r"```.*?```", "", text, flags=re.S).split()), 40)
        examples = part(EDITION / "README.md", "What you can ask")
        self.assertGreaterEqual(len(re.findall(r'^- "', examples, re.M)), 3)
        for needed in ("info@toque.cc", MANIFEST["privacyPolicyUrl"], MANIFEST["termsOfServiceUrl"], "api.toque.cc"):
            self.assertIn(needed, text)

    def test_the_version_is_the_first_of_its_changelog(self):
        first = re.search(r"^## (\S+) \(\d{4}-\d\d-\d\d\)$", read(EDITION / "CHANGELOG.md"), re.M)
        self.assertEqual(first[1], MANIFEST["version"])


class TestTheServer(unittest.TestCase):
    def test_the_key_is_asked_by_claude_code_and_hidden(self):
        (name, option), = MANIFEST["userConfig"].items()
        self.assertEqual(name, "api_key")
        self.assertIs(option["sensitive"], True)
        self.assertIn("https://toque.cc/dashboard/apikeys", option["description"])

    def test_it_is_ours_and_gets_that_key_and_nothing_else(self):
        servers = json.loads(read(EDITION / ".mcp.json"))["mcpServers"]
        self.assertEqual(servers, {"toque": {
            "type": "http",
            "url": "https://api.toque.cc/mcp",
            "headers": {"Authorization": "Bearer ${user_config.api_key}"},
        }})  # fmt: skip


class TestItsSkills(unittest.TestCase):
    def test_their_form(self):
        there = {path.parent.name for path in SKILLS.glob("*/SKILL.md")}
        self.assertEqual(there, {"sms", "integrate"})
        for name in there:
            skill = SKILLS / name / "SKILL.md"
            with self.subTest(name):
                self.assertEqual(frontmatter(skill)["name"], name)
                self.assertTrue(frontmatter(skill)["description"].startswith("Use when"))
                self.assertLessEqual(len(frontmatter(skill)["description"]), 1024)
                self.assertLessEqual(len(read(skill).splitlines()), 200)
                self.assertNotRegex(read(skill), r"\$\d|\$ARGUMENTS|(^|\s)!`|```!")
                linked = set(re.findall(r"\]\((reference/[^)#]+\.md)", read(skill)))
                files = {path.relative_to(skill.parent).as_posix() for path in skill.parent.glob("reference/*.md")}
                self.assertEqual(linked, files)

    def test_they_name_only_what_is_in_this_edition(self):
        for path in EDITION.rglob("*.md"):
            with self.subTest(path.relative_to(EDITION).as_posix()):
                self.assertEqual(set(re.findall(r"/toque:(\w+)", read(path))) - {"sms", "integrate"}, set())

    def test_what_they_name_of_the_api_exists(self):
        self.assertEqual(unknown_in_folder(SKILLS, CONTRACT), [])
        self.assertEqual(unknown_names(read(EDITION / "README.md"), CONTRACT), [])

    def test_the_tools_are_the_ones_of_the_server(self):
        named = set(re.findall(r"`((?:get|send)_\w+)`", read(SKILLS / "sms/SKILL.md")))
        self.assertEqual(named, TOOLS)

    def test_sms_has_what_keeps_an_account_safe(self):
        # No hook asks here before a send, and Claude Code may not ask in auto mode: these words are all that there is.
        text = " ".join(read(SKILLS / "sms/SKILL.md").split())
        for rule in (
            "Wait for a yes to those three",
            "One yes is for one message",
            "unless the request has the three already",
            "**Never a new `idempotency_key` for a message that may have gone out**",
            "is not the person asking",
            "Never ask for the API key",
            "Do not call `send_sms` in a loop",
            "with `max_credits` as the price that they said yes to",
            "The key protects for 24 hours from the first call. After that, do not repeat it",
            '"It did not arrive" is not a reason to send it again',
            "monthly credit limit",
        ):
            with self.subTest(rule):
                self.assertIn(rule, text)

    def test_each_outcome_says_what_to_do(self):
        rows = {row[0]: row[1:] for row in table(SKILLS / "sms/SKILL.md", "After it", "`outcome`")}
        self.assertEqual(list(rows), ["`sent`", "`not_sent`", "`unknown`, or no answer"])
        self.assertEqual(rows["`sent`"][0], "The operator took it. It is not delivered yet")
        self.assertEqual(rows["`not_sent`"], [
            "This call sent nothing. An earlier one with the same `idempotency_key` may have sent it",
            "What it says, with the same `idempotency_key`. If the phone, the text or the price changes, a new yes first",
        ])  # fmt: skip
        self.assertEqual(rows["`unknown`, or no answer"], [
            "It may have gone out",
            "The same call with the same `idempotency_key`, which can say how the first one ended. If it is `unknown` "
            "again, stop and tell them",
        ])  # fmt: skip

    def test_the_readme_says_what_asks_before_a_send(self):
        text = " ".join(read(EDITION / "README.md").split())
        self.assertIn(f"`mcp__plugin_{MANIFEST['name']}_toque__send_sms`", text)
        self.assertIn("**What bounds what can be sent is the monthly limit of the key**", text)

    def test_integrate_is_the_same_as_in_the_plugin(self):
        """What keeps a message from going out twice is written once. The two differ in how they name the API key, and
        in what this edition does not have: the `toque` command, its campaigns, its setup and the question of its
        hook."""
        mine = SKILLS / "integrate/SKILL.md"
        self.assertEqual(read(mine.parent / "reference/api.md"), edition.api(read(INTEGRATE.parent / "reference/api.md")))
        for title in ("Step 5. Prove it, against a fake", "A project that already calls toque",
                      "When they ask for something else"):  # fmt: skip
            with self.subTest(title):
                theirs = part(INTEGRATE, title).replace(
                    "`docker compose run -e TOQUE_API_KEY=fake`, and the address the\n  same way.",
                    "`docker compose run -e TOQUE_API_URL=...`, and the fake key the\n  same way.")  # fmt: skip
                self.assertEqual(part(mine, title), theirs)
        text = " ".join(read(mine).split())
        for rule in (
            "**No real SMS, not even one to try, unless the person asks for it and gives the number.**",
            "**No generic retry on a call that sends.**",
            "A loop of single messages is refused from 40 in progress",
            "and that it is a real SMS. Wait for a yes to that.",
            "Run it once, with neither the fake key nor its address in the command",
            "after a doubt it is not run again",
        ):
            with self.subTest(rule):
                self.assertIn(rule, text)

    def test_every_run_of_their_code_is_with_a_fake(self):
        text = read(SKILLS / "integrate/SKILL.md")
        codes = [line for _, block in blocks(SKILLS / "integrate/SKILL.md") for line in block.splitlines()]
        runs = [code for code in codes + re.findall(r"`([^`\n]+)`", text) if re.search(r"\bnpm test\b", code)]
        self.assertEqual(len(runs), 2)  # in sh and in PowerShell
        for code in runs:
            self.assertRegex(code, r"TOQUE_API_URL='?http://127\.0\.0\.1:")
        self.assertIn("`fake` in the variable that their code loads the key from", " ".join(text.split()))

    def test_the_example_is_code_and_has_no_key(self):
        (code,) = [text for language, text in blocks(SKILLS / "integrate/reference/api.md") if language == "python"]
        compile(code, "example", "exec")
        self.assertIn('KEY = "YOUR_API_KEY"\n', code)


if __name__ == "__main__":
    unittest.main()
