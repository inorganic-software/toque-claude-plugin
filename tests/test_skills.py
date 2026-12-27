"""The form of the skills, what `campaign` names and quotes, the example and the workflows of `integrate`, which are run
here, and the lines of `setup` that store the API key, run in a terminal as people paste them."""

from __future__ import annotations

import calendar
import contextlib
import fnmatch
import hashlib
import http.client
import http.server
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from tests.fake_api import FakeApi
from tests.shell import wait_until
from tests.test_recipients import recipients

if os.name != "nt":
    import fcntl
    import pty
    import termios

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"
SKILLS = PLUGINS / "toque/skills"
SETUP = SKILLS / "setup/SKILL.md"
CAMPAIGN = SKILLS / "campaign/SKILL.md"
INTEGRATE = SKILLS / "integrate/SKILL.md"

# Seconds for what a terminal does at once. There are many of these tests, and each one waits this long when it fails.
LIMIT = 20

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


def rules(skill: Path) -> list:
    """What a skill may run without a question, each as Claude Code reads it."""
    return re.findall(r"\w+(?:\([^)]*\))?", frontmatter(skill).get("allowed-tools", ""))


def blocks(path: Path) -> list:
    """The code blocks of a file, also the ones inside a list, each as its language and its text."""
    found = re.findall(r"^( *)```(\w*)\n(.*?)^\1```$", read(path), re.M | re.S)
    return [(language, re.sub(f"^{indent}", "", text, flags=re.M)) for indent, language, text in found]


def lines_that_store_the_key(language: str) -> str:
    found = [text for lang, text in blocks(SETUP) if lang == language and "TOQUE_API_KEY" in text and "Paste" in text]
    if len(found) != 1:
        raise AssertionError(f"setup has {len(found)} blocks of {language} that store the key, and it must have one")
    return found[0]


def counted(lines: str) -> str:
    """What the lines that store the key count of themselves: the words with one space between them, however far each
    line is from the margin, and an @ for the end of each line."""
    return " ".join(lines.replace("\n", " @ ").split())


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

    def test_what_it_may_run_without_asking_does_not_send(self):
        for skill in skills():
            for rule in rules(skill):
                self.assertRegex(rule, r"^\w+\(.+\)$", "a tool with no pattern may run anything")
                for command in (
                    "toque sms send --template m.txt --csv r.csv",
                    "toque sms single --to 600000001 --message hi",
                    "sh scripts/send-campaign.sh toque-campaigns/x",
                    'sh "${CLAUDE_PLUGIN_ROOT}/scripts/send-campaign.sh" toque-campaigns/x',
                    "curl --data @b.json https://api.toque.cc/v1/toque/sms/single",
                ):
                    with self.subTest(skill.parent.name, rule=rule, command=command):
                        self.assertFalse(fnmatch.fnmatchcase(command, rule.split("(", 1)[1][:-1]))

    def test_the_files_of_the_plugin_that_it_names_are_there(self):
        for path in SKILLS.rglob("*.md"):
            for name in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]*\w)", read(path)):
                with self.subTest(path.relative_to(SKILLS).as_posix(), name=name):
                    self.assertTrue((PLUGINS / "toque" / name).is_file())

    def test_a_reference_has_nothing_that_only_claude_code_can_fill(self):
        # Claude Code puts the plugin's folder in a SKILL.md, and Claude reads the other files as they are.
        for path in SKILLS.glob("*/reference/*.md"):
            with self.subTest(path.relative_to(SKILLS).as_posix()):
                self.assertNotIn("${CLAUDE_", read(path))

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
        text = read(SETUP)
        self.assertIn('[ -n "$TOQUE_API_KEY" ]', text)
        rules = text[text.index("## The API key never"):text.index("## Look first")]  # they name what not to run
        text = text.replace(rules, "")
        shows = (
            r"(^|[;&|]\s*)(env|printenv|set|export)\s*($|[;&|])|\becho [^|]*\$\{?TOQUE_API_KEY|^\$env:TOQUE_API_KEY$"
            r"|\b(cat|less|head|grep)\b[^|]*(toque/env|\.env\b)|Get-ChildItem Env|GetEnvironmentVariable"
        )
        for code in [text for _, text in blocks(SETUP)] + re.findall(r"`([^`\n]+)`", text):
            self.assertNotRegex(code, re.compile(shows, re.M))

    def test_it_never_has_the_key_pasted_here(self):
        text = read(SETUP)
        self.assertIn("**Never ask for it.**", text)
        self.assertNotRegex(text, r"(?i)(?<!don't )\bpaste\b[^.]*\bkey\b[^.]*\b(here|conversation|chat)\b")

    def test_the_lines_to_paste_are_not_broken_by_a_narrow_terminal(self):
        lines = [line for _, text in blocks(SETUP) for line in text.splitlines()]
        for line in lines + re.findall(r"`([^`\n]+)`", read(SETUP)):
            self.assertLessEqual(len(line), WIDEST, line)
            self.assertNotIn("\t", line, "a terminal takes a tab as a question")

    def test_the_lines_know_how_many_letters_they_have(self):
        inside = lines_that_store_the_key("sh").split("'")[1]
        self.assertIn(f"[ ${{#s}} -eq {len(counted(inside))} ]", inside)

    def test_on_windows_the_key_is_hidden_and_for_the_user_only(self):
        text = lines_that_store_the_key("powershell")
        self.assertRegex(text, r"Read-Host .* -AsSecureString\n")
        self.assertRegex(text, r"SetEnvironmentVariable\(\s*'TOQUE_API_KEY', .*, 'User'\)\n")


# What fits in one part, and in each of them when there are more: in the basic alphabet of an SMS, and in the other one.
BASIC_PARTS, OTHER_PARTS = (160, 153), (70, 67)

# The basic alphabet of an SMS, GSM 03.38, and the characters that take two places in it. The standard has `Ç` where the
# table of unicode.org has `ç`, so `ç` counts as out of it.
BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)
ESCAPED = set("^{}\\[~]|€")


def parts(message: str) -> int:
    if set(message) <= BASIC | ESCAPED:
        size, (one, each) = len(message) + sum(char in ESCAPED for char in message), BASIC_PARTS
    else:
        size, (one, each) = len(message), OTHER_PARTS
    return 1 if size <= one else -(-size // each)


class TestCampaign(unittest.TestCase):
    FOLDER = CAMPAIGN.parent / "reference"
    TEMPLATE, DATABASES, COMPLIANCE = FOLDER / "template.md", FOLDER / "databases.md", FOLDER / "compliance.md"
    FILES = (CAMPAIGN, *sorted(FOLDER.glob("*.md")))
    QUOTES_OF_THE_CLI = ("Upload ID", "missing", "Longest", "Encoding", "Progress", "job not found")

    def body(self) -> str:
        return read(CAMPAIGN).split("\n---\n", 1)[1]

    @staticmethod
    def lines(path: Path) -> list:
        """The lines of the code blocks of a file, also of the ones inside a list, each command in one."""
        found = re.findall(r"^( *)```\w*\n(.*?)^\1```$", read(path), re.M | re.S)
        return [line for _, block in found for line in block.replace("\\\n", " ").splitlines()]

    def step(self, start: str) -> str:
        """The text of a part of the skill, by how its title starts."""
        return self.body().split(f"\n## {start}", 1)[1].split("\n## ", 1)[0]

    def commands(self, script: str) -> list:
        """The arguments of each call to a script of the plugin, in a block or in a line."""
        found = []
        for path in self.FILES:
            codes = self.lines(path) + re.findall(rf"`({re.escape(script)} [^`]+)`", read(path))
            for code in codes:
                words = shlex.split(code)
                found += [words[place + 1:] for place, word in enumerate(words) if word.split("/")[-1] == script]
        return found

    def test_the_steps_are_there_and_in_order(self):
        self.assertEqual(re.findall(r"^## Step (\d)\. ", self.body(), re.M), list("123456789"))

    def test_it_sends_only_with_the_script(self):
        self.assertIn('sh "${CLAUDE_PLUGIN_ROOT}/scripts/send-campaign.sh" DIR\n', self.body())
        for path in self.FILES:
            with self.subTest(path.name):
                self.assertNotRegex(read(path), r"toque\s+sms\s+(send|single)")

    def test_every_check_leaves_the_messages_out(self):
        for path in self.FILES:
            text = self.body() if path == CAMPAIGN else read(path)
            with self.subTest(path.name):
                checks = re.findall(r"toque\s+sms\s+check(\s+\S+)?", text)
                self.assertEqual({check.strip() for check in checks} - {"--no-preview"}, set())
        self.assertIn("toque sms check --no-preview", self.body())

    def test_what_shows_the_customers_is_in_no_command(self):
        shows = (
            r"\b(cat|less|more|head|tail|grep|sed|awk|cut|sort|open)\b[^|]*(\.(csv|tsv|xlsx)|errors\.txt)\b"
            r"|sms\s+messages|--json|(?<!&& )cat DIR/count"  # the count is shown only when the client ended with 0
        )
        for path in self.FILES:
            for line in self.lines(path):
                with self.subTest(path.name, line=line):
                    self.assertNotRegex(line, shows)

    def test_it_has_the_addresses(self):
        for address in ("https://toque.cc/dashboard/bulksms", "https://toque.cc/dashboard/billing", "`/toque:setup`"):
            self.assertIn(address, self.body())

    def test_nothing_that_sends_is_among_what_it_may_run(self):
        allowed = frontmatter(CAMPAIGN)["allowed-tools"]
        self.assertNotRegex(allowed, "send|single|cancel|messages")

    def test_the_commands_are_as_they_are_allowed(self):
        # A rule is compared with the text of the command, quotes included.
        for name, files in (("recipients.py", [CAMPAIGN]), ("toque sms check", self.FILES)):
            allowed = [rule[len("Bash("):-len("*)")] for rule in rules(CAMPAIGN) if name in rule]
            self.assertEqual(len(allowed), 1)
            lines = [line.strip() for path in files for line in self.lines(path) if name in line]
            self.assertTrue(lines)
            for line in lines:
                with self.subTest(line):
                    self.assertTrue(line.startswith(allowed[0]))

    def test_a_check_that_shows_messages_is_not_allowed(self):
        # The CLI prints the first one, to go on with a check that was cut.
        for command in (
            "toque sms check --template DIR/message.txt --upload 0123456789abcdef0123456789abcdef",
            "toque sms check --json --template DIR/message.txt --csv DIR/recipients.csv",
        ):
            for rule in rules(CAMPAIGN):
                self.assertFalse(fnmatch.fnmatchcase(command, rule.split("(", 1)[1][:-1]), rule)

    def test_the_script_takes_every_example(self):
        parser, used = recipients._parser(), set()
        for words in self.commands("recipients.py"):
            with self.subTest(words):
                used.add(parser.parse_args(words).command)
        self.assertEqual(used, {"init", "inspect", "build", "split"})
        # Without them, `build` takes another sheet, and the rows that a filter hides.
        for step, command, flags in (
            ("Step 3", "inspect", ["--sheet"]), ("Step 4", "build", ["--sheet", "--skip-hidden"]),
        ):  # fmt: skip
            for flag in flags:
                with self.subTest(step, flag=flag):
                    self.assertIn(f"`{flag}", self.step(step))
            words = next(words for words in self.commands("recipients.py") if words[0] == command)
            parser.parse_args([*words, "--sheet", "Enero", *flags[1:]])
        for words in self.commands("send-campaign.sh"):
            with self.subTest(words):
                self.assertRegex(" ".join(words), r"^DIR(/\S+)?( --upload ID)?( --again)?$")

    def test_what_it_quotes_is_what_they_say(self):
        text = " ".join(" ".join(map(read, self.FILES)).split())
        plugin = PLUGINS / "toque"
        sources = {
            plugin / "scripts/recipients.py": (
                "To check first", "Columns of recipients.csv", ".lock", "(the others: ", "may have been sent",
            ),
            plugin / "scripts/send-campaign.sh": (
                "not-confirmed", "failed", ".lock", "was sent already", "may be running",
            ),
            plugin / "hooks/confirm-send.sh": (
                "This sends real SMS and spends credits", "Esto envía SMS reales y gasta créditos",
            ),
            SKILLS.parent.parent.parent / "tests/fake_api.py": ("Large Campaigns Unavailable",),
        }  # fmt: skip
        for path, quotes in sources.items():
            for quote in quotes:
                with self.subTest(path.name, quote=quote):
                    self.assertIn(quote, text)
                    self.assertIn(quote, read(path))
        if os.environ.get("TEST_TOQUE"):
            toque = Path(os.environ["TEST_TOQUE"]).read_bytes()
            for quote in self.QUOTES_OF_THE_CLI:
                self.assertTrue(quote.encode() in toque, quote)
        for quote in self.QUOTES_OF_THE_CLI:
            self.assertIn(f"`{quote}", text)

    def test_the_names_of_the_columns_are_the_ones_of_the_script(self):
        rows = re.findall(r"^\| `([^`]+)` \| `\{\{\.(\w+)\}\}`", read(self.TEMPLATE), re.M)
        self.assertIn(("fecha_entrega", "FechaEntrega"), rows)
        for header, name in rows:
            with self.subTest(header):
                self.assertEqual(recipients.template_name(header), name)

    def test_the_letters_are_the_ones_of_the_alphabet(self):
        text = read(self.TEMPLATE)
        for start, right in (("- One place: ", BASIC), ("- Two places: ", ESCAPED)):
            line = re.search(f"^{start}(.*(?:\n  .*)*)", text, re.M)[1]
            letters = set("".join(re.findall(r"`([^`]+)`", line))) - {" "}
            self.assertTrue(letters)
            self.assertEqual(letters - right, set())
        line = re.search(r"^- Not in it: (.*(?:\n  .*)*)", text, re.M)[1]
        out = set("".join(re.findall(r"`([^`]+)`", line))) - {" "}
        self.assertLessEqual(set("áíóúÁÍÓÚ"), out)
        self.assertEqual(out & (BASIC | ESCAPED), set())

    def test_the_examples_have_the_length_that_it_says(self):
        found = re.findall(
            r"^```text\n(.+)\n```\n\nWith (.+): (\d+) characters, (\d) parts?\.$", read(self.TEMPLATE), re.M
        )
        self.assertGreaterEqual(len(found), 3)
        for message, said, characters, how_many in found:
            values = dict(re.findall(r"`(\w+)=([^`]*)`", said))
            with self.subTest(message):
                shown = re.sub(r"\{\{\.(\w+)\}\}", lambda name: values[name[1]], message)
                self.assertEqual((len(shown), parts(shown)), (int(characters), int(how_many)))

    def test_the_law_is_there_with_its_articles(self):
        text = read(self.COMPLIANCE)
        for name in ("LSSI", "art. 20", "art. 21", "BOE-A-2002-13758", "LOPDGDD", "art. 23", "BOE-A-2018-16673",
                     "not legal advice"):  # fmt: skip
            self.assertIn(name, text)
        for name in ("LSSI", "art. 21", "not legal advice"):
            self.assertIn(name, self.body())

    def test_each_database_has_its_query_and_no_password(self):
        text = read(self.DATABASES)
        self.assertIn("SELECT", text)
        self.assertNotRegex(text, r"PGPASSWORD|MYSQL_PWD|SQLCMDPASSWORD|--password|\s-p\S|\s-P\s|://[^/\s]*:[^/\s]*@")
        for client in ("psql", "mysql", "sqlite3", "bq", "sqlcmd"):
            with self.subTest(client):
                exports, counts = self.queries(client)
                for command in exports:
                    self.assertRegex(command, r"(>|-o|--output=)\s*DIR/source\.[ct]sv")
                # An error can quote a customer's value: psql gives its code, and the others write it in a file.
                for command in exports + counts:
                    self.assertRegex(command, r"VERBOSITY=sqlstate|2>&1|2> DIR/errors\.txt|-o DIR/source\.csv")

    def queries(self, client: str) -> tuple:
        """The commands that export with a client, and the ones that count. A dry run has no data."""
        lines = [line for line in self.lines(self.DATABASES) if re.search(rf"(^|\s){client}\s", line)]
        exports = [line for line in lines if "query.sql" in line and "--dry_run" not in line]
        counts = [line for line in lines if "count.sql" in line]
        self.assertTrue(exports and counts)
        return exports, counts

    def test_what_keeps_things_safe_is_there(self):
        exports, counts = 0, 1
        for client, which, needed in (
            ("psql", exports, "PGOPTIONS='-c default_transaction_read_only=on'"),
            ("psql", counts, "PGOPTIONS='-c default_transaction_read_only=on'"),
            ("psql", exports, "-v ON_ERROR_STOP=1"),
            ("psql", counts, "-v ON_ERROR_STOP=1"),  # without it, an error ends with 0
            ("psql", exports, "-v VERBOSITY=sqlstate"),
            ("psql", counts, "-v VERBOSITY=sqlstate"),
            ("mysql", exports, "--init-command='SET SESSION TRANSACTION READ ONLY'"),
            ("mysql", counts, "--init-command='SET SESSION TRANSACTION READ ONLY'"),
            ("sqlite3", exports, " -readonly "),
            ("sqlite3", counts, " -readonly "),
            ("bq", exports, " --max_rows="),
            ("sqlcmd", exports, " -b "),
            ("sqlcmd", counts, " -b "),
        ):
            with self.subTest(client, which=("export", "count")[which], needed=needed):
                for command in self.queries(client)[which]:
                    self.assertIn(needed, command)

    def test_a_campaign_that_does_not_pass_its_check_is_there(self):
        self.assertIn("does not pass its check", frontmatter(CAMPAIGN)["description"])
        start = " ".join(self.step("Where to start").split())
        case = start.split("- It does not pass its check: ", 1)[1].split(" - ", 1)[0]
        for words in ("step 5", "which row", "`recipients.csv`, not you", "**their own file**", "you build again"):
            self.assertIn(words, case)
        self.assertIn("do not get round a refusal", " ".join(self.step("Four rules").split()))

    def test_the_wait_is_one_that_claude_code_takes(self):
        text = " ".join(self.step("When a send does not end well").split())
        self.assertIn("`sleep 60` alone, in the background (`run_in_background`), and look again when it ends", text)

    def test_an_empty_amount_is_not_zero(self):
        # In SQLite, printf('%.2f', NULL) is 0.00.
        formula = re.search(r"CASE WHEN total IS NULL THEN '' ELSE [^`]* END", " ".join(read(self.DATABASES).split()))
        self.assertTrue(formula)
        with sqlite3.connect(":memory:") as database:
            query = f"SELECT {formula[0]} FROM (SELECT NULL AS total UNION ALL SELECT 1234.5)"
            rows = database.execute(query).fetchall()
        database.close()
        self.assertEqual(rows, [("",), ("1234,50",)])

    def test_its_numbers_are_the_ones_of_the_plugin(self):
        sender = read(PLUGINS / "toque/scripts/send-campaign.sh")
        text, template = " ".join(map(read, self.FILES)), read(self.TEMPLATE)
        self.assertEqual(set(re.findall(r"\b(\d{6,}) bytes", text)), {str(recipients.MAX_REQUEST_BYTES)})
        self.assertIn(f"{recipients.MAX_MESSAGE_CHARS} characters", template)
        self.assertIn(f"{re.search('need message.txt ([0-9]+)', sender)[1]} bytes", template)
        lowest = re.search(r"has to be ([\d.]+) or later", sender)[1]
        self.assertEqual(re.findall(r"`toque version`, which must be ([\d.]+) or later", self.body()), [lowest])
        rows = re.findall(r"^\| (All in|One or more out of) .* \| (\d+) \| (\d+) \|$", template, re.M)
        self.assertEqual(
            rows, [("All in", *map(str, BASIC_PARTS)), ("One or more out of", *map(str, OTHER_PARTS))]
        )
        self.assertIn(f"from {BASIC_PARTS[0]} characters to {OTHER_PARTS[0]}", " ".join(self.body().split()))

    @unittest.skipUnless(shutil.which("pgrep"), "pgrep is not here")
    def test_a_send_that_is_still_at_work_is_seen(self):
        look = re.search(r"`(pgrep -f '[^`]+')`", self.body())[1]
        command = "import sys, time; print(flush=True); time.sleep(600)"
        for words, seen in (
            (["sh", "/plugin/scripts/send-campaign.sh", "DIR"], True),
            (["toque", "sms", "send", "--template", "DIR/message.txt"], True),  # what is left when the script is killed
            (["toque", "sms", "list"], False),
        ):
            with self.subTest(words):
                process = subprocess.Popen([sys.executable, "-c", command, *words], stdout=subprocess.PIPE)
                try:
                    process.stdout.readline()
                    shell = subprocess.Popen(["sh", "-c", f"{look}; :"], stdout=subprocess.PIPE, text=True)
                    found = [int(line) for line in shell.communicate()[0].split()]
                finally:
                    process.kill()
                    process.wait()
                    process.stdout.close()
                self.assertEqual(process.pid in found, seen)
                self.assertNotIn(shell.pid, found)  # the shell has the pattern in its own command line

    def test_the_clean_up_deletes_only_what_the_skill_makes(self):
        command = next(line for line in self.lines(CAMPAIGN) if line.startswith("find DIR"))
        made = ["recipients.csv", "rejected.csv", "sample.csv", "source.csv", "source.tsv", "count.txt", "errors.txt",
                "part-1/recipients.csv", "test-1/recipients.csv"]  # fmt: skip
        kept = ["message.txt", "sent.txt", "query.sql", "part-1/sent.txt", "clientes.csv", "a.tsv", "a.xlsx"]
        names = shlex.split(command.replace("\\(", "").replace("\\)", ""))
        patterns = [names[place + 1] for place, word in enumerate(names) if word == "-name"]
        for name in made + kept:
            with self.subTest(name):
                deleted = any(fnmatch.fnmatchcase(name.split("/")[-1], pattern) for pattern in patterns)
                self.assertEqual(deleted, name in made)


class Answer:
    """What the API does with a request: what it answers, and whether the message, or the campaign, goes out. With no
    status it closes the connection, or says nothing until the client has gone. `kept` is what it answers from then on
    to the same key."""

    def __init__(self, status=None, body="", sends=False, after=None, silent=False, kept=None, location=None):
        self.status, self.body, self.sends, self.after, self.silent = status, body, sends, after, silent
        self.kept, self.location = kept or (OK if sends else None), location


def error(status: int, code: str, **more) -> Answer:
    body = {"type": f"https://api.toque.cc/errors/{code}", "title": code, "status": status, "detail": "of a test"}
    return Answer(status, json.dumps(body), **more)


OK = Answer(200, json.dumps({"success": True, "messageId": "msg-1", "creditsRemaining": 9}))
SENT = Answer(200, OK.body, sends=True)
NOT_KNOWN = Answer(200, json.dumps({"success": False, "messageId": "", "creditsRemaining": 0, "error": "not known"}))
PAGE = "<html><h1>Service Unavailable</h1></html>"

# For each row of the table of `integrate` on a single message, by its first cell: what the API does with the first
# request, how many requests reach it until the message has a last state, and how many messages go out.
ROWS = {
    "200, `success: true`": [(SENT, 1, 1), (Answer(200, '{"success": true}', sends=True), 1, 1)],
    "200, `success: false`": [(NOT_KNOWN, 1, 0)],
    "400": [(error(400, "invalid-request"), 1, 0)],
    "401": [(error(401, "unauthorized"), 2, 1)],
    "402": [(error(402, "insufficient-credits"), 2, 1)],
    "409": [(error(409, "idempotency-key-in-progress", after="5", sends=True), 2, 1)],
    "422 `message-refused`": [(error(422, "message-refused"), 1, 0)],
    "422 `idempotency-key-reused`": [(error(422, "idempotency-key-reused"), 1, 0)],
    "429": [
        (error(429, "too-many-sends", after="600"), 2, 1),
        (error(429, "too-many-sends", after="Wed, 21 Oct 2026 07:28:00 GMT"), 2, 1),
    ],
    "500": [
        (error(500, "sms-send-failed", sends=True, kept=NOT_KNOWN), 1, 1),
        (error(500, "internal-error"), 1, 0),
    ],
    "503 with a `type`": [
        (error(503, "operator-unavailable", after="5"), 2, 1),
        (error(503, "credit-check-unavailable"), 2, 1),
        (error(503, "idempotency-check-unavailable"), 2, 1),
    ],
    "503 with no `type`": [(Answer(503, PAGE), 1, 0), (Answer(503, PAGE, sends=True, after="1"), 1, 1)],
    "504, or anything else": [
        (Answer(504, PAGE, sends=True), 1, 1),
        (Answer(502, PAGE), 1, 0),
        (Answer(200, PAGE), 1, 0),
        (Answer(200, "[]"), 1, 0),
        (Answer(429, PAGE), 1, 0),
        (Answer(200, '{"type": 5}'), 1, 0),
        (Answer(302, location="/elsewhere"), 1, 0),
    ],
    "No answer: a timeout, a cut connection": [
        (Answer(sends=True), 2, 1),
        (Answer(sends=True, silent=True), 2, 1),
        (Answer(), 2, 1),
    ],
}

CREATED = Answer(202, sends=True)

# The same for the table on a campaign: what the API does with the first request that creates it, the state that is left
# at once, and whether the code may make that request again by itself.
CAMPAIGN_ROWS = {
    "202": ([CREATED], "created", "No"),
    "400, 401, 404, 409, 413": (
        [error(400, "invalid-template"), error(401, "unauthorized"), error(409, "campaign-conflict"), Answer(413)],
        "refused", "No",
    ),
    "408, 429 or 503, with a `type`": (
        [error(408, "request-too-slow"), error(429, "campaign-already-sending", after="300"),
         error(503, "limits-unavailable")],
        "pending", "Yes",
    ),
    "500 with a `type`": ([error(500, "internal-error"), error(500, "credit-check-failed")], "refused", "No"),
    "504 `campaign-unconfirmed`": (
        [error(504, "campaign-unconfirmed", sends=True, location=True),
         error(504, "campaign-unconfirmed", location=True)],
        "sending", "No",
    ),
    "No answer, or any other with no `type`": (
        [Answer(sends=True), Answer(), Answer(503, PAGE, sends=True), Answer(429, PAGE), Answer(504, PAGE, sends=True),
         Answer(500, PAGE)],
        "sending", "No",
    ),
}  # fmt: skip

BUSY, SLOW = error(503, "limits-unavailable"), error(408, "request-too-slow")
TAKEN, LOST = Answer(sends=True), Answer()
UNCONFIRMED = error(504, "campaign-unconfirmed", sends=True, location=True)

# The table on a campaign from an upload: the state that is left by the first request, and by one that repeats it.
UPLOAD_ROWS = {
    "202": ([CREATED], "created", "created"),
    "408, 429, 503, 504, no answer, or any with no `type`": (
        [SLOW, error(429, "campaign-already-sending", after="300"), BUSY, UNCONFIRMED, TAKEN, LOST, Answer(502, PAGE)],
        "sending", "sending",
    ),
    "Any other": (
        [error(400, "no-credits"), error(401, "unauthorized"), error(409, "campaign-conflict"),
         error(500, "internal-error")],
        "refused", "unconfirmed",
    ),
}  # fmt: skip

# The table of the look, with the first answer to the creation and what the look finds.
LOOK_ROWS = {
    "Its `href`: 200, or a 503 `status-unavailable`": (UNCONFIRMED, "created"),
    "Its `href`: 404": (error(504, "campaign-unconfirmed", location=True), "unconfirmed"),
    "No `href`, and one in the list that can be this one": (TAKEN, "created"),
    "No `href`, and none in the list": (LOST, "unconfirmed"),
    "Any other answer, or none": (TAKEN, "sending"),
}


class KeyedApi(http.server.ThreadingHTTPServer):
    """An API that keeps each message by its key, as the one of toque does, and makes a campaign each time that it is
    asked to. What it has no order for, it sends."""

    daemon_threads = True

    def __init__(self, *orders):
        super().__init__(("127.0.0.1", 0), KeyedHandler)
        self.orders, self.lock, self.closing = list(orders), threading.Lock(), threading.Event()
        self.requests, self.messages, self.kept, self.reads = [], [], {}, []
        self.creations, self.campaigns, self.blind, self.clock = 0, [], 0, time.time
        self.checks, self.uploads = [], {}  # what the checks answer, in order, and the campaign of each upload
        self.look = lambda: None  # what a test looks at while a request is here
        self.url = f"http://127.0.0.1:{self.server_port}"

    def __enter__(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.closing.set()
        self.shutdown()
        self.server_close()


class KeyedHandler(http.server.BaseHTTPRequestHandler):
    server: KeyedApi

    def log_message(self, *args):
        pass

    def do_GET(self):
        api, name = self.server, self.path.rsplit("/", 1)[-1]
        with api.lock:
            api.reads.append(self.headers["Authorization"])
            if api.blind:
                api.blind -= 1
                return self.reply(error(500, "internal-error"))
            found = [campaign for campaign in api.campaigns if campaign["id"] == name]
            if name == "bulk":
                return self.reply(Answer(200, json.dumps({"items": api.campaigns})))
            if "/check/" in self.path:
                return self.reply(Answer(200, json.dumps({"state": "completed", "check": self.right(int(name))})))
        self.reply(Answer(200, json.dumps(found[0])) if found else error(404, "not-found"))

    @staticmethod
    def right(messages: int) -> dict:
        return {"valid": True, "creditsMissing": 0, "totalMessages": messages}

    def do_PUT(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply(Answer(400 if self.headers["Authorization"] else 200))

    def campaign(self, body: dict):
        api, upload = self.server, body.get("user_data_upload_id")
        if self.path.endswith("/uploads"):
            upload = f"{len(api.uploads) + 1:032x}"
            api.uploads[upload] = None
            address = f"{api.url}/storage/{upload}"
            return self.reply(Answer(201, json.dumps({"uploadId": upload, "uploadUrl": address})))
        if self.path.endswith("/check"):
            if api.checks:
                return self.reply(api.checks.pop(0))
            if api.uploads.get(upload):
                return self.reply(error(400, "upload-file-gone"))  # its campaign has read it
            href = json.dumps({"href": f"{self.path}/{body['messages']}"})
            return self.reply(Answer(202, href) if upload else Answer(200, json.dumps(self.right(body["messages"]))))
        api.look()
        with api.lock:
            api.creations += 1
            answer = api.orders.pop(0) if api.orders else CREATED
            made = api.uploads.get(upload)  # an upload makes one campaign, however many times it is asked for
            number = made or f"sms-bulk-{api.creations:016x}-00000000"
            if answer.sends and not made:
                now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(api.clock()))
                api.campaigns.append({"id": number, "createdAt": now, "totalMessages": body["messages"]})
                if upload:
                    api.uploads[upload] = number
        body = json.dumps({"href": f"{self.path}/{number}"}) if answer.status == 202 else answer.body
        location = f"{self.path}/{number}" if answer.location else None
        self.reply(Answer(answer.status, body, after=answer.after, location=location))

    def do_POST(self):
        api, key = self.server, self.headers["X-Idempotency-Key"]
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "/sms/bulk" in self.path:
            return self.campaign(body)
        with api.lock:
            api.look()
            api.requests.append((self.path, self.headers["Authorization"], key, body))
            answer = api.kept.get(key) or (api.orders.pop(0) if api.orders else SENT)
            if answer.sends:
                api.messages.append(body)
            if answer.kept:
                api.kept[key] = answer.kept
        if answer.silent:
            api.closing.wait(LIMIT)
        self.reply(answer)

    def reply(self, answer: Answer):
        if answer.status is None:
            return
        self.send_response(answer.status)
        for name, value in (("Retry-After", answer.after), ("Location", answer.location)):
            if value:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(answer.body.encode())))
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(answer.body.encode())


def part(path: Path, title: str) -> str:
    return read(path).split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


def table(path: Path, title: str, start: str = "What came back") -> list:
    """The rows of a table under a title, each as its cells. Its first line starts so."""
    lines = re.search(rf"^\| {start} \|(?:.*\n)(?:^\|.*\n)+", part(path, title), re.M)[0].splitlines()
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


class TestIntegrate(unittest.TestCase):
    API, CI = INTEGRATE.parent / "reference/api.md", INTEGRATE.parent / "reference/cli-and-ci.md"
    FILES = (INTEGRATE, API, CI)

    def test_it_has_what_the_rules_need(self):
        for path, names in (
            (INTEGRATE, ("https://api.toque.cc/openapi.yaml", "`/toque:setup`", "`/toque:campaign`")),
            (self.API, ("X-Idempotency-Key", "Retry-After", "/v1/toque/sms/bulk/check",
                        "/v1/toque/sms/single/history")),
            (self.CI, ("workflow_dispatch", "--no-preview", "--discard", "`pull_request_target`",
                       "https://github.com/inorganic-software/toque-campanas-plantilla")),
        ):  # fmt: skip
            for name in names:
                with self.subTest(path.name, name=name):
                    self.assertIn(name, read(path))

    def test_what_is_not_an_answer_of_the_api_is_said_for_every_table(self):
        self.assertIn("**An answer with no `type` is not the API's**", part(self.API, "The request"))

    def test_the_error_types_that_it_names_are_the_ones_of_the_contract(self):
        contract = json.loads(read(PLUGINS.parent / "tests/contract.json"))
        text = part(self.API, "A single message") + part(self.API, "A campaign")
        named = set(re.findall(r"[` ]([a-z]+(?:-[a-z]+)+)`", text))
        self.assertEqual(named, set(contract["error_types"]))

    def test_what_claude_runs_has_a_fake_key_and_an_address_of_this_machine(self):
        runs = 0
        for path in self.FILES:
            codes = [line for _, block in blocks(path) for line in block.splitlines()]
            for code in codes + re.findall(r"`([^`\n]+)`", read(path)):
                if re.search(r"(TOQUE_API_URL|CLI_API_ENDPOINT)=\S", code):
                    with self.subTest(path.name, code=code):
                        runs += 1
                        self.assertRegex(code, r"TOQUE_API_KEY='?fake\b")
                        self.assertRegex(code, r"(TOQUE_API_URL|CLI_API_ENDPOINT)='?http://127\.0\.0\.1:\d+")
        self.assertGreaterEqual(runs, 2)

    def test_every_run_of_their_code_is_with_a_fake(self):
        rules = part(INTEGRATE, "Five rules")
        block = re.findall(r"^( *)```sh\n(.*?)^\1```$", rules, re.M | re.S)
        self.assertEqual(len(block), 1)
        for path in self.FILES:
            codes = [line for _, text in blocks(path) for line in text.splitlines()]
            for code in codes + re.findall(r"`([^`\n]+)`", read(path)):
                if re.search(r"\b(npm|pytest|go) test\b|\bpytest\b", code):
                    with self.subTest(path.name, code=code):
                        self.assertRegex(code, r"TOQUE_API_KEY='?fake\b.*TOQUE_API_URL='?http://127\.0\.0\.1:")
        self.assertIn("npm test", block[0][1])

    def test_the_rules_with_no_test_of_their_own_are_there(self):
        # Each one is a mistake that sends twice or gives the key away, and that nothing here can run.
        for path, rules in (
            (INTEGRATE, (
                "run nothing that can reach a send",
                "Print the address that the code is going to use",
                "No generic retry on a call that sends",
            )),
            (self.API, (
                "Never a new key for a message whose end is not known",
                "24 hours after the first request toque forgets the key",
                "It follows no redirect",
                "It goes on only if `valid` is `true`, `creditsMissing` is 0",
                "**The row is written first**, `pending`, with a unique `name` such as",
                "Only the cron writes it",
                "Who changes no row stops",
                "The code never creates it again after a 504 or after no answer",
                "The parts are fixed, and written in one transaction, before the first one is created",
                "once, on a new connection, and with a limit of time well under those 600 seconds",
                "but for a 202, which is always written",
                "It creates nothing, and a row in `sending` never goes back to `pending` by itself",
                "An upload makes one campaign",
                "a check that has to be made again takes the same one",
                "It stops 23 hours after `asked_at`",
                "With any other, as the 401 of a key that was revoked, the campaign is `refused` at once",
                "**It is said once, and it is not lost.**",
                "a table of its own, unique by what it is of (the `event`, or the `name` and the `due`)",
                "Who can write that row tells, and who cannot says nothing",
                "in a transaction that ends when it was told",
                "All that is told in one turn goes in one email, with its list",
                "**Somebody is told** of each one that is `refused` or `unconfirmed`",
                "of one that an hour after its `due` is still `pending` or `sending`",
                "of a night that an hour after its time has no row",
                "of one that was only found in the list",
                "It is `refused` if `unanswered` is 0, and `unconfirmed` if not",
                "HttpURLConnection", "`-Dsun.net.http.retryPost=false`", "`CURLOPT_FRESH_CONNECT`", "`net/http`",
                "takes the request and closes",
            )),
            (self.CI, (
                "Never `pull_request_target`",
                "They exist only in the environment",
                "GitHub Free has no environments",
            )),
        ):  # fmt: skip
            text = " ".join(read(path).split())
            for rule in rules:
                with self.subTest(path.name, rule=rule):
                    self.assertIn(rule, text)

    def test_its_numbers_and_its_quotes_are_right(self):
        text = " ".join(" ".join(map(read, self.FILES)).split())
        self.assertEqual(set(re.findall(r"\b(\d{6}) bytes", text)), {str(recipients.MAX_REQUEST_BYTES)})
        lowest = re.search(r"has to be ([\d.]+) or later", read(PLUGINS / "toque/scripts/send-campaign.sh"))[1]
        self.assertEqual(re.findall(r"`toque` ([\d.]+) or later", text), [lowest])
        for quote in ("not confirmed", "Please try again later"):
            with self.subTest(quote):
                self.assertIn(f"`{quote}`", text)
                if os.environ.get("TEST_TOQUE"):
                    self.assertTrue(quote.encode() in Path(os.environ["TEST_TOQUE"]).read_bytes())

    def test_claude_code_changes_nothing_of_its_code(self):
        for path in self.FILES:
            with self.subTest(path.name):
                self.assertNotRegex(read(path), r"\$\d|\$ARGUMENTS")


class TestTheExampleOfIntegrate(unittest.TestCase):
    """The example of `integrate`, against each row of its own table."""

    EVENT, PHONE, TEXT = "order 1042 shipped", "600000001", "Tu pedido 1042 ha salido."

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.now = Path(folder.name), 1_800_000_000.0

    @contextlib.contextmanager
    def shop(self, *orders):
        """The API, the example with that API, and a new database with one message that has to go out."""
        self.file = self.folder / f"{len(list(self.folder.iterdir()))}.db"
        with KeyedApi(*orders) as api:
            example = self.start(api)
            if any(order.silent for order in orders):
                example["TIMEOUT"] = 0.5
            with self.database() as db:
                db.execute(example["TABLE"])
                self.add(example, db)
                yield api, example, db

    def start(self, api: KeyedApi, key: str = "fake") -> dict:
        """The example as a program that has just started, with a clock that the test moves."""
        code = [text for language, text in blocks(TestIntegrate.API) if language == "python"]
        self.assertEqual(len(code), 1)
        env = {"TOQUE_API_URL": api.url, "TOQUE_API_KEY": key, "no_proxy": "*"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        names = {}
        exec(compile(code[0], "example", "exec"), names)
        names["time"], names["TIMEOUT"] = mock.Mock(time=lambda: self.now), LIMIT
        return names

    @contextlib.contextmanager
    def database(self):
        db = sqlite3.connect(self.file)
        try:
            yield db
        finally:
            db.close()

    def row(self) -> dict:
        with self.database() as db:
            db.row_factory = sqlite3.Row
            return dict(db.execute("SELECT * FROM sms").fetchone())

    def add(self, example: dict, db, event: str = EVENT) -> bool:
        with db:
            return example["add"](db, event, self.PHONE, self.TEXT)

    def turn(self, example: dict, db) -> None:
        """One turn of the timer. A 401 stops it with an error, for a person."""
        try:
            example["send_pending"](db)
        except RuntimeError as stopped:
            self.assertIn("API key", str(stopped))

    def test_every_row_of_the_table_has_its_case(self):
        self.assertEqual([row[0] for row in table(TestIntegrate.API, "A single message")], list(ROWS))

    def test_it_does_what_the_table_says(self):
        for name, _, state, again in table(TestIntegrate.API, "A single message"):
            for number, (order, requests, messages) in enumerate(ROWS[name]):
                with self.subTest(name, number=number), self.shop(order) as (api, example, db):
                    self.turn(example, db)
                    self.assertEqual(f"`{self.row()['state']}`", state)
                    self.assertEqual(re.match(r"\w+", again)[0], "Yes" if requests > 1 else "No")
                    if requests > 1:
                        after = int(order.after) if (order.after or "").isdecimal() else 1
                        self.assertGreaterEqual(self.row()["next_try"], self.now + after)
                    for _ in range(10):  # and nothing more goes out, however long it runs
                        self.now = max(self.now + 60, self.row()["next_try"])
                        self.turn(example, db)
                    self.assertEqual((len(api.requests), len(api.messages)), (requests, messages))
                    self.assertEqual(len({(key, str(body)) for _, _, key, body in api.requests}), 1)
                    self.assertEqual(self.row()["state"], "sent" if requests > 1 else state.strip("`"))

    def test_the_key_is_on_disk_before_the_request(self):
        with self.shop() as (api, example, db):
            seen = []
            api.look = lambda: seen.append(self.row())
            self.turn(example, db)
            path, key_of_the_api, key, body = api.requests[0]
            self.assertEqual(len(seen), 1)
            self.assertEqual([seen[0][name] for name in ("state", "key", "first_try")], ["pending", key, self.now])
            self.assertEqual((path, key_of_the_api), ("/v1/toque/sms/single", "Bearer fake"))
            self.assertEqual(body, {"phoneNumber": self.PHONE, "message": self.TEXT})
            self.assertRegex(key, r"^[0-9a-f-]{36}$")

    def test_a_process_that_dies_half_way_sends_it_once(self):
        for taken in (False, True):
            with self.subTest(taken=taken), self.shop(Answer(sends=taken)) as (api, example, db):
                ask = example["ask"]

                def dies(*args):
                    ask(*args)
                    raise KeyboardInterrupt

                example["ask"] = dies
                self.assertRaises(KeyboardInterrupt, example["send_pending"], db)
                self.assertEqual(self.row()["state"], "pending")
                self.turn(self.start(api), db)
                self.assertEqual((self.row()["state"], len(api.messages)), ("sent", 1))

    def test_an_event_that_comes_twice_is_one_message(self):
        with self.shop() as (api, example, db):
            for _ in range(2):  # a webhook that arrives again, a second click
                self.turn(example, db)
                self.assertFalse(self.add(example, db), "it wrote nothing, and has to say so")
            self.turn(example, db)
            self.assertEqual((len(api.requests), len(api.messages)), (1, 1))
            self.assertTrue(self.add(example, db, self.EVENT + ", again 1"))  # a person sends it again
            self.turn(example, db)
            self.assertEqual(len(api.messages), 2)

    def test_two_timers_at_once_are_one_message(self):
        def timer():
            with self.database() as db:
                example["send_pending"](db)

        with self.shop() as (api, example, _):
            both = threading.Event()
            api.look = lambda: both.wait(LIMIT)
            timers = [threading.Thread(target=timer) for _ in range(2)]
            for number, thread in enumerate(timers, 1):
                thread.start()
                wait_until(lambda: self.row()["tries"] == number, "its request", LIMIT)
            both.set()
            for thread in timers:
                thread.join(LIMIT)
            self.assertEqual((self.row()["state"], len(api.requests), len(api.messages)), ("sent", 2, 1))

    def test_with_no_answer_it_stops_before_the_api_forgets_the_key(self):
        for wait, requests in ((60, 6), (5 * self.HOUR, 5), (24 * self.HOUR, 1)):  # between two turns of the timer
            with self.subTest(wait):
                self.assertEqual(self.asked_until_it_ends([Answer()] * 90, wait)[:2], ("unconfirmed", requests))

    HOUR = 3600

    def asked_until_it_ends(self, orders: list, wait: int) -> tuple:
        """The last state of a message, how many requests it had, and its last answer."""
        with self.shop(*orders) as (api, example, db):
            times = []
            api.look = lambda: times.append(self.now)
            for _ in range(90):
                self.turn(example, db)
                self.now += wait
            self.assertLess(times[-1] - times[0], 24 * self.HOUR)
            return self.row()["state"], len(times), self.row()["answer"]

    def test_what_surely_did_not_go_out_does_not_end_in_doubt(self):
        no_credits, busy = error(402, "insufficient-credits"), error(429, "too-many-sends", after="1")
        for name, orders, wait, state, requests in (
            ("no credits in the whole day", [no_credits] * 90, 60 * 20, "refused", 23),
            ("credits after some hours", [no_credits] * 9, 60 * 20, "sent", 10),
            ("always busy", [busy] * 90, 60, "refused", 6),
            ("no answer, and then busy", [Answer()] + [busy] * 90, 60, "unconfirmed", 6),
            ("no answer, and then no credits", [Answer()] + [no_credits] * 90, 60 * 20, "unconfirmed", 24),
        ):
            with self.subTest(name):
                last, count, answer = self.asked_until_it_ends(orders, wait)
                self.assertEqual((last, count), (state, requests))
                if state == "refused":
                    self.assertRegex(answer, "^4(02|29) ")  # whoever looks sees why

    def test_no_error_shows_the_key(self):
        with KeyedApi() as api:
            self.assertEqual(self.start(api, "not-a-real-key\r\n")["HEADERS"]["Authorization"], "Bearer not-a-real-key")
            for key in ("not-a-real\nkey", "not-a-real key", "not-a-real-ke\u00fd", " "):
                with self.subTest(key), self.assertRaises(SystemExit) as stopped:
                    self.start(api, key)
                self.assertIn("TOQUE_API_KEY", str(stopped.exception))
                self.assertNotIn("not-a-real", str(stopped.exception))

    def test_the_key_goes_to_no_other_address(self):
        with KeyedApi() as other:
            for status in (301, 302, 303, 307, 308):
                order = Answer(status, location=f"{other.url}/v1/toque/sms/single")
                with self.subTest(status), self.shop(order) as (api, example, db):
                    self.turn(example, db)
                    self.assertEqual((self.row()["state"], len(api.requests)), ("unconfirmed", 1))
            self.assertEqual((other.reads, other.requests), ([], []))

    def test_an_odd_answer_does_not_stop_the_ones_behind(self):
        odd = (error(429, "too-many-sends", after="soon"), Answer(200, "null"), Answer(200, '{"success": true}'))
        for order in odd:
            with self.subTest(order.body), self.shop(order) as (api, example, db):
                self.add(example, db, "order 1043 shipped")
                self.turn(example, db)
                self.assertEqual((len(api.requests), len(api.messages)), (2, 1))


class Died(BaseException):
    """The process that was sending ends here, as with a kill."""


class Campaigns:
    """The rules of `integrate` on a campaign, as a project would have them. It is written by hand from `api.md`: its
    states, its tables and who is told, with the two UPDATE of the text itself. **If a rule of the text changes, this
    has to change by hand too.**"""

    TABLE = """CREATE TABLE IF NOT EXISTS campaigns (name TEXT PRIMARY KEY, state TEXT DEFAULT 'pending', due REAL,
        next_try REAL DEFAULT 0, asked_at REAL, tries INTEGER DEFAULT 0, messages INTEGER, upload_id TEXT, href TEXT,
        answer TEXT)"""
    TOLD = "CREATE TABLE IF NOT EXISTS told (name TEXT, due REAL, what TEXT, UNIQUE (name, due, what))"
    SQL = "".join(text for language, text in blocks(TestIntegrate.API) if language == "sql")
    TAKE, SEND_IT = re.findall(r"^UPDATE campaigns [^;]*", SQL, re.M)
    STEPS = ("written", "checked", "taken", "asked", "answered")
    HOUR = 3600

    def __init__(self, url: str, file: Path, clock, told: list, dies_at: str = "", large: bool = False):
        self.url, self.clock, self.dies_at, self.large = url + "/v1/toque/sms/bulk", clock, dies_at, large
        self.people, self.most, self.told, self.mail_fails = 2, 100, told, 0
        self.db = sqlite3.connect(file, timeout=LIMIT, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute(self.TABLE)
        self.db.execute(self.TOLD)

    def step(self, name: str) -> None:
        if name == self.dies_at:
            raise Died(name)

    def call(self, url: str, body=None, method=None):
        """The status, the end of the `type`, the headers and the body, or None with no answer."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(url, json.dumps(body).encode() if body else None, method=method)
        try:
            try:
                answer = opener.open(request, None, LIMIT)
            except urllib.error.HTTPError as error:
                answer = error
            with answer:
                status, headers, text = answer.status, answer.headers, answer.read()
        except (OSError, http.client.HTTPException):
            return None
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        return status, body.get("type", "").rsplit("/", 1)[-1], headers, body

    def change(self, name: str, was: str, **values) -> None:
        names = ", ".join(f"{column} = ?" for column in values)
        self.db.execute(f"UPDATE campaigns SET {names} WHERE name = ? AND state = ?", (*values.values(), name, was))

    def row(self, name: str) -> dict:
        return dict(self.db.execute("SELECT * FROM campaigns WHERE name = ?", (name,)).fetchone())

    def cron(self, name: str) -> None:
        """The cron of the night: the only one that writes a row."""
        self.db.execute("INSERT OR IGNORE INTO campaigns (name, due) VALUES (?, ?)", (name, self.clock()))
        self.step("written")
        self.timer()

    def timer(self, nights=()) -> None:
        """Each minute. `nights` are the names that there have to be by now, each with its time."""
        rows = self.db.execute(
            "SELECT * FROM campaigns WHERE state IN ('pending', 'sending') AND next_try <= ?", (self.clock(),)
        )
        for row in rows.fetchall():
            too_late = self.clock() - row["due"] > 6 * self.HOUR
            if row["state"] == "pending" and too_late:
                self.change(row["name"], "pending", state="refused")
            elif row["state"] == "pending":
                self.create(row["name"], row["upload_id"])
            elif row["upload_id"] and not too_late and self.clock() - row["asked_at"] < 23 * self.HOUR:
                self.db.execute("UPDATE campaigns SET tries = tries + 1 WHERE name = ?", (row["name"],))
                self.ask(row["name"], row["messages"], row["upload_id"])
            else:
                self.look(row)
        news = []
        for name, due in nights:
            there = self.db.execute("SELECT 1 FROM campaigns WHERE name = ?", (name,)).fetchone()
            if not there and self.clock() - due > self.HOUR:
                news.append((name, due, "no row"))
        for row in self.db.execute("SELECT * FROM campaigns").fetchall():
            if row["state"] in ("refused", "unconfirmed"):
                news.append((row["name"], row["due"], row["state"]))
            elif row["state"] == "created" and row["answer"] == "found in the list":
                news.append((row["name"], row["due"], row["href"]))
            elif row["state"] != "created" and self.clock() - row["due"] > self.HOUR:
                news.append((row["name"], row["due"], "still " + row["state"]))
        self.tell(news)

    def tell(self, news: list) -> None:
        """One email with a line for each thing whose row this can write. The rows stay only if it was sent."""
        with contextlib.suppress(ConnectionError):
            self.db.execute("BEGIN IMMEDIATE")
            try:
                write = "INSERT OR IGNORE INTO told VALUES (?, ?, ?)"
                lines = [f"{name}: {what}" for name, due, what in news
                         if self.db.execute(write, (name, due, what)).rowcount]  # fmt: skip
                if lines:
                    if self.mail_fails:
                        self.mail_fails -= 1
                        raise ConnectionError("no mail")
                    self.told.append("\n".join(lines))
                self.db.execute("COMMIT")
            except ConnectionError:
                self.db.execute("ROLLBACK")
                raise

    def create(self, name: str, upload) -> None:
        if self.large and not upload:
            answer = self.call(self.url + "/uploads", {"sizeBytes": 300_000})
            upload = answer[3]["uploadId"]
            assert self.call(answer[3]["uploadUrl"], "the file", "PUT")[0] == 200
            self.change(name, "pending", upload_id=upload)
        body = {"messages": self.people, **({"user_data_upload_id": upload} if upload else {})}
        answer = self.call(self.url + "/check", body)
        if answer and answer[0] == 202:
            answer = self.call(f"http://{self.url.split('/')[2]}{answer[3]['href']}")
        if not answer or answer[0] in (408, 429) or answer[0] >= 500:
            return self.change(name, "pending", next_try=self.clock() + 60)
        check = answer[3].get("check", answer[3])
        if answer[0] != 200 or not check["valid"] or check["creditsMissing"] or check["totalMessages"] > self.most:
            return self.change(name, "pending", state="refused")
        self.step("checked")
        values = {"name": name, "now": self.clock(), "messages": check["totalMessages"], "upload": upload}
        if self.db.execute(self.TAKE, values).rowcount:
            self.step("taken")
            self.ask(name, check["totalMessages"], upload)

    def ask(self, name: str, messages: int, upload) -> None:
        """The request that creates it, the first one or, with an upload, one more."""
        body = {"messages": messages, **({"user_data_upload_id": upload} if upload else {})}
        answer = self.call(self.url, body)
        self.step("asked")
        if answer and answer[0] == 202:  # whatever the row says by now
            href = answer[3]["href"]
            self.db.execute("UPDATE campaigns SET state = 'created', href = ? WHERE name = ?", (href, name))
        else:
            self.change(name, "sending", **self.after(answer, self.row(name)["tries"], upload))
        self.step("answered")

    def after(self, answer, tries: int, upload) -> dict:
        soon = self.clock() + 60
        if answer is None:
            return {"next_try": soon}
        status, code, headers, _ = answer
        if code and status in (408, 429, 503):
            soon = self.clock() + int(headers["Retry-After"] or 60)
            return {"next_try": soon, **({} if upload else {"state": "pending" if tries < 6 else "refused"})}
        if status == 413 or code and status in (400, 401, 404, 409, 500):
            return {"state": "unconfirmed" if upload and tries > 1 else "refused"}
        return {"next_try": soon, "href": headers["Location"]}

    def look(self, row: dict) -> None:
        address = f"http://{self.url.split('/')[2]}{row['href']}" if row["href"] else self.url
        answer = self.call(address)
        if answer and (answer[0] == 200 or answer[1] == "status-unavailable"):
            href = row["href"] or self.in_the_list(answer[3]["items"], row)
            found = "found in the list" if href and not row["href"] else row["answer"]
            self.change(row["name"], "sending", state="created" if href else "unconfirmed", href=href, answer=found)
        elif answer and answer[0] == 404:
            self.change(row["name"], "sending", state="unconfirmed")
        else:
            self.change(row["name"], "sending", next_try=self.clock() + 60)

    def in_the_list(self, items: list, row: dict):
        others = {href for (href,) in self.db.execute("SELECT href FROM campaigns WHERE name != ?", (row["name"],))}
        for item in items:
            href = f"/v1/toque/sms/bulk/{item['id']}"
            when = calendar.timegm(time.strptime(item["createdAt"], "%Y-%m-%dT%H:%M:%SZ"))
            same = item["totalMessages"] in (None, row["messages"])
            if same and href not in others and when >= row["asked_at"] - 300:
                return href
        return None

    def send_it(self, name: str) -> None:
        """What a person does, once they have looked."""
        self.db.execute(self.SEND_IT, {"name": name, "now": self.clock()})


class TestACampaignOfIntegrate(unittest.TestCase):
    """The rules on a campaign, run: whatever the API answers, wherever a process dies, one campaign and no more."""

    NAME = "reminders 2026-12-26"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.now = Path(folder.name), 1_800_000_000.0

    @contextlib.contextmanager
    def night(self, *orders, large: bool = False):
        self.file, self.large, self.told = self.folder / f"{len(list(self.folder.iterdir()))}.db", large, []
        with KeyedApi(*orders) as api:
            api.clock = lambda: self.now
            with self.process(api) as code:
                yield api, code

    @contextlib.contextmanager
    def process(self, api: KeyedApi, dies_at: str = ""):
        code = Campaigns(api.url, self.file, lambda: self.now, self.told, dies_at, self.large)
        try:
            yield code
        finally:
            code.db.close()

    def at_once(self, api: KeyedApi, do, dies_at: str = "") -> None:
        """Two processes, each with its own connection to the database, do the same. The first one can die."""
        ready, failed = threading.Barrier(2), []

        def one(dies_at):
            try:
                with self.process(api, dies_at) as code:
                    ready.wait(LIMIT)
                    do(code)
            except Died:
                pass
            except BaseException as error:
                failed.append(error)

        both = [threading.Thread(target=one, args=(at,)) for at in (dies_at, "")]
        for thread in both:
            thread.start()
        for thread in both:
            thread.join(LIMIT * 2)
        self.assertEqual(failed, [])

    def later(self, api: KeyedApi, minutes: int = 40) -> None:
        for _ in range(minutes // 5):
            self.now += 300
            self.at_once(api, lambda code: code.timer())

    def test_the_table_is_the_one_that_runs_here(self):
        rows = [
            (name, state.strip("`"), re.search(r"\w+", again)[0])
            for name, _, state, again in table(TestIntegrate.API, "A campaign")
        ]
        self.assertEqual(rows, [(name, state, again) for name, (_, state, again) in CAMPAIGN_ROWS.items()])
        for start, expected in (("With an upload, what came back", UPLOAD_ROWS), ("What the look finds", LOOK_ROWS)):
            rows = [[row[0], *(re.match("`(.*?)`", cell)[1] for cell in row[1:])]
                    for row in table(TestIntegrate.API, "A campaign", start)]  # fmt: skip
            self.assertEqual(rows, [[name, *states] for name, (_, *states) in expected.items()])

    def test_the_text_takes_the_row_with_one_change(self):
        self.assertIn("state = 'pending'", Campaigns.TAKE.split("WHERE", 1)[-1])
        self.assertIn("state = 'unconfirmed'", Campaigns.SEND_IT.split("WHERE", 1)[-1])

    def test_each_answer_leaves_its_state_and_one_campaign(self):
        for name, (orders, state, again) in CAMPAIGN_ROWS.items():
            for number, order in enumerate(orders):
                with self.subTest(name, number=number), self.night(order) as (api, code):
                    code.cron(self.NAME)
                    self.assertEqual(code.row(self.NAME)["state"], state)
                    if order.after:
                        self.assertEqual(code.row(self.NAME)["next_try"], self.now + int(order.after))
                    self.later(api)
                    looked_for = "created" if order.sends else "unconfirmed"
                    last = {"pending": "created", "sending": looked_for}.get(state, state)
                    self.assertEqual(code.row(self.NAME)["state"], last)
                    self.assertEqual(len(api.campaigns), last == "created")
                    self.assertEqual(api.creations, 2 if again == "Yes" else 1)

    def test_two_machines_and_a_death_at_each_step_make_one_campaign(self):
        for orders, _, _ in CAMPAIGN_ROWS.values():
            for number, order in enumerate(orders):
                for dies_at in ("", *Campaigns.STEPS):
                    case = {"answer": order.body[:60], "number": number, "dies_at": dies_at}
                    with self.subTest(**case), self.night(order) as (api, code):
                        self.at_once(api, lambda code: code.cron(self.NAME), dies_at)
                        self.later(api)
                        self.assertLessEqual(len(api.campaigns), 1)
                        self.assertNotIn(code.row(self.NAME)["state"], ("pending", "sending"))
                        if api.campaigns:
                            self.assertEqual(code.row(self.NAME)["state"], "created")

    def test_a_row_is_left_free_while_it_waits(self):
        with self.night(error(429, "campaign-already-sending", after="3000")) as (api, code):
            code.cron(self.NAME)
            self.later(api, 45)
            self.assertEqual((code.row(self.NAME)["state"], api.creations), ("pending", 1))
            self.later(api, 10)
            self.assertEqual((code.row(self.NAME)["state"], len(api.campaigns)), ("created", 1))

    def test_what_is_always_busy_ends(self):
        with self.night(*[error(429, "campaign-already-sending")] * 50) as (api, code):
            code.cron(self.NAME)
            self.later(api, 120)
            self.assertEqual((code.row(self.NAME)["state"], api.creations), ("refused", 6))

    def test_a_person_sends_it_again_and_it_is_one_more_request(self):
        # The second one has no answer either, and the `Location` of the first one is of no campaign.
        first = error(504, "campaign-unconfirmed", location=True)
        for second in (CREATED, Answer(sends=True), Answer()):
            with self.subTest(second.status, sends=second.sends), self.night(first, second) as (api, code):
                code.cron(self.NAME)
                self.later(api)
                self.assertEqual((code.row(self.NAME)["state"], api.creations), ("unconfirmed", 1))
                self.at_once(api, lambda code: code.send_it(self.NAME))
                self.later(api)
                if second.sends:  # a second click changes nothing
                    self.at_once(api, lambda code: code.send_it(self.NAME))
                self.later(api)
                self.assertEqual((api.creations, len(api.campaigns)), (2, int(second.sends)))
                self.assertEqual(code.row(self.NAME)["state"], "created" if second.sends else "unconfirmed")

    def test_a_request_that_is_still_at_work_is_left_alone(self):
        def another_machine():
            self.now += 120
            with self.process(api) as other:
                other.timer()
                seen.append(other.row(self.NAME)["state"])

        with self.night() as (api, code):
            seen, api.look = [], another_machine
            code.cron(self.NAME)
            self.assertEqual((seen, api.reads), (["sending"], []))
            self.assertEqual((code.row(self.NAME)["state"], api.creations), ("created", 1))

    def test_a_process_that_stopped_for_long_still_says_that_it_was_created(self):
        def another_machine():
            self.now += 700
            with self.process(api) as other:
                other.timer()
                seen.append(other.row(self.NAME)["state"])

        with self.night() as (api, code):
            seen, api.look = [], another_machine
            code.cron(self.NAME)
            self.assertEqual((seen, code.row(self.NAME)["state"]), (["unconfirmed"], "created"))
            self.at_once(api, lambda code: code.send_it(self.NAME))
            self.later(api)
            self.assertEqual(len(api.campaigns), 1)

    def test_each_thing_that_the_look_finds_leaves_its_state(self):
        for name, (order, state) in LOOK_ROWS.items():
            with self.subTest(name), self.night(order) as (api, code):
                code.cron(self.NAME)
                self.assertEqual(code.row(self.NAME)["state"], "sending")
                api.blind = int(state == "sending")
                self.now += 60
                code.timer()
                self.assertEqual((code.row(self.NAME)["state"], api.creations), (state, 1))
                # Another system can have made what is only in the list: somebody has to look at it.
                found = f"{self.NAME}: /v1/toque/sms/bulk/{api.campaigns[0]['id']}" if api.campaigns else ""
                self.assertEqual(found in self.told, name.startswith("No `href`, and one"))

    def test_each_answer_with_an_upload_leaves_its_state(self):
        for name, (orders, first, repeated) in UPLOAD_ROWS.items():
            for number, order in enumerate(orders):
                for before, state in (([], first), ([LOST], repeated), ([TAKEN], repeated), ([BUSY], repeated)):
                    with self.subTest(name, number=number, before=len(before)):
                        with self.night(*before, order, large=True) as (api, code):
                            code.cron(self.NAME)
                            for _ in before:
                                self.now += 60
                                code.timer()
                            self.assertEqual(code.row(self.NAME)["state"], state)
                            self.later(api)
                            self.assertEqual(len(api.uploads), 1)
                            self.assertLessEqual(len(api.campaigns), 1)
                            last = "created" if state == "sending" else state
                            self.assertEqual(code.row(self.NAME)["state"], last)

    def test_an_upload_makes_one_campaign_wherever_a_process_dies(self):
        refused = error(500, "internal-error")
        for orders in (
            [], [TAKEN, BUSY], [UNCONFIRMED, BUSY], [TAKEN, SLOW], [TAKEN, refused], [LOST, BUSY, TAKEN, BUSY],
        ):  # fmt: skip
            # One machine alone sees each answer in its order, and two at once hide some of them from each other.
            for machines, dies_at in ((1, ""), *((2, step) for step in ("", *Campaigns.STEPS))):
                with self.subTest([order.status for order in orders], machines=machines, dies_at=dies_at):
                    with self.night(*orders, large=True) as (api, code):
                        if machines == 1:
                            code.cron(self.NAME)
                            self.minutes_go_by(api, 40)
                        else:
                            self.at_once(api, lambda code: code.cron(self.NAME), dies_at)
                            self.later(api)
                        state = code.row(self.NAME)["state"]
                        self.assertIn(state, ("created", "unconfirmed") if refused in orders else ("created",))
                        self.assertEqual(len(api.campaigns), 1)

    def test_a_check_that_is_made_again_leaves_no_more_files_waiting(self):
        with self.night(large=True) as (api, code):
            api.checks = [BUSY] * 20
            code.cron(self.NAME)
            self.minutes_go_by(api, 30)
            self.assertEqual((code.row(self.NAME)["state"], len(api.uploads)), ("created", 1))

    def test_a_person_sends_a_large_one_with_the_list_of_now(self):
        with self.night(LOST, error(500, "internal-error"), large=True) as (api, code):
            code.cron(self.NAME)
            self.minutes_go_by(api, 5)
            self.assertEqual(code.row(self.NAME)["state"], "unconfirmed")
            code.send_it(self.NAME)
            self.minutes_go_by(api, 5)
            self.assertEqual((code.row(self.NAME)["state"], len(api.uploads), len(api.campaigns)), ("created", 2, 1))

    def test_an_upload_is_not_asked_for_when_it_makes_no_sense_any_more(self):
        for order, state in ((LOST, "unconfirmed"), (TAKEN, "created")):
            with self.subTest(state), self.night(order, *[BUSY] * 500, large=True) as (api, code):
                code.cron(self.NAME)
                self.later(api, 6 * 60)
                self.assertEqual(code.row(self.NAME)["state"], "sending")
                self.later(api, 10)
                asked = api.creations
                self.later(api, 60)
                self.assertEqual((code.row(self.NAME)["state"], api.creations), (state, asked))

    def minutes_go_by(self, api: KeyedApi, minutes: int, nights=()) -> None:
        """One timer alone, each minute. The emails that it sends go in `told`."""
        with self.process(api) as code:
            for _ in range(minutes):
                self.now += 60
                code.timer(nights)

    def test_somebody_is_told_once_of_what_did_not_go_out(self):
        for name, checks, orders, news in (
            ("the key is revoked", [error(401, "unauthorized")] * 500, [], ["refused"]),
            ("the check says no", [Answer(200, '{"valid": false}')], [], ["refused"]),
            ("refused", [], [error(400, "invalid-template")], ["refused"]),
            ("always busy", [], [BUSY] * 6, ["refused"]),
            ("in doubt", [], [LOST], ["unconfirmed"]),
            ("the check cannot be made", [BUSY] * 500, [], ["still pending", "refused"]),
            ("it went out", [], [], []),
        ):
            with self.subTest(name), self.night(*orders) as (api, code):
                api.checks = checks
                code.cron(self.NAME)
                self.minutes_go_by(api, 7 * 60)
                self.assertEqual(self.told, [f"{self.NAME}: {what}" for what in news])
                self.assertEqual(code.row(self.NAME)["state"], news[-1] if news else "created")

    def test_a_check_that_can_never_be_made_ends_at_once(self):
        for status, code_of_it in ((400, "invalid-request"), (401, "unauthorized"), (413, "request-too-large")):
            with self.subTest(status), self.night() as (api, code):
                api.checks = [error(status, code_of_it)]
                code.cron(self.NAME)
                self.assertEqual((code.row(self.NAME)["state"], len(self.told)), ("refused", 1))

    def test_a_death_leaves_nobody_without_knowing(self):
        with self.night(error(400, "invalid-template")) as (api, _), self.process(api, "answered") as dies:
            self.assertRaises(Died, dies.cron, self.NAME)
            self.minutes_go_by(api, 5)
            self.assertEqual(self.told, [f"{self.NAME}: refused"])

    def test_a_night_with_no_row_is_told_and_only_the_cron_writes_it(self):
        with self.night() as (api, code):
            nights = [(self.NAME, self.now)]
            self.minutes_go_by(api, 60, nights)
            self.assertEqual(self.told, [])
            self.minutes_go_by(api, 60, nights)
            self.assertEqual(self.told, [f"{self.NAME}: no row"])
            self.assertEqual(api.creations, 0)
            self.at_once(api, lambda code: code.cron(self.NAME))  # it runs again, late, and twice
            self.assertEqual((code.row(self.NAME)["state"], len(api.campaigns)), ("created", 1))

    def test_each_failure_of_what_a_person_sends_again_is_told(self):
        lost = [LOST, LOST]
        for hours in (0, 5, 30):  # also when they come the next day: it is not too late, as a person sends it
            with self.subTest(hours=hours), self.night(*lost) as (api, code):
                code.cron(self.NAME)
                self.minutes_go_by(api, 10)
                self.assertEqual(self.told, [f"{self.NAME}: unconfirmed"])
                self.now += hours * 3600
                code.send_it(self.NAME)
                self.minutes_go_by(api, 90)
                self.assertEqual(self.told, [f"{self.NAME}: unconfirmed"] * 2)
                self.assertEqual(api.creations, 2)

    def test_one_that_still_goes_on_and_then_ends_in_doubt_is_told_twice(self):
        with self.night(LOST, *[BUSY] * 500, large=True) as (api, code):
            code.cron(self.NAME)
            self.minutes_go_by(api, 8 * 60)
            self.assertEqual(self.told, [f"{self.NAME}: still sending", f"{self.NAME}: unconfirmed"])

    def test_what_is_told_in_one_turn_is_one_email(self):
        with self.night() as (api, code):
            api.checks = [error(401, "unauthorized")] * 5
            names = [f"{self.NAME}, part {number} of 5" for number in range(1, 6)]
            code.db.executemany("INSERT INTO campaigns (name, due) VALUES (?, ?)", [(n, self.now) for n in names])
            self.minutes_go_by(api, 5)
            self.assertEqual(self.told, ["\n".join(f"{name}: refused" for name in names)])

    def test_two_timers_tell_it_once(self):
        with self.night(LOST) as (api, code):
            nights = [("another night", self.now)]
            code.cron(self.NAME)
            for _ in range(20):
                self.now += 300
                self.at_once(api, lambda code: code.timer(nights))
            self.assertEqual(sorted(self.told), ["another night: no row", f"{self.NAME}: unconfirmed"])

    def test_what_could_not_be_told_is_told_in_the_next_turn(self):
        with self.night(error(400, "invalid-template")) as (api, code):
            code.mail_fails = 2
            code.cron(self.NAME)
            code.timer()
            self.assertEqual(self.told, [])
            code.timer()
            code.timer()
            self.assertEqual(self.told, [f"{self.NAME}: refused"])

    def test_a_look_that_fails_is_no_answer(self):
        with self.night(Answer(sends=True)) as (api, code):
            code.cron(self.NAME)
            api.blind = 3
            for _ in range(3):
                self.now += 60
                code.timer()
                self.assertEqual(code.row(self.NAME)["state"], "sending")
            self.now += 60
            code.timer()
            self.assertEqual((code.row(self.NAME)["state"], api.creations), ("created", 1))

    def test_the_campaign_of_another_row_is_not_this_one(self):
        with self.night(CREATED, Answer()) as (api, code):
            code.cron("offers")
            code.cron(self.NAME)
            self.later(api)
            self.assertEqual((code.row(self.NAME)["state"], len(api.campaigns)), ("unconfirmed", 1))

    def test_too_many_people_are_no_campaign(self):
        with self.night() as (api, code):
            code.people = 101
            code.cron(self.NAME)
            self.assertEqual((code.row(self.NAME)["state"], api.creations), ("refused", 0))


def steps(workflow: str) -> list:
    """What each `run` of a workflow runs, by indentation: there is no YAML parser in the standard library."""
    found = re.findall(r"^( *)(?:- )?run: (?:\|\n((?:\1 {2,}.*\n|\n)+)|(.+)\n)", workflow, re.M)
    return ["\n".join(line.strip() for line in block.splitlines()) if block else line for _, block, line in found]


@unittest.skipUnless(sys.platform == "linux", "the jobs run on Linux")
class TestTheWorkflowsOfIntegrate(unittest.TestCase):
    CI = TestIntegrate.CI

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.log = self.folder / "log"
        self.log.write_text("", encoding="utf-8")

    def workflow(self, trigger: str) -> str:
        found = [text for language, text in blocks(self.CI) if language == "yaml" and f"\n  {trigger}:\n" in text]
        self.assertEqual(len(found), 1)
        return found[0]

    def installer(self) -> str:
        found = [text for language, text in blocks(self.CI) if language == "sh" and "SHA256SUMS" in text]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_what_every_workflow_has(self):
        for trigger, permissions in (("pull_request", "read"), ("workflow_dispatch", "write")):
            text = self.workflow(trigger)
            with self.subTest(trigger):
                self.assertRegex(text, rf"\npermissions:\n  contents: {permissions}\b[^\n]*\n\S")
                self.assertNotRegex(text, r"pull_request_target:|\n  (push|schedule):|continue-on-error")
                # Nothing but the checkout: a step that keeps files would keep the customers' list.
                used = re.findall(r"uses: (\S+)", text)
                self.assertTrue(used)
                for action in used:
                    self.assertRegex(action, r"^actions/checkout@[0-9a-f]{40}$")
                self.assertEqual(text.count("          persist-credentials: false\n"), len(used))
                for script in steps(text):
                    self.assertNotIn("${{", script, "what a person writes would be part of the script")

    def test_the_check_is_not_for_a_fork_and_has_a_key_of_its_own(self):
        text = self.workflow("pull_request")
        self.assertIn("\n    if: github.event.pull_request.head.repo.full_name == github.repository\n", text)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", text)), {"TOQUE_API_KEY"})

    def test_the_check_shows_no_message_and_leaves_no_list(self):
        checks = [step for step in steps(self.workflow("pull_request")) if "toque sms" in step]
        self.assertEqual(len(checks), 1)
        for flag in ("--no-preview", "--discard"):
            self.assertIn(flag, checks[0])

    def test_the_send_needs_a_person_and_runs_once(self):
        text = self.workflow("workflow_dispatch")
        for needed in (
            r"\nconcurrency:\n  group: sms-send\n  queue: max\n\S", r"\n    environment: sms\n",
            r"\n    if: github\.run_attempt == 1 && github\.ref_name == github\.event\.repository\.default_branch\n",
        ):  # fmt: skip
            self.assertRegex(text, needed)
        self.assertNotIn("cancel-in-progress: true", text)
        self.assertEqual(sum(step.count("toque sms send ") for step in steps(text)), 1)
        # A secret with the name of the check's would be the check's where the environment is not there.
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", text)), {"TOQUE_SEND_API_KEY", "SMS_DATABASE_URL"})

    def test_the_client_comes_from_where_the_plugin_takes_it(self):
        plugin = read(PLUGINS / "toque/scripts/install-cli.sh")
        address = re.search(r"DEFAULT_URL=(\S+)", plugin)[1]
        self.assertIn(f"{address}/versions/$version", self.installer())
        self.assertIn(f"{address}/latest/metadata.json", read(self.CI))

    @unittest.skipUnless(shutil.which("sha256sum") and shutil.which("curl"), "sha256sum or curl is not here")
    def test_only_a_client_with_its_checksum_is_installed(self):
        name = "toque-9.8.7-linux-amd64"
        binary = b"#!/bin/sh\necho toque version 9.8.7\n"
        right = f"{hashlib.sha256(binary).hexdigest()}  {name}\n"
        for case, sums, installs in (
            ("right", "0" * 64 + "  toque-9.8.7-linux-arm64\n" + right, True),
            ("another sum", "0" * 64 + f"  {name}\n", False),
            ("not in the list", "0" * 64 + "  toque-9.8.7-linux-arm64\n", False),
            ("no sums", None, False),
        ):
            with self.subTest(case):
                files = self.folder / case / "versions/9.8.7"
                files.mkdir(parents=True)
                (files / name).write_bytes(binary)
                if sums:
                    (files / "SHA256SUMS").write_bytes(sums.encode())
                path = self.folder / f"path of {case}"
                with served(self.folder / case) as address:
                    script = self.installer().replace("X.Y.Z", "9.8.7")
                    script = re.sub(r"https://\S+/cli\b", address, script)
                    result = subprocess.run(
                        ["sh"], input=script.encode(), capture_output=True, env={**self.env(), "GITHUB_PATH": str(path)}
                    )
                self.assertEqual(result.returncode == 0, installs, result.stderr)
                self.assertEqual(path.exists(), installs)
                if installs:
                    found = shutil.which("toque", path=path.read_text(encoding="utf-8").strip())
                    self.assertEqual(Path(found).read_bytes(), binary)

    def env(self) -> dict:
        return {
            "PATH": os.pathsep.join((str(self.folder / "bin"), os.environ["PATH"])), "HOME": str(self.folder),
            "TMPDIR": str(self.folder), "RUNNER_TEMP": str(self.folder), "TOQUE_API_KEY": "fake",
            "GITHUB_REPOSITORY": "shop/web", "GITHUB_SHA": "a" * 40, "no_proxy": "*",
        }  # fmt: skip

    def command(self, name: str, script: str) -> None:
        path = self.folder / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'#!/bin/sh\necho "{name} $*" >>"{self.log}"\n{script}\n', encoding="utf-8")
        path.chmod(0o755)

    def send(self, **inputs) -> str:
        """Run the job as GitHub does, but for the client and the list, until a step fails, and return what it shows."""
        (self.folder / "list.csv").write_text("phone,Nombre\n600000001,Lucía\n", encoding="utf-8")
        shown = ""
        for step in steps(self.workflow("workflow_dispatch")):
            if "install-toque.sh" not in step and "sms-list.sh" not in step:
                result = subprocess.run(
                    ["bash", "-e", "-c", step], capture_output=True, cwd=self.folder, env={**self.env(), **inputs}
                )
                shown += (result.stdout + result.stderr).decode("utf-8")
                if result.returncode:
                    break
        return shown

    @unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "bash or jq is not here")
    def test_it_is_marked_and_then_sent_only_within_its_limits(self):
        right = {"valid": True, "errors": [], "creditsMissing": 0, "totalMessages": 120,
                 "previews": [{"text": "Hola Lucia"}]}  # fmt: skip
        everything = ["toque sms check", "gh api repos/shop/web/git/refs", "toque sms send"]
        for case, check, at_most, marked, expected in (
            ("all is right", right, "120", False, everything),
            ("the send fails", right, "120", False, everything),
            ("more than they said", right, "119", False, everything[:1]),
            ("not a number", right, "all", False, everything[:1]),
            ("a number in quotes", right, '"9"', False, everything[:1]),
            ("not all the credits", {**right, "creditsMissing": 1}, "120", False, everything[:1]),
            ("not valid", {**right, "valid": False}, "120", False, everything[:1]),
            ("no answer", None, "120", False, everything[:1]),
            ("sent before", right, "120", True, everything[:2]),
        ):
            with self.subTest(case):
                self.log.write_text("", encoding="utf-8")
                (self.folder / "answer.json").write_text(json.dumps(check) if check else "", encoding="utf-8")
                failed = int(not (check and check["valid"]))
                self.command("toque", f"""case "$2" in
                    check) cat "{self.folder}/answer.json"; exit {failed} ;;
                    send) exit {int(case == "the send fails")} ;;
                esac""")
                self.command("gh", f"exit {int(marked)}")
                shown = self.send(AT_MOST=at_most, CAMPAIGN="rebajas-enero")
                log = self.log.read_text(encoding="utf-8").splitlines()
                self.assertEqual([" ".join(line.split()[:3]) for line in log], expected, shown)
                self.assertNotIn("Lucia", shown)
                if len(log) > 1:
                    self.assertIn("ref=refs/tags/sms/rebajas-enero", log[1])
                # Whoever reads the failure does not start it again with another name.
                if case in ("the send fails", "sent before"):
                    for words in ("::error::", "may have gone out", "toque sms list", "another name"):
                        self.assertIn(words, shown)
                else:
                    self.assertNotIn("may have gone out", shown)

    @unittest.skipUnless(shutil.which("bash"), "bash is not here")
    def test_with_no_key_for_the_send_nothing_starts(self):
        self.command("toque", "")
        self.command("gh", "")
        shown = self.send(AT_MOST="120", CAMPAIGN="rebajas-enero", TOQUE_API_KEY="")
        self.assertIn("::error::Nothing was sent: the environment", shown)
        self.assertEqual(self.log.read_text(encoding="utf-8"), "")

    @unittest.skipUnless(os.environ.get("TEST_TOQUE") and shutil.which("jq"), "TEST_TOQUE is not set, or no jq")
    def test_with_the_real_client(self):
        (self.folder / "bin").mkdir()
        os.symlink(os.environ["TEST_TOQUE"], self.folder / "bin/toque")
        self.command("gh", "")
        (self.folder / "sms").mkdir()
        (self.folder / "sms/message.txt").write_text("Hola {{.Nombre}}", encoding="utf-8")
        with FakeApi(0, self.folder / "requests.log") as api:
            threading.Thread(target=api.serve_forever, daemon=True).start()
            shown = self.send(
                AT_MOST="1", CAMPAIGN="rebajas-enero", CLI_API_ENDPOINT=f"http://127.0.0.1:{api.server_port}"
            )
            api.shutdown()
        self.assertEqual(len(api.campaigns), 1, shown)
        self.assertIn(api.campaigns[0]["id"], shown)


@contextlib.contextmanager
def served(folder: Path):
    """The address where the files of a folder are."""

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **more):
            super().__init__(*args, directory=str(folder), **more)

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


def fake_key(letter: str, size: int = 650) -> str:
    return "".join(f"{letter}{n}._-" for n in range(1000, 1100))[:size]


REFUSED = re.compile(rb"Not an API key \(\d+ characters\)\. Nothing was changed\.")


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
        wait_until(lambda: not self._mode()[0], "the prompt of the shell", LIMIT)

    def wait_for_the_question(self, refused: int = 0):
        """Wait until the lines ask for the key, with what is typed not shown, after they refused so many."""
        wait_until(
            lambda: len(REFUSED.findall(self.shown)) >= refused and self._mode() == (True, False),
            f"the question for the key after {refused} refused", LIMIT,
        )  # fmt: skip

    def write(self, text: str):
        data = text.replace("\n", "\r").encode()  # a terminal gives a CR for the end of a line
        while data:
            data = data[os.write(self.master, data):]

    def _waits(self) -> bool:
        """Whether the editor of the shell has read all that was written, and waits for more."""
        left = struct.unpack("i", fcntl.ioctl(self.slave, termios.FIONREAD, bytes(4)))[0]
        return not self._mode()[0] and not left

    def asks(self, quiet: float = 1) -> bool:
        """Wait for the question for the key, or until the shell has only waited for some time. Says which."""
        since = time.monotonic()

        def ended() -> bool:
            nonlocal since
            if not self._waits():
                since = time.monotonic()
            return self._mode() == (True, False) or time.monotonic() - since > quiet

        wait_until(ended, "the question, or the end of the lines", LIMIT)
        return self._mode() == (True, False)

    def write_in_parts(self, text: str):
        """Write a text whose lines run one by one. What waits for a busy shell is always less than macOS keeps."""
        for start in range(0, len(text), 400):
            self.write(text[start:start + 400])
            self.asks(quiet=0.05)

    def close(self) -> str:
        self.write("fc -l 1 >.history; exit\n")  # the history, in bash and in zsh
        self.process.wait(LIMIT)
        self._end()
        return self.shown.decode("utf-8", "replace")

    def _end(self):
        os.close(self.slave)
        self.reader.join(LIMIT)
        os.close(self.master)

    def kill(self):
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(LIMIT)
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

    def ask(self) -> Terminal:
        """Paste the lines, all at once, and wait for their question."""
        terminal = self.open()
        terminal.wait_for_the_shell()
        terminal.write(self.lines)
        terminal.wait_for_the_question()
        return terminal

    def end(self, terminal: Terminal) -> str:
        """Leave the terminal. Returns what it showed, which has nothing of the keys, and neither has its history."""
        terminal.wait_for_the_shell()
        shown = terminal.close()
        history = self.home / ".history"
        for text in (shown, history.read_text(encoding="utf-8", errors="replace") if history.exists() else ""):
            self.assert_no_part_of(self.KEY, text)
            self.assert_no_part_of(self.NEW_KEY, text)
        return shown

    def store(self, key: str) -> str:
        terminal = self.ask()
        terminal.write(key + "\n")
        return self.end(terminal)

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
        self.store(self.KEY)
        self.store(self.NEW_KEY)
        self.assert_stored(self.NEW_KEY)
        for name in self.profiles:
            self.assertEqual(read(self.home / name).count(self.LINE), 1)

    def test_what_is_around_the_key_is_taken_off(self):
        # Ctrl-V makes the terminal keep the CR, which it would take for the Enter key.
        self.store(f" \t{self.KEY} \x16\r ")
        self.assert_stored(self.KEY)

    def test_what_is_not_a_key_changes_nothing(self):
        key = self.NEW_KEY
        bad = [
            "", "   ", "toque", key[:300] + " " + key[300:], key[:300] + "\u00f1" + key[300:], key + ";", f"'{key}'",
            f'"{key}"', f"export TOQUE_API_KEY={key}", f"$(touch run){key}", f"`touch run`{key}",
            self.KEY[:310] + key,  # no longer: macOS takes 1024 bytes in a line, and not the end of a longer one
        ]  # fmt: skip
        for before in ({}, None):  # with no key stored, and with one
            if before is None:
                self.store(self.KEY)
                before = self.files()
            terminal = self.ask()
            for count, typed in enumerate(bad, 1):
                terminal.write(typed + "\n")
                terminal.wait_for_the_question(refused=count)
            terminal.write("\x03")
            self.end(terminal)
            self.assertEqual(self.files(), before)

    def test_the_lines_pasted_at_their_own_question_change_nothing(self):
        # They are still in the clipboard, and nothing shows. A terminal gives them all at once or little by little.
        lines = self.lines.splitlines(keepends=True)
        for pause in (None, 0.01):
            with self.subTest(pause=pause):
                self.store(self.KEY)
                before = self.files()
                terminal = self.ask()
                for part in lines if pause else [self.lines]:
                    terminal.write(part)
                    time.sleep(pause or 0)
                terminal.wait_for_the_question(refused=len(lines))
                self.assertEqual(self.files(), before)
                terminal.write(self.NEW_KEY + "\n")
                self.assertIn("Stored in", self.end(terminal))
                self.assert_stored(self.NEW_KEY)

    def test_one_enter_too_many_is_no_key(self):
        self.store(self.KEY)
        terminal = self.ask()
        terminal.write("\n")
        terminal.wait_for_the_question(refused=1)
        terminal.write(self.NEW_KEY + "\n")
        self.end(terminal)
        self.assert_stored(self.NEW_KEY)

    def test_after_a_ctrl_c_the_terminal_shows_what_is_typed(self):
        for refused in (0, 1):  # at the first question and at the second
            with self.subTest(refused=refused):
                terminal = self.ask()
                terminal.write("toque\n" * refused)
                terminal.wait_for_the_question(refused)
                terminal.write(self.KEY[:200])
                terminal.write("\x03")
                terminal.wait_for_the_shell()
                terminal.write("stty -a >mode\n")
                self.end(terminal)
                self.assertRegex(read(self.home / "mode"), r"[\s;]echo[\s;]")
                self.assertEqual(set(self.files()), {"mode"})

    def test_a_copy_with_no_first_line_asks_for_nothing(self):
        # Those lines run in the open shell, and a key that they read would stay in it. The quote closes the last one.
        for stored in (False, True):
            with self.subTest(stored=stored):
                if stored:
                    self.store(self.KEY)
                before = self.files()
                terminal = self.open()
                terminal.wait_for_the_shell()
                terminal.write_in_parts(self.lines.split("\n", 1)[1] + "'\n")
                terminal.write('printf "<%s>" "$key" >seen\n')  # a question would take it for the key
                seen = self.home / "seen"
                wait_until(lambda: seen.exists() and seen.stat().st_size, "the prompt after the lines", LIMIT)
                self.assertNotRegex(self.end(terminal).encode(), REFUSED)
                self.assertEqual(read(seen), "<>")
                seen.unlink()
                self.assertEqual(self.files(), before)

    def test_a_paste_while_the_shell_is_busy_ends_well_or_asks_for_nothing(self):
        # As when the lines are pasted before the first prompt. macOS loses a piece of them, and Linux does not.
        self.store(self.KEY)
        before = self.files()
        terminal = self.open()
        terminal.wait_for_the_shell()
        terminal.write("sleep 1\n")
        wait_until(lambda: terminal._mode()[0], "the command that takes some time", LIMIT)
        terminal.write(self.lines)
        if terminal.asks():
            terminal.write(self.NEW_KEY + "\n")
            self.end(terminal)
            self.assert_stored(self.NEW_KEY)
        else:
            terminal.write("\x03")
            self.end(terminal)
            self.assertEqual(self.files(), before)

    def given(self, lines: str, *more: str) -> str:
        """What an open shell answers to the lines and to what comes after them. It reads them from a pipe, which loses
        nothing, and one by one, as from a terminal."""
        more = ("'" if lines.count("'") % 2 else "", *more, 'printf "<%s>" "$key"')
        result = subprocess.run(
            [shutil.which(self.shell), *self.no_files], input=(lines + "\n".join(more) + "\n").encode(), env=self.env,
            cwd=self.home, capture_output=True, start_new_session=True, timeout=LIMIT,
        )  # fmt: skip
        return result.stdout.decode("utf-8", "replace")

    def test_when_a_piece_was_lost_they_ask_for_nothing(self):
        self.assertIn("Stored in", self.given(self.lines, self.KEY))
        before = self.files()
        first = self.lines.index("\n") + 1  # the names of the first line are not counted
        pieces = {(first + line.start(), first + line.end()) for line in re.finditer(".*\n", self.lines[first:])}
        pieces |= {(place, place + size) for size in (1, 9, 80, 400) for place in range(first, len(self.lines), 13)}
        pieces.add((self.lines.index("in $PWD/env. Start"), self.lines.index('"$new"; echo "Could')))  # as macOS did
        self.assertGreater(len(pieces), 300)
        count = range(self.lines.index("[ ${#s}"), self.lines.index("read -rsp") + 1)
        for start, end in sorted(pieces):
            lines = self.lines[:start] + self.lines[end:]
            if counted(lines) != counted(self.lines):
                with self.subTest(lost=self.lines[start:end]):
                    if start in count and end in count:  # they may ask, with all that they need for it
                        said = self.given(lines, self.KEY)
                        self.assert_no_part_of(self.KEY, said)
                    else:  # what they ask for, they take from here
                        said = self.given(lines, "echo one", "echo two")
                        self.assertTrue(said.endswith("one\ntwo\n<>"), said)
                    self.assertEqual(self.files(), before)

    def test_with_nobody_to_answer_it_ends_and_changes_nothing(self):
        self.store(self.KEY)
        before = self.files()
        for what, stdin, prepare in (
            ("empty", subprocess.DEVNULL, None),
            ("closed", None, lambda: os.close(0)),
        ):  # fmt: skip
            with self.subTest(stdin=what):
                result = subprocess.run(
                    [shutil.which(self.shell), *self.no_files[:-1], "-c", self.lines], env=self.env, cwd=self.home,
                    stdin=stdin, preexec_fn=prepare, capture_output=True, start_new_session=True, timeout=LIMIT,
                )  # fmt: skip
                self.assertNotIn(b"Stored", result.stdout)
                self.assertNotRegex(result.stdout, REFUSED)
                self.assertEqual(self.files(), before)

    def test_when_the_disk_is_full_the_old_key_stays(self):
        self.store(self.KEY)
        before = self.files()
        terminal = self.open()
        terminal.wait_for_the_shell()
        terminal.write("trap '' XFSZ; ulimit -f 0; echo do''ne\n")  # no file may grow, and that is an error
        wait_until(lambda: b"done" in terminal.shown, "the end of the first line", LIMIT)
        terminal.wait_for_the_shell()
        terminal.write(self.lines)
        terminal.wait_for_the_question()
        terminal.write(self.NEW_KEY + "\n")
        self.assertIn("Could not write ~/.config/toque/env.\r\n", self.end(terminal))
        self.assertEqual(self.files(), before)

    def test_the_key_is_not_an_argument_of_any_command(self):
        tools, log = self.tmp / "bin", self.tmp / "log"
        tools.mkdir()
        for name in ("bash", "mkdir", "mktemp", "rm", "mv", "grep"):  # all that the lines may run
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
        for name in ("bash", "mkdir", "mktemp", "mv", "grep"):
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
        (self.home / "folder").mkdir()
        (self.home / "in git").write_text("old\n", encoding="utf-8")
        for target in ("in git", "folder", "nothing"):
            with self.subTest(target):
                self.file.unlink(missing_ok=True)
                self.file.symlink_to(self.home / target)
                self.store(self.KEY)
                self.assertEqual(set(self.files()), {".config/toque/env", "in git", *self.profiles})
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


POWERSHELL = shutil.which(os.environ.get("TEST_POWERSHELL") or "powershell.exe")


@unittest.skipUnless(POWERSHELL, "Windows PowerShell is not here, and TEST_POWERSHELL names no other")
class TestStoreTheKeyInPowerShell(unittest.TestCase):
    # In place of the person: it gives the next of the answers, and only as Read-Host gives what is not shown.
    READ_HOST = """
$script:next = 0
function Read-Host([string]$Prompt, [switch]$AsSecureString) {
  if (-not $AsSecureString) { throw 'the key would be shown' }
  $secure = [Security.SecureString]::new()
  foreach ($char in $script:answers[$script:next].ToCharArray()) { $secure.AppendChar($char) }
  $script:next++
  $secure
}
"""

    def test_it_asks_until_it_has_a_key(self):
        first, second = fake_key("a"), fake_key("b", 700)
        lines = lines_that_store_the_key("powershell")
        self.assertIn("'User'", lines)
        lines = lines.replace("'User'", "'Process'")  # the environment of the test, not the one of the person
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "store.ps1"
            say = "[Console]::Out.WriteLine('<' + $env:TOQUE_API_KEY + '>')\n"  # in one line, however long
            answers = f"$script:answers = '{first}', '', '{first} {second}', '  {second} '\n"
            script.write_text(answers + self.READ_HOST + lines + say + lines + say, encoding="utf-8")
            kept = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMDATA")
            env = {name: os.environ[name] for name in kept if name in os.environ}
            env.update(HOME=tmp, USERPROFILE=tmp, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1")
            result = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )  # fmt: skip
        self.assertEqual(re.findall("<(.*)>", result.stdout), [first, second], result.stderr)
        said = re.sub("<.*>", "", result.stdout)
        self.assertEqual(len(REFUSED.findall(said.encode())), 2)
        self.assertEqual(said.count("Stored"), 2)
        self.assertNotIn(first[:20], said)
        self.assertNotIn(second[:20], said)


if __name__ == "__main__":
    unittest.main()
