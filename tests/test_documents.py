"""What the documents say that can go out of date by itself: commands, rules, links, versions and the names of the
checks. The two READMEs say the same, so what is not prose is the same in both."""

from __future__ import annotations

import fnmatch
import json
import re
import unittest
from pathlib import Path

from tests.skill_names import script_flags, unknown_names
from tests.test_skills import CAMPAIGN, SKILLS, blocks, read, rules
from tools import release

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins/toque"
ENGLISH, SPANISH = ROOT / "README.md", ROOT / "README.es.md"
SHORT = PLUGIN / "README.md"
READMES = (ENGLISH, SPANISH, SHORT)
SECURITY, CONTRIBUTING, CHANGELOG = ROOT / "SECURITY.md", ROOT / "CONTRIBUTING.md", PLUGIN / "CHANGELOG.md"
DOCUMENTS = (*READMES, SECURITY, CONTRIBUTING, CHANGELOG)

MANIFEST = json.loads(read(PLUGIN / ".claude-plugin/plugin.json"))
MARKETPLACE = json.loads(read(ROOT / ".claude-plugin/marketplace.json"))
SOURCE = MANIFEST["repository"].split("github.com/", 1)[1]
ID = f"{MANIFEST['name']}@{MARKETPLACE['name']}"

# The commands of Claude Code that the documents may show, from its documentation and `claude plugin --help`.
CLAUDE_CODE = (
    f"/plugin marketplace add {SOURCE}",
    rf"/plugin marketplace add {SOURCE}#toque--v\d+\.\d+\.\d+",
    f"/plugin install {ID}",
    "/plugin",
    "/permissions",
    "/reload-plugins",
    f"claude plugin marketplace add {SOURCE}",
    f"claude plugin install {ID}",
    f"claude plugin update {ID}",
    f"claude plugin uninstall {ID}",
    f"claude plugin marketplace remove {MARKETPLACE['name']}",
    r"claude plugin validate --strict \.",
    "claude plugin validate --strict --profile directory plugins/toque",
    "claude plugin validate --strict --profile directory directory/toque",
    "claude plugin list",
    "claude --version",
    "claude",
)


def codes(path: Path) -> list:
    """What is written as code in a document, each line of a block and each piece inside a line."""
    text = read(path)
    lines = [line.strip() for _, block in blocks(path) for line in block.splitlines()]
    prose = " ".join(re.sub(r"^( *)```.*?^\1```$", "", text, flags=re.M | re.S).split())
    return [line for line in lines if line] + re.findall(r"`([^`]+)`", prose)


def links(path: Path) -> list:
    return re.findall(r"\]\(([^)\s]+)\)", read(path)) + re.findall(r"(?<!\()\bhttps?://[^\s)>`\"]*[\w/]", read(path))


def anchors(path: Path) -> set:
    """The addresses of the titles of a document, as GitHub makes them."""
    titles = re.findall(r"^#+ (.+)$", read(path), re.M)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


class TestTheDocuments(unittest.TestCase):
    def test_the_commands_of_claude_code_are_right(self):
        shown = set()
        for path in DOCUMENTS:
            for code in codes(path):
                if re.match(r"(claude|/plugin|/permissions|/reload-plugins)\b(?!/)", code):
                    with self.subTest(path.name, code=code):
                        known = any(re.fullmatch(one, code) for one in CLAUDE_CODE)
                        self.assertTrue(known, "CLAUDE_CODE, in this test, does not have this command: is it right?")
                        shown.add(code)
        for needed in (f"/plugin marketplace add {SOURCE}", f"/plugin install {ID}", f"claude plugin update {ID}",
                       f"claude plugin uninstall {ID}"):  # fmt: skip
            self.assertIn(needed, shown)

    def test_what_they_name_of_toque_exists(self):
        contract = json.loads(read(ROOT / "tests/contract.json"))
        for path in READMES:
            with self.subTest(path.name):
                self.assertEqual(unknown_names(read(path), contract, script_flags(PLUGIN / "scripts")), [])

    def test_the_skills_are_the_ones_that_there_are(self):
        there = {path.parent.name for path in SKILLS.glob("*/SKILL.md")}
        for path in READMES:
            with self.subTest(path.name):
                self.assertEqual(set(re.findall(r"/toque:(\w+)", read(path))), there)

    def test_the_files_that_they_link_are_there(self):
        for path in DOCUMENTS:
            for link in links(path):
                with self.subTest(path.name, link=link):
                    address, _, title = link.partition("#")
                    own = f"https://github.com/{SOURCE}"
                    if address.startswith(f"{own}/blob/main/"):
                        address = address[len(f"{own}/blob/main/"):]
                        target = ROOT / address
                    elif re.match(r"\w+:", address):
                        continue
                    else:
                        target = path.parent / address if address else path
                    self.assertTrue(target.exists())
                    if title and target.suffix == ".md":
                        self.assertIn(title, anchors(target))

    def test_the_files_that_they_name_are_there(self):
        for path in DOCUMENTS:
            for code in codes(path):
                for name in re.findall(r"(?<![\w/~.])((?:tests|tools|plugins|\.github)/[\w./-]*\w/?)", code):
                    with self.subTest(path.name, name=name):
                        self.assertTrue((ROOT / name).exists())

    def test_nothing_of_a_machine_is_in_them(self):
        for path in DOCUMENTS:
            with self.subTest(path.name):
                self.assertNotRegex(read(path), r"/home/|/Users/|C:\\Users|/tmp/")
                self.assertEqual(set(re.findall(r"\b[67]\d{8}\b", read(path))) - {"600000001", "600000002"}, set())


class TestTheTwoReadmes(unittest.TestCase):
    def test_each_one_links_the_other_at_the_top(self):
        for path, other in ((ENGLISH, SPANISH), (SPANISH, ENGLISH)):
            self.assertIn(f"]({other.name})", "\n".join(read(path).splitlines()[:4]))

    def test_they_have_the_same_sections(self):
        levels = [[len(marks) for marks in re.findall(r"^(#+) ", read(path), re.M)] for path in (ENGLISH, SPANISH)]
        self.assertEqual(*levels)
        self.assertGreater(len(levels[0]), 5)

    def test_they_have_the_same_shape(self):
        """Lines of a list and of a table, in each section."""
        shapes = []
        for path in (ENGLISH, SPANISH):
            sections = re.split(r"^#+ .*$", re.sub(r"```.*?```", "", read(path), flags=re.S), flags=re.M)
            shapes.append([(len(re.findall(r"^ *(?:-|\d\.) ", text, re.M)), len(re.findall(r"^\|", text, re.M)))
                           for text in sections])  # fmt: skip
        self.assertEqual(*shapes)

    def test_they_have_the_same_commands_and_addresses(self):
        # What a person says, and the question of the hook, are in the language of each one, and are not code.
        self.assertEqual(sorted(codes(ENGLISH)), sorted(codes(SPANISH)))
        both = [sorted(link for link in links(path) if link not in (ENGLISH.name, SPANISH.name))
                for path in (ENGLISH, SPANISH)]  # fmt: skip
        self.assertEqual(*both)

    def test_they_have_the_same_numbers(self):
        self.assertEqual(*(sorted(re.findall(r"\d+(?:\.\d+)*", read(path))) for path in (ENGLISH, SPANISH)))

    def test_the_rules_to_allow_are_the_ones_of_the_skill(self):
        for path in (ENGLISH, SPANISH):
            (block,) = [text for language, text in blocks(path) if language == "json"]
            allowed = json.loads(block)["permissions"]["allow"]
            with self.subTest(path.name):
                self.assertEqual([rule.replace("PATH/", "${CLAUDE_PLUGIN_ROOT}/") for rule in allowed], rules(CAMPAIGN))
                for command in (
                    "toque sms send --template m.txt --csv r.csv", "toque sms single --to 600000001 --message hi",
                    'sh "PATH/scripts/send-campaign.sh" toque-campaigns/x', "toque sms cancel --id x --yes",
                    "toque sms check --template m.txt --csv r.csv", "toque sms messages --id x",
                ):  # fmt: skip
                    for rule in allowed:
                        self.assertFalse(fnmatch.fnmatchcase(command, rule.split("(", 1)[1][:-1]), rule)

    def test_what_sends_is_never_to_be_allowed(self):
        for path, sentence in ((ENGLISH, "**Never allow `send-campaign.sh`**"),
                               (SPANISH, "**No permitas nunca `send-campaign.sh`**")):  # fmt: skip
            with self.subTest(path.name):
                self.assertIn(sentence, read(path))
                self.assertEqual(read(path).count("send-campaign.sh"), 1)

    def test_what_the_hook_does_not_see_is_said_everywhere(self):
        for path, words in (
            (ENGLISH, ("inside a script or a program of yours", "Windows without Git for Windows")),
            (SPANISH, ("dentro de un script o de un programa tuyo", "Windows sin Git for Windows")),
            (SHORT, ("inside a script or a program of yours", "Windows without Git for Windows")),
            (SECURITY, ("inside a script or a program of yours", "Windows without Git for Windows")),
        ):
            for word in words:
                with self.subTest(path.name, word=word):
                    self.assertIn(word, " ".join(read(path).split()))

    def test_what_is_locked_is_said_as_it_is(self):
        for path, words in (
            (ENGLISH, ("They are locked", "Claude Code asks you", "only an instruction", "a slip of Claude",
                       "a script that opens the file, a copy with another name")),
            (SPANISH, ("Tienen un candado", "Claude Code te pregunta", "solo una instrucción", "un despiste de Claude",
                       "un script que abre el fichero, una copia con otro nombre")),
            (SHORT, ("a slip of Claude", "a script that opens them, nor a copy")),
            (SECURITY, ("a slip of Claude", "a script that opens a list, nor a copy")),
            (CHANGELOG, ("a slip of Claude", "a script that opens them, nor a copy")),
        ):  # fmt: skip
            for word in words:
                with self.subTest(path.name, word=word):
                    self.assertIn(word, " ".join(read(path).split()))
        for path in (ENGLISH, SPANISH):
            self.assertIn("`toque-campaigns/.sources`", read(path))
        self.assertIn('_SOURCES = ".sources"', read(PLUGIN / "scripts/recipients.py"))

    def test_the_question_is_the_one_of_the_hook(self):
        for name, path, question in (
            ("confirm-send.sh", ENGLISH, "This sends real SMS and spends credits"),
            ("confirm-send.sh", SPANISH, "Esto envía SMS reales y gasta créditos"),
            ("confirm-send.sh", SHORT, "This sends real SMS and spends credits"),
            ("confirm-send.sh", ENGLISH, "This may send real SMS and spend credits"),
            ("confirm-send.sh", SPANISH, "Esto puede enviar SMS reales y gastar créditos"),
            ("confirm-send.sh", ENGLISH, "This sends the campaign again"),
            ("confirm-send.sh", SPANISH, "Esto envía la campaña otra vez"),
            ("lock-lists.sh", ENGLISH, "This can show Claude your customers' data"),
            ("lock-lists.sh", SPANISH, "Esto puede enseñarle a Claude los datos de tus clientes"),
        ):
            with self.subTest(path.name, question=question):
                self.assertIn(question, " ".join(read(path).split()))
                self.assertIn(question, read(PLUGIN / "hooks" / name))

    def test_what_is_needed_is_what_the_scripts_ask_for(self):
        lowest = re.search(r"has to be ([\d.]+) or later", read(PLUGIN / "scripts/send-campaign.sh"))[1]
        python = re.search(r"python3 --version`, ([\d.]+) or later", read(CAMPAIGN))[1]
        terms = "https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/CLI-TERMS.txt"
        for path in (ENGLISH, SPANISH):
            for needed in (lowest, f"Python {python}", terms):
                with self.subTest(path.name, needed=needed):
                    self.assertIn(needed, read(path))


class TestTheOthers(unittest.TestCase):
    def test_the_version_is_the_first_of_the_changelog(self):
        first = re.search(r"^## (\S+) \((\d{4}-\d\d-\d\d)\)$", read(CHANGELOG), re.M)
        self.assertEqual(first[1], MANIFEST["version"])
        self.assertTrue(release.changelog_section(read(CHANGELOG), MANIFEST["version"]).strip())

    def test_the_checks_that_are_required_are_the_ones_of_ci(self):
        jobs = read(ROOT / ".github/workflows/ci.yml").split("\njobs:\n", 1)[1]
        names = set(re.findall(r"^  (\w+):$", jobs, re.M)) - {"tests"}
        names |= {f"tests ({system}, {python})"
                  for system, python in re.findall(r'\{ os: ([\w.-]+), python: "([\d.]+)" \}', jobs)}  # fmt: skip
        self.assertGreater(len(names), 5)
        shown = {code for code in codes(CONTRIBUTING) if code in names or re.match(r"tests \(", code)}
        self.assertEqual(shown, names)

    def test_the_issues_of_the_contract_are_the_ones_of_its_workflow(self):
        titles = re.findall(r'^ +title="(.+)"$', read(ROOT / ".github/workflows/contract.yml"), re.M)
        section = " ".join(read(CONTRIBUTING).split("## The contract with toque.cc", 1)[1].split("\n## ")[0].split())
        self.assertEqual(sorted(re.findall(r"\*\*(The [^*]+)\*\*", section)), sorted(titles))

    def test_how_the_checks_are_run_is_how_ci_runs_them(self):
        ci, shown = read(ROOT / ".github/workflows/ci.yml"), " ".join(codes(CONTRIBUTING))
        for command in ("-m unittest discover -s tests -t .", "claude plugin validate --strict .",
                        "claude plugin validate --strict --profile directory plugins/toque",
                        "claude plugin validate --strict --profile directory directory/toque",
                        "tools/release.py check --base"):  # fmt: skip
            with self.subTest(command):
                self.assertIn(command, ci)
                self.assertIn(command, shown)
        for name in ("TEST_SH", "TEST_TOQUE"):
            self.assertIn(name, shown)

    def test_a_problem_of_security_is_told_in_private(self):
        self.assertIn(f"https://github.com/{SOURCE}/security/advisories/new", read(SECURITY))
        self.assertIn("https://toque.cc/dashboard/apikeys", read(SECURITY))


if __name__ == "__main__":
    unittest.main()
