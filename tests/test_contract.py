import contextlib
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tools import check_contract

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "tests/contract.json"
SKILLS = ROOT / "plugins/toque/skills"

SPEC = """\
openapi: "3.1.0"
info:
  title: sample API
paths:
  /v1/toque/sms/single:
    post:
      summary: Send a single SMS message
      description: |
        Sends one message. Repeating a request with the same key sends nothing
        and answers with `idempotency-key-reused` when the body differs.
      operationId: SendSingleSMS
      responses:
        '429':
          description: error code `too-many-sends`
  /v1/toque/sms/bulk:
    post:
      summary: Create a campaign
      description: |
        Creates a campaign. An answer that is cut is `campaign-unconfirmed`:
        look at the list before you send it again.
      operationId: CreateBulkSMS
    get:
      summary: List the campaigns
      operationId: ListBulkSMS
  /v1/toque/sms/bulk/{bulkId}:
    get:
      summary: One campaign
      operationId: GetBulkSMSStatus
components:
  schemas:
    Thing:
      type: object
"""

OPERATIONS = [
    "POST /v1/toque/sms/single",
    "POST /v1/toque/sms/bulk",
    "GET /v1/toque/sms/bulk",
    "GET /v1/toque/sms/bulk/{bulkId}",
]
ERROR_TYPES = ["idempotency-key-reused", "too-many-sends", "campaign-unconfirmed"]
COMMANDS = {
    "sms send": ["--template", "--csv", "--from"],
    "sms single": ["--to", "--message"],
    "sms status": ["--id"],
    "version": [],
}

FAKE_TOQUE = '''\
import json
import sys

DATA = json.loads(%r)
args = sys.argv[1:]
if DATA["mode"] == "garbled":
    print("hello")
    sys.exit(0)
if DATA["mode"] == "crash":
    sys.stderr.write("boom\\n")
    sys.exit(3)
words = [a for a in args if a != "--help"]
known = set(DATA["commands"]) | {"sms"}


def show(name):
    print(name + "\\n\\n  --in-prose   a line of the text, which looks like a flag\\n\\nFlags:")
    for i, flag in enumerate(DATA["commands"].get(name, [])):
        print(("  -x, " if i == 0 else "      ") + flag + " string   what it is")
    print("  -h, --help[=true|false]   help for " + name.split()[-1])


for n in range(len(words), 0, -1):
    prefix = " ".join(words[:n])
    if prefix in known:
        show(prefix)  # like cobra: an unknown word after a command gets that command's help
        sys.exit(0)
sys.stderr.write('Error: unknown command "%%s" for "toque"\\n' %% " ".join(words))
sys.exit(1)
'''


def contract_for(spec=SPEC, **changes):
    contract = {
        "operations": OPERATIONS,
        "error_types": ERROR_TYPES,
        "commands": COMMANDS,
        "resend_rules_sha256": check_contract.rules_hash(spec),
    }
    contract.update(changes)
    return contract


class CheckCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="toque-contract-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def fake_toque(self, commands=COMMANDS, mode="ok") -> Path:
        script = self.tmp / "fake_toque.py"
        script.write_text(FAKE_TOQUE % json.dumps({"commands": commands, "mode": mode}), encoding="utf-8")
        python = Path(sys.executable).as_posix()
        if os.name == "nt":
            path = self.tmp / "toque.cmd"
            path.write_text(f'@"{python}" "{script}" %*\r\n', encoding="utf-8")
        else:
            path = self.tmp / "toque"
            path.write_text(f'#!/bin/sh\nexec "{python}" "{script.as_posix()}" "$@"\n', encoding="utf-8")
            path.chmod(0o755)
        return path

    def run_check(self, spec=SPEC, contract=None, toque=None):
        """Run the tool on files. Returns (exit code, lines of standard output, standard error)."""
        spec_file = self.tmp / "openapi.yaml"
        spec_file.write_text(spec, encoding="utf-8")
        contract_file = self.tmp / "contract.json"
        contract_file.write_text(json.dumps(contract or contract_for()), encoding="utf-8")
        toque = toque or self.fake_toque()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_contract.main(
                ["--spec", str(spec_file), "--toque", str(toque), "--contract", str(contract_file)]
            )
        return code, out.getvalue().splitlines(), err.getvalue()


class TestCheck(CheckCase):
    def test_the_same_contract_passes(self):
        self.assertEqual(self.run_check(), (0, [], ""))

    def test_names_what_is_missing(self):
        cases = {
            "an operation": (
                SPEC.replace("    get:\n      summary: List the campaigns\n      operationId: ListBulkSMS\n", ""),
                COMMANDS,
                "GET /v1/toque/sms/bulk\n",
            ),
            "an error type": (SPEC.replace("`too-many-sends`", "`slow-down`"), COMMANDS, "too-many-sends"),
            "a command": (SPEC, {k: v for k, v in COMMANDS.items() if k != "sms status"}, "sms status"),
            "a flag": (SPEC, {**COMMANDS, "sms single": ["--message"]}, "sms single --to"),
        }
        for what, (spec, commands, named) in cases.items():
            with self.subTest(what):
                # The hash is not what is under test, and the blocks that it covers hold the error types.
                contract = contract_for(spec)
                code, lines, err = self.run_check(spec, contract, self.fake_toque(commands))
                self.assertEqual(code, 1, (lines, err))
                self.assertEqual(len(lines), 1, lines)
                self.assertIn(named.strip(), lines[0])

    def test_an_operation_with_another_method_is_missing(self):
        spec = SPEC.replace("    post:\n      summary: Send a single", "    put:\n      summary: Send a single")
        code, lines, _ = self.run_check(spec, contract_for(spec))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("POST /v1/toque/sms/single", lines[0])

    def test_a_longer_name_is_not_the_one(self):
        spec = SPEC.replace("`campaign-unconfirmed`", "`campaign-unconfirmed-yet`")
        code, lines, _ = self.run_check(spec, contract_for(spec))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("campaign-unconfirmed", lines[0])
        commands = {**COMMANDS, "sms single": ["--token", "--message"]}
        code, lines, _ = self.run_check(toque=self.fake_toque(commands))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sms single --to", lines[0])

    def test_a_flag_that_is_only_talked_about_is_not_there(self):
        # The help of `sms send` may say "or --upload" without having that flag.
        commands = {**COMMANDS, "sms send": ["--template", "--csv"]}
        contract = contract_for(commands={**COMMANDS, "sms send": ["--template", "--csv", "--from"]})
        code, lines, _ = self.run_check(contract=contract, toque=self.fake_toque(commands))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sms send --from", lines[0])

    def test_a_flag_in_the_text_of_the_help_is_not_a_flag(self):
        contract = contract_for(commands={**COMMANDS, "sms status": ["--id", "--in-prose"]})
        code, lines, _ = self.run_check(contract=contract)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sms status --in-prose", lines[0])

    def test_a_command_that_gets_its_parents_help_is_missing(self):
        # With an unknown word, `toque sms nothing --help` prints the help of `sms` and ends with 0.
        contract = contract_for(commands={**COMMANDS, "sms nothing": []})
        code, lines, _ = self.run_check(contract=contract)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sms nothing", lines[0])

    def test_new_rules_on_repeating_change_the_hash(self):
        contract = contract_for()
        for old, new in [
            ("sends nothing", "sends it again"),
            ("look at the list before you send it again", "send it again"),
        ]:
            with self.subTest(old):
                changed = SPEC.replace(old, new)
                self.assertNotEqual(check_contract.rules_hash(changed), check_contract.rules_hash(SPEC))
                code, lines, _ = self.run_check(changed, contract)
                self.assertEqual(code, 1)
                self.assertEqual(len(lines), 1, lines)
                self.assertIn(check_contract.rules_hash(changed), lines[0])
                self.assertIn(contract["resend_rules_sha256"], lines[0])
                self.assertIn("resend_rules_sha256", lines[0])
                self.assertIn("SendSingleSMS", lines[0])
                self.assertIn("CreateBulkSMS", lines[0])

    def test_a_change_of_line_breaks_does_not(self):
        rewrapped = SPEC.replace(
            "Sends one message. Repeating a request with the same key sends nothing\n        and answers",
            "Sends one message.   Repeating a request\n          with the same key sends nothing and\n            answers",
        )
        self.assertNotEqual(rewrapped, SPEC)
        self.assertEqual(check_contract.rules_hash(rewrapped), check_contract.rules_hash(SPEC))
        self.assertEqual(self.run_check(rewrapped)[0], 0)

    def test_a_change_in_another_operation_does_not(self):
        other = SPEC.replace("List the campaigns", "List all of the campaigns of the account")
        self.assertEqual(check_contract.rules_hash(other), check_contract.rules_hash(SPEC))

    def test_the_hash_is_over_the_two_operations_in_a_fixed_order(self):
        swapped = SPEC.replace("/v1/toque/sms/single:", "/v1/toque/sms/zzz:")
        # Same two blocks, so the same hash, wherever they are in the file.
        self.assertEqual(check_contract.rules_hash(swapped), check_contract.rules_hash(SPEC))

    def test_without_the_operation_there_is_no_hash(self):
        spec = SPEC.replace("SendSingleSMS", "SendOne")
        with self.assertRaises(check_contract.MissingOperation):
            check_contract.rules_hash(spec)
        code, lines, _ = self.run_check(spec)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("SendSingleSMS", lines[0])

    def test_a_missing_operation_is_one_line_when_its_id_goes_too(self):
        spec = SPEC.replace(
            "  /v1/toque/sms/single:\n    post:", "  /v1/toque/sms/single:\n    put:"
        ).replace("SendSingleSMS", "SendOne")
        code, lines, _ = self.run_check(spec)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)

    def test_a_spec_with_other_indentation_is_read(self):
        wide = re.sub(r"^( +)", lambda m: m.group(1) * 2, SPEC, flags=re.M)
        self.assertEqual(check_contract.rules_hash(wide), check_contract.rules_hash(SPEC))
        self.assertEqual(self.run_check(wide)[0], 0)


class TestCannotCheck(CheckCase):
    def assert_cannot(self, result, *words):
        code, lines, err = result
        self.assertEqual(code, 2, (lines, err))
        self.assertEqual(lines, [])
        for word in words:
            self.assertIn(word, err)

    def test_a_spec_that_is_not_the_api_reference(self):
        self.assert_cannot(self.run_check("<html><body>Bad gateway</body></html>"), "OpenAPI")

    def test_a_spec_without_operations_is_not_everything_missing(self):
        self.assert_cannot(self.run_check('openapi: "3.1.0"\npaths: {}\n'), "no operation")

    def test_a_toque_that_does_not_run(self):
        self.assert_cannot(self.run_check(toque=self.tmp / "nothing-here"), "toque")

    def test_a_toque_that_fails(self):
        self.assert_cannot(self.run_check(toque=self.fake_toque(mode="crash")), "boom")

    def test_a_help_that_cannot_be_read(self):
        self.assert_cannot(self.run_check(toque=self.fake_toque(mode="garbled")), "help")

    def test_a_spec_file_that_is_not_there(self):
        contract_file = self.tmp / "contract.json"
        contract_file.write_text(json.dumps(contract_for()), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = check_contract.main(
                ["--spec", str(self.tmp / "no.yaml"), "--toque", str(self.fake_toque()),
                 "--contract", str(contract_file)]  # fmt: skip
            )
        self.assertEqual(code, 2)

    def test_the_tool_runs_as_a_script(self):
        spec_file = self.tmp / "openapi.yaml"
        spec_file.write_text(SPEC, encoding="utf-8")
        contract_file = self.tmp / "contract.json"
        contract_file.write_text(json.dumps(contract_for()), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/check_contract.py"), "--spec", str(spec_file),
             "--toque", str(self.fake_toque()), "--contract", str(contract_file)],
            capture_output=True, text=True, encoding="utf-8",
        )  # fmt: skip
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


class Server(http.server.ThreadingHTTPServer):
    """Answers the given statuses in turn, then the last one for ever."""

    def __init__(self, answers):
        super().__init__(("127.0.0.1", 0), Handler)
        self.answers = list(answers)
        self.calls = 0
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/openapi.yaml"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        server.calls += 1
        status = server.answers.pop(0) if len(server.answers) > 1 else server.answers[0]
        body = SPEC.encode() if status == 200 else b"no"
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestDownload(unittest.TestCase):
    def serve(self, *answers):
        server = Server(answers)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        patch = mock.patch.object(check_contract, "RETRY_DELAY", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_is_tried_three_times(self):
        server = self.serve(503, 502, 200)
        self.assertEqual(check_contract.read_spec(server.url), SPEC)
        self.assertEqual(server.calls, 3)

    def test_and_then_it_cannot_be_checked(self):
        server = self.serve(503)
        with self.assertRaises(check_contract.CannotCheck):
            check_contract.read_spec(server.url)
        self.assertEqual(server.calls, 3)

    def test_no_network_cannot_be_checked(self):
        server = Server([200])
        url = server.url
        server.shutdown()
        server.server_close()
        with self.assertRaises(check_contract.CannotCheck):
            check_contract.read_spec(url)


def names_in(text: str) -> list:
    """What a skill names of the contract: `toque sms <command>`, the `--flags` on that line, `/v1/...` paths."""
    names = []
    logical = re.sub(r"\\[ \t]*\r?\n[ \t]*", " ", text)
    for line in logical.splitlines():
        for match in re.finditer(r"(?<![\w-])toque\s+sms\s+([A-Za-z][\w-]*)", line):
            command = "sms " + match.group(1)
            names.append(("command", command))
            rest = line[match.end():]
            rest = re.split(r"`|\||&&|;|(?<![\w-])toque\s", rest)[0]
            for flag in re.findall(r"(?<![\w-])--[A-Za-z][\w-]*", rest):
                names.append(("flag", command, flag))
        for match in re.finditer(r"/v1/[^\s`\"'),;<>]*", line):
            names.append(("path", re.sub(r"[?#].*$|[.:]+$", "", match.group(0))))
    return names


def unknown_names(text: str, contract: dict) -> list:
    """What `names_in` finds in the text that the contract does not have."""
    templates = [op.split(" ", 1)[1].split("/") for op in contract["operations"]]
    unknown = []
    for name in names_in(text):
        kind = name[0]
        if kind == "command":
            if name[1] not in contract["commands"]:
                unknown.append(f"command `toque {name[1]}`")
        elif kind == "flag":
            if name[1] in contract["commands"] and name[2] not in contract["commands"][name[1]]:
                unknown.append(f"flag `{name[2]}` of `toque {name[1]}`")
        elif not any(path_fits(name[1].split("/"), template) for template in templates):
            unknown.append(f"path `{name[1]}`")
    return unknown


def path_fits(path: list, template: list) -> bool:
    """Where the contract has `{id}`, a text has what stands for one: `{id}`, `$ID`, `<id>` or an id."""
    return len(path) == len(template) and all(
        p == t or (t.startswith("{") and p != "") for p, t in zip(path, template)
    )


class TestSkillsNameOnlyTheContract(unittest.TestCase):
    SAMPLE = """\
Run `toque sms check --template msg.txt --csv=people.csv` first, then:

```sh
toque sms send --template msg.txt \\
  --csv people.csv \\
  --from 600000001
curl "$API/v1/toque/sms/bulk/{id}/messages?limit=5"
curl https://api.toque.cc/v1/toque/sms/bulk/sms-bulk-0123456789abcdef-01234567/cancel
curl -X POST /v1/toque/sms/bulk/$BULK_ID/cancel
toque sms status --id "$BULK_ID" | jq --raw-output .status
```

Then toque sms status --id x. See /v1/toque/sms/single.
"""
    CONTRACT = {
        "operations": [
            "POST /v1/toque/sms/bulk",
            "GET /v1/toque/sms/bulk/{bulkId}/messages",
            "POST /v1/toque/sms/bulk/{bulkId}/cancel",
            "POST /v1/toque/sms/single",
        ],
        "commands": {
            "sms check": ["--template", "--csv"],
            "sms send": ["--template", "--csv", "--from"],
            "sms status": ["--id"],
        },
    }

    def test_what_is_in_the_contract_is_not_reported(self):
        self.assertEqual(unknown_names(self.SAMPLE, self.CONTRACT), [])

    def test_what_is_found(self):
        names = names_in(self.SAMPLE)
        self.assertIn(("flag", "sms check", "--csv"), names)  # with `=`
        self.assertIn(("flag", "sms send", "--from"), names)  # after a line that goes on
        self.assertIn(("path", "/v1/toque/sms/bulk/{id}/messages"), names)
        self.assertIn(("path", "/v1/toque/sms/bulk/$BULK_ID/cancel"), names)
        self.assertIn(("path", "/v1/toque/sms/bulk/sms-bulk-0123456789abcdef-01234567/cancel"), names)
        self.assertNotIn(("flag", "sms status", "--raw-output"), names)  # a flag of another command

    def test_an_unknown_command_flag_and_path_are_reported(self):
        text = (
            "toque sms nothing --id 1\n"
            "`toque sms send --template a --bogus`\n"
            "see /v1/toque/sms/nothing and /v1/toque/sms/bulk/x/nothing\n"
        )
        self.assertEqual(
            unknown_names(text, self.CONTRACT),
            [
                "command `toque sms nothing`",
                "flag `--bogus` of `toque sms send`",
                "path `/v1/toque/sms/nothing`",
                "path `/v1/toque/sms/bulk/x/nothing`",
            ],
        )

    def test_a_flag_that_is_longer_is_not_the_one(self):
        self.assertEqual(
            unknown_names("toque sms status --identity 1", self.CONTRACT),
            ["flag `--identity` of `toque sms status`"],
        )

    def test_skills_name_only_the_contract(self):
        contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        problems = []
        for path in sorted(SKILLS.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            problems += [f"{path.relative_to(ROOT).as_posix()}: {name}" for name in unknown_names(text, contract)]
        self.assertEqual(problems, [], "\n".join(problems))


class TestTheContractFile(unittest.TestCase):
    def test_it_is_well_formed(self):
        contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        self.assertEqual(set(contract), {"operations", "error_types", "commands", "resend_rules_sha256"})
        self.assertRegex(contract["resend_rules_sha256"], "^[0-9a-f]{64}$")
        for operation in contract["operations"]:
            self.assertRegex(operation, r"^(GET|POST|PUT|PATCH|DELETE) /v1/\S+$")
        self.assertEqual(len(set(contract["operations"])), len(contract["operations"]))
        self.assertIn("POST /v1/toque/sms/single", contract["operations"])
        self.assertIn("POST /v1/toque/sms/bulk", contract["operations"])
        for command, flags in contract["commands"].items():
            for flag in flags:
                self.assertRegex(flag, "^--[a-z][a-z-]*$", command)
                self.assertNotEqual(flag, "--api-key", "the plugin never puts a key on a command line")


if __name__ == "__main__":
    unittest.main()
