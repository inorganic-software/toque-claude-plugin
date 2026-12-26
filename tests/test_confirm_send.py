import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from tests.shell import run_sh

HOOKS = Path(__file__).resolve().parent.parent / "plugins/toque/hooks"

ASKS = [
    "toque sms send -t m.txt -d r.csv",
    "./toque sms single --to 600000001 -m hi",
    "~/.local/bin/toque --api-url http://x sms send --csv a",
    r"C:\new\toque.exe sms send -t a",
    "toque \\\n  sms \\\n  send -t a",
    'toque sms "send" -t a',
    "toque sms check -t a -d b && toque sms send -t a -d b",
    'bash -c "toque sms send -t a -d b"',
    "for f in *.csv; do toque sms send -t m -d $f; done",
    "toque sms send --help && toque sms send -t a -d b",
    "sh /p/scripts/send-campaign.sh toque-campaigns/x",
    'curl -X POST https://api.toque.cc/v1/toque/sms/single -d "{}"',
    "curl -sF a=@b https://api.toque.cc/v1/toque/sms/bulk",
    "http POST https://api.toque.cc/v1/toque/sms/single a=b",
    "python3 -c \"import requests; requests.post('https://api.toque.cc/v1/toque/sms/bulk')\"",
    "Invoke-RestMethod -Method Post https://api.toque.cc/v1/toque/sms/bulk",
    # The CLI by another name, or with its words apart.
    "$(command -v toque) sms send -t a -d b",
    'BIN=~/bin/toque-linux-amd64; "$BIN" sms send -t a -d b',
    '"${TOQUE_BIN}" sms single --to 600000001 -m hi',
    "& $exe sms send -t a -d b",
    '& "C:\\Program Files\\toque\\toque.exe" sms send -t a -d b',
    'toque -k "$(pass show toque | head -1)" sms send -t a -d b',
    "for step in check send; do toque sms $step -t a -d b; done",
    'ARGS="sms send -t a -d b"; toque $ARGS',
    "python3 -c \"import subprocess; subprocess.run(['toque', 'sms', 'send', '-t', 'a'])\"",
    "Start-Process toque -ArgumentList 'sms','send','-t','a'",
    "toque `\n  sms `\n  send -t a",
    "toque sms send --help\ntoque sms send -t a -d b",
    # The API with its address in parts, or from another client.
    'API=https://api.toque.cc/v1/toque; curl -d @b.json "$API/sms/single"',
    "http -f https://api.toque.cc/v1/toque/sms/bulk sms_template_file@m.txt user_data_csv@r.csv",
    "python3 -c \"import requests as r; r.post('https://api.toque.cc/v1/toque/sms/single', json={})\"",
    "node -e \"https.request({host: 'api.toque.cc', path: '/v1/toque/sms/single', method: 'POST'})\"",
    "php -r '$c = curl_init(\"https://api.toque.cc/v1/toque/sms/single\"); curl_exec($c);'",
    '$http.PostAsync("https://api.toque.cc/v1/toque/sms/bulk", $form)',
]

PASSES = [
    "toque sms check --no-preview -t m.txt -d r.csv",
    "toque sms check -t send.txt -d r.csv",
    "toque sms list --limit 1",
    "toque sms status --id x",
    "toque sms send --help",
    "toque sms single -h",
    "toque sms cancel --id x --yes",
    "cat toque-campaigns/a/sent.txt",
    "curl https://api.toque.cc/v1/toque/sms/bulk?limit=1",
    "curl https://api.toque.cc/v1/toque/sms/single/history",
    "curl -F a=@b https://api.toque.cc/v1/toque/sms/bulk/check",
    'curl -d "{}" https://api.toque.cc/v1/toque/sms/bulk/uploads',
    "curl -X POST https://api.toque.cc/v1/toque/sms/bulk/sms-bulk-1-2/cancel",
    'grep -rn "/v1/toque/sms/single" src',
    'git commit -m "send sms"',
    "npm test",
    "curl -sf https://api.toque.cc/v1/toque/sms/bulk?limit=1",
    "Invoke-RestMethod -Method Get https://api.toque.cc/v1/toque/sms/bulk?limit=1 -Headers $headers",
    "npm test -- src/sms/single.test.ts && curl -s localhost:3000/health",
    "git commit -m \"$(cat <<'EOF'\nfeat: one sms for each send\nEOF\n)\"",
]


class ConfirmSendTest(unittest.TestCase):
    def hook(self, command, description="Run it", env=None, **fields):
        """What the hook answers to a command: its `hookSpecificOutput`, or None when it lets the command go on."""
        event = {
            **fields,
            "permission_mode": "default",
            "tool_name": "Bash",
            "tool_input": {"command": command, "description": description},
            "cwd": "/home/me/toque/send",
        }
        # As Claude Code writes it: no spaces between the fields, and the letters as they are.
        stdin = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        result = run_sh(HOOKS / "confirm-send.sh", stdin=stdin, env={**os.environ, **(env or {})})
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else None

    def assert_asks(self, answer):
        self.assertIsNotNone(answer, "the hook let the command go on")
        self.assertEqual(answer["hookEventName"], "PreToolUse")
        self.assertEqual(answer["permissionDecision"], "ask")

    def test_asks(self):
        for command in ASKS:
            with self.subTest(command=command):
                self.assert_asks(self.hook(command))

    def test_passes(self):
        for command in PASSES:
            with self.subTest(command=command):
                self.assertIsNone(self.hook(command))

    def test_only_the_command_counts(self):
        answer = self.hook(
            "toque sms check -t a -d b",
            description="Check the campaign's SMS before the send",
            transcript_path="/home/me/toque sms send/1.jsonl",
        )
        self.assertIsNone(answer)

    def test_asks_in_any_locale_and_with_any_byte(self):
        for locale in ["C", "en_US.UTF-8"]:
            for text in ["¡Mañana a las 10! 😀", "\udcff\udcf1"]:
                with self.subTest(locale=locale, text=ascii(text)):
                    answer = self.hook(f"toque sms -k {text} send -t a -d b", env={"LC_ALL": locale})
                    self.assert_asks(answer)
                    self.assertIn("envía", answer["permissionDecisionReason"])

    def test_a_long_command_is_answered_in_time(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        timeout = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
        long = 'echo "one more sms; of a | file" >> toque.csv\n' * 10_000
        send = "toque sms send -t a -d b"
        for command, asks in [(long + send, True), (send + "\n" + long, True), (long, False)]:
            start = time.monotonic()
            answer = self.hook(command)
            self.assertLess(time.monotonic() - start, timeout)
            self.assertEqual(answer is not None, asks)

    @unittest.skipIf(os.name == "nt", "Git's sh.exe puts its own tools first in the PATH")
    def test_asks_when_a_tool_fails(self):
        for tool in ["tr", "sed", "grep"]:
            with self.subTest(tool=tool), tempfile.TemporaryDirectory() as tmp:
                broken = Path(tmp) / tool
                broken.write_text("#!/bin/sh\nexit 2\n")
                broken.chmod(0o755)
                self.assert_asks(self.hook("toque sms send -t a", env={"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"}))

    def test_the_reason_says_what_is_at_stake(self):
        reason = self.hook("toque sms send -t a -d b")["permissionDecisionReason"]
        self.assertIn("real SMS", reason)
        self.assertIn("SMS reales", reason)

    def test_the_matcher_covers_every_tool_that_runs_a_command(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["matcher"] for entry in hooks["hooks"]["PreToolUse"]], ["Bash|PowerShell|Monitor"])


if __name__ == "__main__":
    unittest.main()
