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
import urllib.error
from pathlib import Path
from unittest import mock

from tests.skill_names import script_flags, skill_files, unknown_in_folder, unknown_names
from tools import check_contract

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "tests/contract.json"
SKILLS = ROOT / "plugins/toque/skills"
SCRIPTS = ROOT / "plugins/toque/scripts"

SPEC = """\
openapi: "3.1.0"
info:
  title: sample API
  description: |
    Do not create a campaign again before you look for it in the list.
paths:
  /v1/toque/sms/single:
    post:
      summary: Send a single SMS message
      description: |
        Sends one message. Repeating a request with the same key sends nothing
        and answers with `idempotency-key-reused` when the body differs.
      operationId: SendSingleSMS
      responses:
        '200':
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/SingleResponse'
        '429':
          description: error code `too-many-sends`
  /v1/toque/sms/bulk:
    post:
      summary: Create a campaign
      description: |
        Creates a campaign. An answer that is cut is `campaign-unconfirmed`:
        look at the list before you send it again.
      operationId: CreateBulkSMS
      responses:
        '504':
          $ref: '#/components/responses/Unconfirmed'
    get:
      summary: List the campaigns
      operationId: ListBulkSMS
  /v1/toque/sms/bulk/{bulkId}:
    get:
      summary: One campaign
      operationId: GetBulkSMSStatus
  /v1/toque/sms/bulk/{bulkId}/messages:
    get:
      summary: The messages of a campaign
      description: |
        Wait until the job has ended, or they may be sent twice.
      operationId: GetBulkSMSMessages
components:
  responses:
    Unconfirmed:
      description: Not sent for sure: wait before you send it again.
  schemas:
    SingleResponse:
      type: object
      properties:
        error:
          $ref: '#/components/schemas/Reason'
    Reason:
      description: Do not send it again blindly.
    Unreached:
      description: Nothing on repeating.
"""

OPERATIONS = [
    "POST /v1/toque/sms/single",
    "POST /v1/toque/sms/bulk",
    "GET /v1/toque/sms/bulk",
    "GET /v1/toque/sms/bulk/{bulkId}",
    "GET /v1/toque/sms/bulk/{bulkId}/messages",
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
if DATA["mode"] == "no-lists":
    print("Usage: toque\\n  -h, --help   help for " + sys.argv[-2] + "\\n(and no list of flags)")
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
        for longer in ("`campaign-unconfirmed-yet`", "`not-campaign-unconfirmed`"):
            spec = SPEC.replace("`campaign-unconfirmed`", longer)
            code, lines, _ = self.run_check(spec, contract_for(spec))
            self.assertEqual(code, 1, longer)
            self.assertEqual(len(lines), 1, lines)
            self.assertIn("campaign-unconfirmed", lines[0])
        commands = {**COMMANDS, "sms single": ["--token", "--message"]}
        code, lines, _ = self.run_check(toque=self.fake_toque(commands))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sms single --to", lines[0])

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
                for place in ("the description of the API", "SendSingleSMS", "CreateBulkSMS", "GetBulkSMSMessages"):
                    self.assertIn(place, lines[0])

    def test_the_hash_covers_every_place_with_rules(self):
        for what, old, new in [
            ("the description of the API", "Do not create a campaign again", "Create a campaign again"),
            ("a schema that is reached by a $ref, through another", "Do not send it again blindly", "Send it again"),
            ("a response that is reached by $ref", "wait before you send it again", "do not wait"),
            ("the messages of a campaign", "Wait until the job has ended", "Do not wait"),
            ("a text in the responses", "error code `too-many-sends`", "error code `too-many-sends` or none"),
            ("the last line of a block", "error code `too-many-sends`\n", "error code `slow-down`\n"),
            ("the key of a response", "        '429':\n", "        '409':\n"),
        ]:
            with self.subTest(what):
                changed = SPEC.replace(old, new)
                self.assertNotEqual(changed, SPEC)
                self.assertNotEqual(check_contract.rules_hash(changed), check_contract.rules_hash(SPEC))

    def test_what_is_not_about_repeating_does_not_change_the_hash(self):
        for old, new in [
            ("Nothing on repeating.", "Another text."),
            ("List the campaigns", "List all of the campaigns of the account"),
            ("One campaign", "A campaign"),
        ]:
            with self.subTest(old):
                self.assertEqual(check_contract.rules_hash(SPEC.replace(old, new)), check_contract.rules_hash(SPEC))

    def test_a_change_of_line_breaks_does_not(self):
        rewrapped = SPEC.replace(
            "Sends one message. Repeating a request with the same key sends nothing\n        and answers",
            "Sends one message.   Repeating a request\n          with the same key sends nothing and\n            answers",
        )
        self.assertNotEqual(rewrapped, SPEC)
        self.assertEqual(check_contract.rules_hash(rewrapped), check_contract.rules_hash(SPEC))
        self.assertEqual(self.run_check(rewrapped)[0], 0)

    def test_the_order_of_the_file_does_not_change_the_hash(self):
        single = SPEC[SPEC.index("  /v1/toque/sms/single:"):SPEC.index("  /v1/toque/sms/bulk:")]
        swapped = SPEC.replace(single, "").replace("components:\n", single + "components:\n")
        self.assertNotEqual(swapped, SPEC)
        self.assertEqual(check_contract.rules_hash(swapped), check_contract.rules_hash(SPEC))

    def test_a_comment_in_a_block_is_text(self):
        commented = SPEC.replace("      operationId: SendSingleSMS\n", "      # a note\n      operationId: SendSingleSMS\n")
        self.assertNotEqual(check_contract.rules_hash(commented), check_contract.rules_hash(SPEC))
        in_text = SPEC.replace("        Sends one message.", "        # Rules\n        Sends one message.")
        self.assertNotEqual(check_contract.rules_hash(in_text), check_contract.rules_hash(SPEC))

    def test_the_method_line_and_the_operation_id_are_not_in_the_hash(self):
        for what, old, new in [
            ("a comment after the method", "    post:\n      summary: Send a single", "    post: # send\n      summary: Send a single"),
            ("a quoted method", "    post:\n      summary: Send a single", '    "post":\n      summary: Send a single'),
            ("a quoted operationId", "operationId: SendSingleSMS", 'operationId: "SendSingleSMS"'),
            ("a comment after paths", "paths:\n", "paths: # the paths\n"),
            ("a quoted path", "  /v1/toque/sms/bulk:\n", '  "/v1/toque/sms/bulk": # campaigns\n'),
            ("comments after components and info", "components:\n", "components: # the parts\n"),
        ]:
            with self.subTest(what):
                changed = SPEC.replace(old, new)
                self.assertNotEqual(changed, SPEC)
                self.assertEqual(check_contract.rules_hash(changed), check_contract.rules_hash(SPEC))
                self.assertEqual(self.run_check(changed, contract_for(SPEC))[:2], (0, []))

    def test_every_ref_is_followed_whatever_its_kind_or_quotes(self):
        quoted = SPEC.replace("$ref: '#/components/schemas/Reason'", '"$ref": "#/components/schemas/Reason"')
        self.assertNotEqual(quoted, SPEC)
        changed = quoted.replace("Do not send it again blindly", "Send it again")
        self.assertNotEqual(check_contract.rules_hash(changed), check_contract.rules_hash(quoted))

    def test_a_ref_that_points_nowhere_or_to_something_else_is_not_a_silent_pass(self):
        for what, new in [
            ("a response that is not there", "#/components/responses/Gone"),
            ("a kind that is not there", "#/components/examples/Gone"),
            ("another file", "other.yaml#/Unconfirmed"),
            ("a place that is not a component", "#/paths/~1v1~1toque~1sms~1single"),
        ]:
            with self.subTest(what):
                spec = SPEC.replace("#/components/responses/Unconfirmed", new)
                with self.assertRaises(check_contract.MissingRules):
                    check_contract.rules_hash(spec)
                self.assert_one_line(spec, contract_for(), "could not be compared")

    def assert_one_line(self, spec, contract, *words):
        code, lines, err = self.run_check(spec, contract)
        self.assertEqual((code, len(lines)), (1, 1), (lines, err))
        for word in words:
            self.assertIn(word, lines[0])

    def test_rules_that_cannot_be_found_are_not_a_silent_pass(self):
        no_info = SPEC.replace("  description: |\n    Do not create a campaign again before you look for it in the list.\n", "")
        with self.assertRaises(check_contract.MissingRules):
            check_contract.rules_hash(no_info)
        self.assert_one_line(no_info, contract_for(), "could not be compared", "description of the API")
        no_schema = SPEC.replace("#/components/schemas/Reason", "#/components/schemas/Gone")
        self.assert_one_line(no_schema, contract_for(), "could not be compared", "Gone")

    def test_a_missing_operation_that_the_hash_covers_is_said_once(self):
        gone = SPEC[SPEC.index("  /v1/toque/sms/bulk/{bulkId}/messages:"):SPEC.index("components:")]
        spec = SPEC.replace(gone, "")
        self.assert_one_line(spec, contract_for(), "GET /v1/toque/sms/bulk/{bulkId}/messages")

    def test_a_missing_operation_that_the_contract_does_not_list_is_still_said(self):
        spec = SPEC.replace("GetBulkSMSMessages", "GetThem")
        contract = contract_for(operations=OPERATIONS[:-1])
        self.assert_one_line(spec, contract, "GetBulkSMSMessages")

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

    def test_a_help_whose_lists_cannot_be_read(self):
        # It says "help for check" in its text, but lists no flags, not even --help.
        self.assert_cannot(self.run_check(toque=self.fake_toque(mode="no-lists")), "help")

    def test_a_contract_with_a_part_missing(self):
        contract = contract_for()
        del contract["error_types"]
        self.assert_cannot(self.run_check(contract=contract), "contract", "error_types")

    def test_a_contract_that_is_not_an_object_or_not_json(self):
        spec_file = self.tmp / "openapi.yaml"
        spec_file.write_text(SPEC, encoding="utf-8")
        contract_file = self.tmp / "contract.json"
        for text in ("{not json", "[1, 2]"):
            with self.subTest(text):
                contract_file.write_text(text, encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    code = check_contract.main(["--spec", str(spec_file), "--toque", str(self.fake_toque()),
                                                "--contract", str(contract_file)])  # fmt: skip
                self.assertEqual(code, 2)
                self.assertIn("contract", err.getvalue())

    def test_an_unexpected_error_is_not_an_exit_1(self):
        with mock.patch.object(check_contract, "check", side_effect=RuntimeError("odd")):
            self.assert_cannot(self.run_check(), "odd")

    def test_a_toque_that_takes_too_long(self):
        with mock.patch.object(check_contract.subprocess, "run", side_effect=subprocess.TimeoutExpired("toque", 1)):
            self.assert_cannot(self.run_check(), "toque")

    def test_toque_is_given_a_time_limit_and_only_asked_for_help(self):
        real_run = subprocess.run
        calls = []

        def spy(command, **kwargs):
            calls.append((command, kwargs))
            return real_run(command, **kwargs)

        with mock.patch.object(check_contract.subprocess, "run", spy):
            self.assertEqual(self.run_check()[0], 0)
        self.assertTrue(calls)
        for command, kwargs in calls:
            self.assertEqual(command[-1], "--help")
            self.assertEqual(kwargs["timeout"], check_contract.TOQUE_TIMEOUT)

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

    def test_it_has_a_time_limit(self):
        with mock.patch.object(check_contract.urllib.request, "urlopen", side_effect=TimeoutError("slow")) as urlopen:
            with self.assertRaises(check_contract.CannotCheck):
                check_contract.read_spec("http://127.0.0.1:9/openapi.yaml")
        self.assertEqual(urlopen.call_count, 3)
        for call in urlopen.call_args_list:
            self.assertEqual(call.kwargs["timeout"], check_contract.DOWNLOAD_TIMEOUT)

    def test_a_refused_try_is_closed(self):
        closed = []

        def refuse(request, timeout):
            error = urllib.error.HTTPError(request.full_url, 503, "no", {}, io.BytesIO(b"no"))
            close = error.close

            def counting_close():
                closed.append(1)
                close()  # the real one too: an HTTPError that is not closed gives a ResourceWarning

            error.close = counting_close
            raise error

        with mock.patch.object(check_contract.urllib.request, "urlopen", refuse):
            with self.assertRaises(check_contract.CannotCheck):
                check_contract.read_spec("http://127.0.0.1:9/openapi.yaml")
        self.assertEqual(len(closed), 3)

    def test_no_network_cannot_be_checked(self):
        server = Server([200])
        url = server.url
        server.shutdown()
        server.server_close()
        with self.assertRaises(check_contract.CannotCheck):
            check_contract.read_spec(url)


class TestSkillsNameOnlyTheContract(unittest.TestCase):
    CONTRACT = {
        "operations": [
            "POST /v1/toque/sms/single",
            "POST /v1/toque/sms/bulk",
            "GET /v1/toque/sms/bulk",
            "GET /v1/toque/sms/bulk/{bulkId}/messages",
            "POST /v1/toque/sms/bulk/{bulkId}/cancel",
        ],
        "commands": {
            "sms check": ["--template", "--csv", "--upload", "--from"],
            "sms send": ["--template", "--csv", "--upload", "--from"],
            "sms single": ["--to", "--message", "--from"],
            "sms status": ["--id"],
            "sms list": ["--limit"],
            "version": [],
        },
    }
    SCRIPT_FLAGS = {"--again", "--dir", "--dry-run"}

    def unknown(self, text):
        return unknown_names(text, self.CONTRACT, self.SCRIPT_FLAGS)

    RIGHT = [
        # commands and their flags, in inline code and in blocks
        "`toque sms check --template msg.txt --csv=people.csv`",
        "```sh\ntoque sms send --template msg.txt \\\n  --csv people.csv \\\n  --from 600000001\n```",
        "```\n$ toque sms status --id x\n! toque version\nFOO=1 toque sms list --limit 5\n```",
        "`\"$HOME/.local/bin/toque\" version` and `$TOQUE sms list` and `${TOQUE} sms list` and `toque.exe version`",
        "`x=$(toque sms status --id 1)`",
        "`toque sms status --id \"$BULK_ID\" | jq --raw-output .status`",
        "`toque sms single --to 600000001 --message \"a --bogus; b\"`",
        "`toque sms single --message \"$(cat m.txt)\" --to 600000001`",
        "`toque sms check --help` and `toque --help` and `toque sms --help`",
        "`toque sms` and `toque sms ...` and `toque sms <command>` and `toque`",
        "`toque sms send [--upload ID] [--from NUMBER]`",
        "`toque sms send --csv FILE | --upload ID`",
        # a command that is not toque is not looked at
        "`psql --csv`, `mysql --batch`, `npm install --save`, `docker run --rm`, `sqlite3 --csv`, `bq --format=json`",
        "`sqlcmd --foo`, `gh issue list --label x`, `recipients.py build --phone 1`, `git push --force`",
        "```sh\npsql --csv\ngh issue list --label x\n```",
        # a flag alone is right if toque or a script of the plugin has it
        "look in `toque sms list`, once more after a minute. Use `--again` only after they have seen that",
        "use `--again` of `send-campaign.sh`, and pass `--dir` to `install-cli.sh`",
        "Send with `toque sms send` and follow it with `toque sms status`. A large list goes with `--upload`.",
        "`toque version` 0.6.1 or later: without it, use `--csv`",
        "`-m, --message`, `[--from]` and `--csv FILE | --upload ID`; short flags such as -z are not looked at",
        "`toque sms status` takes `--again`, as `psql --csv` does not",
        # where a command can start, and what is not toque's
        "`toque sms status --id 1 && git --amend` and `toque sms status --id 1) git --afterparen`",
        "`toque sms send (--upload ID | --csv FILE)`",
        "```yaml\n- run: npm ci --ignore-scripts\n- run: gh issue create --title \"x\"\n  if: ${{ always() }}\n```",
        "```yaml\n- run: toque sms check --template m\n- run: toque version\n```",
        "```sh\nif ! toque sms status --id 1; then echo no; fi\n"
        "for part in parts/*.csv; do toque sms check --csv \"$part\" --from 6; done\n```",
        "`toque = 5` and `toque := 5` and `toque ...` and `toque \u2026 --help` and `toque <command> --help`",
        "`psql --no-align\n--tuples-only`",
        "`toque sms single --to 600000001 --message \"--quoted\"`",
        "A job that checks and sends:\n\n```yaml\njobs:\n  send:\n    steps:\n      - run: |\n          toque sms check --template m --csv c\n```",
        # in prose, `toque` is also the name of the service
        "toque is a service. Visit toque.cc. toque sms single sends one message. The toque version is new.",
        # paths
        '"/v1/toque/sms/bulk/%s/messages"',
        '"/v1/toque/sms/bulk/{}/messages".format(id)',
        "`/v1/toque/sms/bulk/${job.id}/messages` and /v1/toque/sms/bulk/${encodeURIComponent(id)}/messages",
        "/v1/toque/sms/bulk/{$job->id}/messages and /v1/toque/sms/bulk/{bulk_id}/cancel",
        '"/v1/toque/sms/bulk/" + id',
        'BASE = "https://api.toque.cc/v1/toque/sms"',
        "`/v1/...` and /v1/ and **/v1/toque/sms/single** and _/v1/toque/sms/single_ and (/v1/toque/sms/single).",
        "curl \"$API/v1/toque/sms/bulk/{id}/messages?limit=5\" /v1/toque/sms/bulk/$BULK_ID/cancel",
        "/v1/toque/sms/bulk/<id>/cancel /v1/toque/sms/bulk/:id/cancel /v1/toque/sms/bulk/sms-bulk-0123456789abcdef-01/cancel",
    ]

    REPORTED = [
        ("toque sms nothing", ["command `toque sms nothing`"]),
        ("`toque sms nothing --id 1`", ["command `toque sms nothing`"]),
        ("`toque.exe sms nothing`", ["command `toque sms nothing`"]),
        ('`"$HOME/.local/bin/toque" sms nothing`', ["command `toque sms nothing`"]),
        ("`$TOQUE sms nothing` and `${TOQUE} sms nothing`", ["command `toque sms nothing`"]),
        ("`x=$(toque sms nothing)` and `a | toque sms nothing`", ["command `toque sms nothing`"]),
        ("```\nFOO=1 toque sms nothing\n```", ["command `toque sms nothing`"]),
        ("`toque login`", ["command `toque login`"]),
        ("`toque sms send --template a --bogus`", ["flag `--bogus` of `toque sms send`"]),
        ("`toque sms send --csv FILE | --bogus ID`", ["flag `--bogus` of `toque sms send`"]),
        ("`toque sms send [--bogus]`", ["flag `--bogus` of `toque sms send`"]),
        ("`toque sms single --message \"$(cat m.txt)\" --bogus 1`", ["flag `--bogus` of `toque sms single`"]),
        ('`toque sms single --message "a; b" --bogus`', ["flag `--bogus` of `toque sms single`"]),
        ("`toque sms single --to 1 | cat; toque sms status --bogus`", ["flag `--bogus` of `toque sms status`"]),
        ("```\ntoque sms check --template a \\\n  --bogus\n```", ["flag `--bogus` of `toque sms check`"]),
        ("toque version --short", ["flag `--short`"]),
        ("`toque version --short`", ["flag `--short` of `toque version`"]),
        ("`toque sms check` takes:\n\n- `--bogus`\n- `--template`\n", ["flag `--bogus`"]),
        ("`-b, --bogus`", ["flag `--bogus`"]),
        ("`[--bogus]`", ["flag `--bogus`"]),
        ("`--csv FILE | --bogus ID`", ["flag `--bogus`"]),
        ("Use `toque sms check --template a`, and add --bogus.", ["flag `--bogus`"]),
        ("toque sms status --identity 1", ["flag `--identity`"]),
        ("`/v1/toque/sms/nothing`", ["path `/v1/toque/sms/nothing`"]),
        ("`toque --version`", ["command `toque --version`"]),
        ("`toque --api-key K sms list`", ["command `toque --api-key`"]),
        ("`toque sms --bogus`", ["command `toque sms --bogus`"]),
        ("`toque sms --json list`", ["command `toque sms --json`"]),
        ("```yaml\n- run: toque sms yamlword --template m\n```", ["command `toque sms yamlword`"]),
        ("```yaml\n- run: toque sms check --yamlflag\n```", ["flag `--yamlflag` of `toque sms check`"]),
        ("```sh\nif ! toque sms ifword; then echo no; fi\n```", ["command `toque sms ifword`"]),
        ("```sh\nfor part in parts/*.csv; do toque sms check --csv \"$part\" --loopflag; done\n```",
         ["flag `--loopflag` of `toque sms check`"]),
        ("```sh\nwhile true; do toque sms whileword; done\n```", ["command `toque sms whileword`"]),
        ("```sh\nuntil false; do toque sms untilword; done\n```", ["command `toque sms untilword`"]),
        ("```sh\nif a; then toque sms thenword; else toque sms elseword; fi\n```",
         ["command `toque sms thenword`", "command `toque sms elseword`"]),
        ("```sh\nwhile toque sms whilecheck; do sleep 1; done\nuntil toque sms untilcheck; do sleep 1; done\n```",
         ["command `toque sms whilecheck`", "command `toque sms untilcheck`"]),
        ("```sh\nif a; then b; elif toque sms elifword; then c; fi\n```", ["command `toque sms elifword`"]),
        ("```sh\ntoque sms check \\\n--nospace\n```", ["flag `--nospace` of `toque sms check`"]),
        ("`toque\nlogin`", ["command `toque login`"]),
        ("`echo $(toque sms subshellword)`", ["command `toque sms subshellword`"]),
        ("`true && toque sms andword`", ["command `toque sms andword`"]),
        ("`toque sms send (--parenflag ID)`", ["flag `--parenflag` of `toque sms send`"]),
        ("```\n$ toque sms dollarword\n```", ["command `toque sms dollarword`"]),
        ("```\n! toque sms bangword\n```", ["command `toque sms bangword`"]),
        ("/v1/toque/sms/bulk/{a b}/nothing", ["path `/v1/toque/sms/bulk/{a b}/nothing`"]),
        ("/v1/toque/sms/bulk/x/nothing", ["path `/v1/toque/sms/bulk/x/nothing`"]),
        ("/v1/toque/sms/bulk/messages", ["path `/v1/toque/sms/bulk/messages`"]),
        ("/v1/toque/sms/bulk/{id}/messages/more", ["path `/v1/toque/sms/bulk/{id}/messages/more`"]),
        # where a paragraph ends: a backtick with no pair in one does not take the code of the next
        ("a lone ` here\n\n`toque login`", ["command `toque login`"]),
        ("a lone ` here\n## `toque login`", ["command `toque login`"]),
        ("a lone ` here\n- `toque login`", ["command `toque login`"]),
        ("a lone ` here\n* `toque login`", ["command `toque login`"]),
        ("a lone ` here\n+ `toque login`", ["command `toque login`"]),
        ("a lone ` here\n1. `toque login`", ["command `toque login`"]),
        ("a lone ` here\n2) `toque login`", ["command `toque login`"]),
        ("a lone ` here\n| `toque login` | x |", ["command `toque login`"]),
        ("a lone ` here\n```\nls\n```\n`toque login`", ["command `toque login`"]),
        ("a lone ` here\n~~~\nls\n~~~\n`toque login`", ["command `toque login`"]),
    ]

    def test_what_is_right_is_not_reported(self):
        for text in self.RIGHT:
            with self.subTest(text):
                self.assertEqual(self.unknown(text), [])

    def test_what_is_not_in_the_contract_is_reported(self):
        for text, expected in self.REPORTED:
            with self.subTest(text):
                self.assertEqual(self.unknown(text), expected)

    def test_a_folder_is_read_and_each_name_has_its_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a").mkdir()
            (folder / "a/SKILL.md").write_text("toque sms nothing\n", encoding="utf-8")
            (folder / "a/more.md").write_text("`toque sms send --bogus` and /v1/toque/sms/nothing\n", encoding="utf-8")
            (folder / "b.md").write_text("`toque sms check --template a`\n", encoding="utf-8")
            self.assertEqual(len(skill_files(folder)), 3)
            self.assertEqual(
                unknown_in_folder(folder, self.CONTRACT),
                [
                    "a/SKILL.md: command `toque sms nothing`",
                    "a/more.md: flag `--bogus` of `toque sms send`",
                    "a/more.md: path `/v1/toque/sms/nothing`",
                ],
            )

    def test_a_folder_that_is_not_there_has_no_skills(self):
        self.assertEqual(skill_files(Path(tempfile.gettempdir()) / "toque-no-such-folder"), [])

    def test_the_flags_of_the_scripts_are_read_from_their_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "run.sh").write_text("# --one and --two-words\nuse --three=1\n", encoding="utf-8")
            self.assertEqual(script_flags(Path(tmp)), {"--one", "--two-words", "--three"})

    def test_skills_name_only_the_contract(self):
        contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        self.assertTrue(skill_files(SKILLS), "no skill was read")
        problems = unknown_in_folder(SKILLS, contract, script_flags(SCRIPTS))
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_contract_has_only_what_the_skills_name(self):
        # A name that nobody uses would open an issue the day that it goes away.
        contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        text = "\n\n".join(path.read_text(encoding="utf-8") for path in skill_files(SKILLS))
        words = " ".join(text.split())
        for operation in contract["operations"]:
            with self.subTest(operation):
                self.assertRegex(words, re.escape(operation) + r"(?![/\w{])")
        for error_type in contract["error_types"]:
            with self.subTest(error_type):
                self.assertIn(f"`{error_type}`", text)

        def named(commands):
            return unknown_names(text, {**contract, "commands": commands}, script_flags(SCRIPTS))

        commands = contract["commands"]
        for command, flags in commands.items():
            with self.subTest(command):
                self.assertTrue(named({name: flags for name, flags in commands.items() if name != command}))
            for flag in flags:
                with self.subTest(command, flag=flag):
                    here = {**commands, command: [f for f in flags if f != flag]}
                    nowhere = {name: [f for f in those if f != flag] for name, those in commands.items()}
                    # With its command, or alone, which can be of any command that has it.
                    self.assertTrue(named(here) or f"flag `{flag}`" in named(nowhere))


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
