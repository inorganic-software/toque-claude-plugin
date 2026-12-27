"""A stand-in for the API of toque.cc, for tests: it sends nothing, and it answers on 127.0.0.1 only.

    python3 tests/fake_api.py --port 8080 --log requests.log [--send ok|cut|cut-once|refuse]

The log has a line for each request, `<METHOD> <path>`, written before the answer. `--send` is what becomes of a request
that sends, a campaign or a single message: it is taken, it is taken and the answer never arrives (always, or only the
first time), or it is refused. A single message with the `X-Idempotency-Key` of another one is that one.
The answers have the fields that https://api.toque.cc/openapi.yaml requires. The campaigns and the messages are the ones
of this run, and a campaign has ended as soon as it is created. A message costs a credit for each of its parts, by its
letters. Of the errors of a check, it knows `invalid_phone` and `message_too_long`.
"""

from __future__ import annotations

import argparse
import csv
import email
import http.server
import io
import json
import re
import threading
from datetime import datetime, timezone

BULK = "/v1/toque/sms/bulk"
SINGLE = "/v1/toque/sms/single"
CREDITS = 1000
MAX_MESSAGE_CHARS = 1600
# The basic alphabet of an SMS, GSM 03.38, and the characters that take two places in it. One character out of it, and
# the whole message goes in UCS-2, where less fits.
BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)
ESCAPED = set("^{}\\[~]|€")


class FakeApi(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, log, send: str = "ok"):
        super().__init__(("127.0.0.1", port), _Handler)
        self.log = log
        self.send = send
        self.lock = threading.Lock()
        self.campaigns: list[dict] = []  # as the API describes each one, the newest first
        self.credits: dict[str, int] = {}  # what each campaign that was sent here has cost
        self.messages: list[dict] = []
        self.keys: list[str] = []  # of each request of a single message, in order
        self.phones: list[str] = []  # the same
        self.by_key: dict[str, dict] = {}


class _Handler(http.server.BaseHTTPRequestHandler):
    server: FakeApi

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._answer("GET")

    def do_POST(self):
        self._answer("POST")

    def do_PUT(self):
        self._answer("PUT")

    def do_PATCH(self):
        self._answer("PATCH")

    def do_DELETE(self):
        self._answer("DELETE")

    def _answer(self, method: str):
        request = f"{method} {self.path.partition('?')[0]}"
        with self.server.lock, open(self.server.log, "a", encoding="utf-8") as log:
            log.write(f"{request}\n")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if len(body) < length:
            return  # nobody waits for the answer
        with self.server.lock:
            try:
                status, answer = self._result(request, body)
            except (AttributeError, LookupError, TypeError, ValueError):
                status, answer = _error(400, "invalid-request", "Invalid Request", "the request cannot be read")
        if self.server.send in ("cut", "cut-once") and request in (f"POST {BULK}", f"POST {SINGLE}"):
            if self.server.send == "cut-once":
                self.server.send = "ok"
            return  # the connection is closed with nothing in it
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if status == 202:
            self.send_header("Location", answer["href"])
        self.end_headers()
        self.wfile.write(data)

    def _result(self, request: str, body: bytes) -> tuple[int, dict]:
        campaigns, messages = self.server.campaigns, self.server.messages
        if request == f"GET {BULK}":
            return 200, {"items": campaigns, "links": {"self": BULK}}
        if request == f"GET {SINGLE}/history":
            return 200, {"items": messages, "links": {"self": f"{SINGLE}/history"}}
        if request == "GET /v1/checkout/balance":
            left = self._credits_left()
            return 200, {
                "available_credits": left, "used_credits": CREDITS - left, "total_purchased": CREDITS,
                "is_unlimited": False,
            }  # fmt: skip
        for campaign in campaigns:
            if request == f"GET {BULK}/{campaign['id']}":
                return 200, campaign
        if request in (f"POST {BULK}", f"POST {BULK}/check"):
            fields = self._form(body)
            if "user_data_upload_id" in fields:
                return _no_uploads()
            rows = _rows(fields["user_data_csv"])
            if request.endswith("/check"):
                return 200, _check(*_messages(fields["sms_template_file"], rows), self._credits_left())
            count = len(rows) - 1
            if self.server.send == "refuse":
                return _error(400, "invalid-template", "Invalid Template", "the template is refused, as --send says")
            campaigns.insert(0, _campaign(len(campaigns) + 1, count))
            cost = sum(one["cost"]["credits"] for one in _messages(fields["sms_template_file"], rows)[1])
            self.server.credits[campaigns[0]["id"]] = cost
            return 202, {"href": f"{BULK}/{campaigns[0]['id']}"}
        if request == f"POST {BULK}/uploads":
            return _no_uploads()
        if request == f"POST {SINGLE}":
            if self.server.send == "refuse":
                return _error(400, "invalid-request", "Invalid Request", "the message is refused, as --send says")
            asked = json.loads(body)
            cost = _cost(asked.get("message", ""))["credits"]
            message = _message(len(messages) + 1, asked["phoneNumber"], cost)
            key = self.headers.get("X-Idempotency-Key") or ""
            self.server.phones.append(message["phoneNumber"])
            self.server.keys.append(key)
            if key in self.server.by_key:
                message = self.server.by_key[key]
            else:
                messages.insert(0, message)
            if key:
                self.server.by_key[key] = message
            return 200, {
                "success": True, "messageId": message["messageId"], "creditsRemaining": self._credits_left(),
            }  # fmt: skip
        return _error(404, "not-found", "Not Found", "there is nothing here")

    def _credits_left(self) -> int:
        used = sum(message["creditsCharged"] for message in self.server.messages)
        used += sum(self.server.credits.get(one["id"], one["totalMessages"]) for one in self.server.campaigns)
        return CREDITS - used

    def _form(self, body: bytes) -> dict[str, str]:
        form = email.message_from_bytes(f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body)
        return {
            part.get_param("name", header="Content-Disposition"): part.get_payload(decode=True).decode("utf-8")
            for part in form.get_payload()
        }


def _now() -> str:
    return f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def _error(status: int, code: str, title: str, detail: str) -> tuple[int, dict]:
    return status, {
        "type": f"https://api.toque.cc/errors/{code}", "title": title, "status": status, "detail": detail,
    }  # fmt: skip


def _no_uploads() -> tuple[int, dict]:
    return _error(
        400, "large-campaigns-unavailable", "Large Campaigns Unavailable",
        "large campaigns are not available: split the CSV into files of at most 200 KB, each with the header row",
    )  # fmt: skip


def _rows(text: str) -> list[tuple[int, list[str]]]:
    """The rows of a CSV that have something, each with the line of the file where it starts."""
    reader, rows, line = csv.reader(io.StringIO(text, newline="")), [], 1
    for row in reader:
        if row:
            rows.append((line, row))
        line = reader.line_num + 1
    return rows


def _messages(template: str, rows: list[tuple[int, list[str]]]) -> tuple[list[dict], list[dict]]:
    """The errors of the rows, and the messages of the others, as the check gives each one."""
    (_, headers), *people = rows
    names = [re.sub(r"[_\-\s]", "", header).casefold() for header in headers]
    errors, messages = [], []
    for line, row in people:
        values = dict(zip(names, row))
        text = re.sub(r"\{\{\s*\.(\w+)\s*\}\}", lambda name: values.get(name[1].casefold(), ""), template)
        if not re.fullmatch("[67][0-9]{8}", values["phone"]):
            errors.append({
                "code": "invalid_phone", "row": line,
                "message": "the phone number must be a Spanish mobile: 9 digits starting with 6 or 7, without prefix",
            })  # fmt: skip
        elif len(text) > MAX_MESSAGE_CHARS:
            errors.append({
                "code": "message_too_long", "row": line,
                "message": f"the message has {len(text)} characters, and an SMS takes {MAX_MESSAGE_CHARS} at most",
            })  # fmt: skip
        else:
            messages.append({"row": line, "text": text, "cost": _cost(text)})
    return errors, messages


def _cost(text: str) -> dict:
    out = [char for char in dict.fromkeys(text) if char not in BASIC | ESCAPED]
    if out:
        encoding, unit, one, each = "UCS-2", "utf16_code_unit", 70, 67
        units = len(text.encode("utf-16-le", "surrogatepass")) // 2
    else:
        encoding, unit, one, each = "GSM-7", "septet", 160, 153
        units = len(text) + sum(char in ESCAPED for char in text)
    parts = 1 if units <= one else -(-units // each)
    return {
        "ruleSet": "generic-3gpp-23.038", "encoding": encoding, "characters": len(text), "billableUnits": units,
        "unit": unit, "singlePartLimit": one, "multiPartLimit": each, "parts": parts, "creditsPerPart": 1,
        "credits": parts, "doubleUnitChars": units - len(text), **({"ucs2Triggers": out[:10]} if out else {}),
    }  # fmt: skip


def _check(errors: list[dict], messages: list[dict], balance: int) -> dict:
    count, credits = len(messages), sum(message["cost"]["credits"] for message in messages)
    ucs2 = sum(message["cost"]["encoding"] == "UCS-2" for message in messages)
    return {
        "valid": not errors, "errors": errors, "errorCount": len(errors), "warnings": [], "warningCount": 0,
        "totalMessages": count, "creditsRequired": credits, "encodings": {"gsm7": count - ucs2, "ucs2": ucs2},
        "maxParts": max((message["cost"]["parts"] for message in messages), default=0),
        "balance": balance, "creditsMissing": max(0, credits - balance), "previews": messages[:3],
    }  # fmt: skip


def _campaign(number: int, count: int) -> dict:
    return {
        "id": f"sms-bulk-{number:016x}-{number:08x}", "status": "completed", "totalMessages": count,
        "processed": count, "failedCount": 0, "notSentCount": 0, "unconfirmedCount": 0, "createdAt": _now(),
    }  # fmt: skip


def _message(number: int, phone: str, credits: int) -> dict:
    return {
        "id": f"sms-{number}", "phoneNumber": phone, "from": "600000000", "status": "delivered",
        "messageId": f"msg-{number:012x}", "creditsCharged": credits, "createdAt": _now(),
    }  # fmt: skip


def main():
    parser = argparse.ArgumentParser(description="A stand-in for the API of toque.cc, for tests, on 127.0.0.1.")
    parser.add_argument("--port", metavar="N", type=int, required=True, help="the port, or 0 for a free one")
    parser.add_argument("--log", metavar="FILE", required=True, help="the file for the requests, one in each line")
    ways = ("ok", "cut", "cut-once", "refuse")
    parser.add_argument("--send", choices=ways, default="ok", help="what becomes of a send")
    args = parser.parse_args()
    with FakeApi(args.port, args.log, args.send) as api:
        print(f"Listening on http://127.0.0.1:{api.server_port}", flush=True)
        try:
            api.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
