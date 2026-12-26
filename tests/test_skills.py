"""The form of the skills, what `campaign` names and quotes, and the lines of `setup` that store the API key, run in a
terminal as people paste them."""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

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
                terminal.write(self.lines.split("\n", 1)[1] + "'\n")
                terminal.write('printf "<%s>" "$key" >seen\n')  # a question would take it for the key
                seen = self.home / "seen"
                wait_until(lambda: seen.exists() and seen.stat().st_size, "the prompt after the lines", LIMIT)
                self.assertNotRegex(self.end(terminal).encode(), REFUSED)
                self.assertEqual(read(seen), "<>")
                seen.unlink()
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
        terminal.write("trap '' XFSZ; ulimit -f 0\n" + self.lines)  # no file may grow, and that is an error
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
