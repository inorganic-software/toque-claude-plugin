"""Checks that what the plugin's skills name still exists in the API and in the `toque` command.

Exit 0: nothing is missing. Exit 1: one line for each thing that is missing or changed. Exit 2: it could not check.
"""
import argparse
import hashlib
import http.client
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, NamedTuple, Optional

DEFAULT_CONTRACT = Path(__file__).resolve().parent.parent / "tests" / "contract.json"
SPEC_URL = "https://api.toque.cc/openapi.yaml"
# Where the texts on repeating a send are: these operations, the description of the API, and the schemas that the
# two operations that send reach by $ref. Each operation is given with the method and path that the contract lists.
RESEND_OPERATIONS = {
    "SendSingleSMS": "POST /v1/toque/sms/single",
    "CreateBulkSMS": "POST /v1/toque/sms/bulk",
    "GetBulkSMSMessages": "GET /v1/toque/sms/bulk/{bulkId}/messages",
}
SENDING_OPERATIONS = ("SendSingleSMS", "CreateBulkSMS")
METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
ATTEMPTS = 3
RETRY_DELAY = 2  # seconds, times the number of the attempt
DOWNLOAD_TIMEOUT = 30
TOQUE_TIMEOUT = 30


class CannotCheck(Exception):
    pass


class MissingOperation(Exception):
    pass


class MissingRules(Exception):
    """A place with rules on repeating a send that is not in the spec."""


class Operation(NamedTuple):
    method: str
    path: str
    id: Optional[str]
    block: List[str]  # its lines, from the method line to the next one


KEY_RE = re.compile(r"""^["']?([^\s"':]+)["']?:(?:\s|$)""")
BLOCK_SCALAR_RE = re.compile(r""":\s*[|>][+-]?\d*\s*(#.*)?$""")
REF_RE = re.compile(r"""\$ref:\s*["']?#/components/schemas/([\w.-]+)""")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _children(lines: List[str]) -> dict:
    """The keys of the first level of some lines, each with its lines. This is all of YAML that is read."""
    children = {}
    level = None
    current = None
    scalar_indent = None  # inside a block scalar, a line that looks like a key is text
    for line in lines:
        stripped = line.strip()
        if not stripped or (stripped.startswith("#") and scalar_indent is None):
            if current is not None:
                current.append(line)
            continue
        indent = _indent(line)
        if scalar_indent is not None and indent > scalar_indent:
            current.append(line)
            continue
        scalar_indent = None
        if level is None:
            level = indent
        match = KEY_RE.match(stripped) if indent == level else None
        if match:
            current = children.setdefault(match.group(1), [])
            current.append(line)
        elif current is not None:
            current.append(line)
        if BLOCK_SCALAR_RE.search(stripped):
            scalar_indent = indent
    return children


def _section(spec: str, key: str) -> List[str]:
    """The lines under a key of the first level of the document."""
    lines = spec.splitlines()
    for number, line in enumerate(lines):
        if re.match(rf"^{re.escape(key)}:\s*(#.*)?$", line):
            body = []
            for line in lines[number + 1:]:
                if line.strip() and not line.startswith((" ", "#")):
                    break
                body.append(line)
            return body
    return []


def _text(lines: List[str]) -> str:
    """The text of some lines with runs of white space made one, and the lines that are only a comment left out."""
    kept = []
    scalar_indent = None
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        indent = _indent(line)
        if scalar_indent is not None and indent <= scalar_indent:
            scalar_indent = None
        if scalar_indent is None:
            if stripped.startswith("#"):
                continue
            if BLOCK_SCALAR_RE.search(stripped):
                scalar_indent = indent
        kept.append(stripped)
    return " ".join(" ".join(kept).split())


def operations(spec: str) -> List[Operation]:
    """The operations of `paths:`, read by lines and indentation: there is no YAML parser in the standard library."""
    found = []
    for path, path_lines in _children(_section(spec, "paths")).items():
        if not path.startswith("/"):
            continue
        for method, lines in _children(path_lines[1:]).items():
            if method.lower() in METHODS:
                ident = re.search(r"""^\s*operationId:\s*["']?([^\s"']+)""", "\n".join(lines), re.M)
                found.append(Operation(method.upper(), path, ident.group(1) if ident else None, lines))
    return found


def rules_hash(spec: str) -> str:
    """The hash of the texts on repeating a send: the description of the API, the three operations, and the schemas
    that the two operations that send reach by $ref (directly or through another schema), each once, by name."""
    by_id = {op.id: op for op in operations(spec) if op.id}
    for wanted in RESEND_OPERATIONS:
        if wanted not in by_id:
            raise MissingOperation(wanted)
    info = _children(_section(spec, "info")).get("description")
    if not info:
        raise MissingRules("the description of the API")
    schemas = _children(_children(_section(spec, "components")).get("schemas", [])[1:])
    reached = {}
    pending = [name for op in SENDING_OPERATIONS for name in REF_RE.findall("\n".join(by_id[op].block))]
    while pending:
        name = pending.pop()
        if name in reached:
            continue
        if name not in schemas:
            raise MissingRules(f"the schema {name}")
        reached[name] = schemas[name]
        pending += REF_RE.findall("\n".join(schemas[name]))
    parts = [info] + [by_id[op].block for op in RESEND_OPERATIONS] + [reached[name] for name in sorted(reached)]
    text = "\n".join(_text(part) for part in parts)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_spec(source: str) -> str:
    if re.match(r"https?://", source):
        raw = _download(source)
    else:
        try:
            raw = Path(source).read_bytes()
        except OSError as error:
            raise CannotCheck(f"cannot read {source}: {error}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CannotCheck(f"{source} is not the OpenAPI reference: it is not text")
    if not re.search(r"^openapi:", text, re.M):
        raise CannotCheck(f"{source} is not the OpenAPI reference: it has no openapi line")
    return text


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "contract-check"})
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as answer:
                return answer.read()
        except (OSError, http.client.HTTPException, urllib.error.URLError) as error:
            last = error
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            if attempt < ATTEMPTS:
                time.sleep(RETRY_DELAY * attempt)
    raise CannotCheck(f"cannot download {url} after {ATTEMPTS} tries: {last}")


def read_help(toque: str, command: str) -> Optional[str]:
    """The help of a command, or None when `toque` does not have it."""
    words = command.split()
    try:
        result = subprocess.run(
            [toque, *words, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=TOQUE_TIMEOUT,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CannotCheck(f"cannot run {toque}: {error}")
    if result.returncode != 0:
        if "unknown command" in result.stdout + result.stderr:
            return None
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()[:1]
        raise CannotCheck(f"`toque {command} --help` ended with {result.returncode}: {' '.join(detail)}")
    # An unknown word after a command gets the help of that command, so the help must be of this one.
    listed = _flag_lines(result.stdout)
    owner = next((m for m in (re.match(r"^\s+-h, --help\S*\s+help for (\S+)\s*$", l) for l in listed) if m), None)
    if not owner:
        raise CannotCheck(f"the help of `toque {command}` cannot be read")
    return result.stdout if owner.group(1) == words[-1] else None


def _flag_lines(help_text: str) -> List[str]:
    """The lines of the lists `Flags:` and `Global Flags:`, not the text of the help."""
    lines = []
    listing = False
    for line in help_text.splitlines():
        if re.match(r"^(Global )?Flags:\s*$", line):
            listing = True
        elif not line.strip():
            listing = False
        elif listing:
            lines.append(line)
    return lines


def flags_of(help_text: str) -> set:
    found = (re.match(r"^\s+(?:-\w,\s+)?(--[\w-]+)", line) for line in _flag_lines(help_text))
    return {m.group(1) for m in found if m}


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text) is not None


def check(spec: str, toque: str, contract: dict) -> List[str]:
    found = operations(spec)
    if not found:
        raise CannotCheck("the OpenAPI reference has no operation in it")
    problems = []
    have = {f"{op.method} {op.path}" for op in found}
    problems += [f"missing operation: {op}" for op in contract["operations"] if op not in have]
    problems += [f"missing error type: {t}" for t in contract["error_types"] if not _has_word(spec, t)]
    for command, flags in contract["commands"].items():
        help_text = read_help(toque, command)
        if help_text is None:
            problems.append(f"missing command: toque {command}")
            continue
        present = flags_of(help_text)
        problems += [f"missing flag: toque {command} {flag}" for flag in flags if flag not in present]
    try:
        actual = rules_hash(spec)
    except MissingOperation as error:
        # Said already when the contract lists its method and path.
        if f"missing operation: {RESEND_OPERATIONS[error.args[0]]}" not in problems:
            problems.append(f"missing operation: {error.args[0]} (the rules on repeating a send could not be compared)")
    except MissingRules as error:
        problems.append(f"missing: {error.args[0]}, so the rules on repeating a send could not be compared")
    else:
        if actual != contract["resend_rules_sha256"]:
            problems.append(
                f"changed: the texts on repeating a send are not the ones the skills were written for (hash "
                f"{actual}, expected {contract['resend_rules_sha256']}); they are in the description of the API, in "
                f"{', '.join(RESEND_OPERATIONS)} and in the schemas that the first two reach by $ref. "
                f"Read them again, correct the skills if the rules on repeating a send changed, "
                f"and then write {actual} as resend_rules_sha256 in tests/contract.json"
            )
    return problems


def load_contract(path: str) -> dict:
    try:
        contract = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CannotCheck(f"cannot read the contract {path}: {error}")
    if not isinstance(contract, dict):
        raise CannotCheck(f"the contract {path} is not an object")
    for part, kind in (("operations", list), ("error_types", list), ("commands", dict), ("resend_rules_sha256", str)):
        if not isinstance(contract.get(part), kind):
            raise CannotCheck(f"the contract {path} has no {part}, or not as a {kind.__name__}")
    return contract


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="check_contract.py")
    parser.add_argument("--spec", default=SPEC_URL, help="the OpenAPI reference: a file or an URL")
    parser.add_argument("--toque", required=True, help="the `toque` to read the help of")
    parser.add_argument("--contract", default=str(DEFAULT_CONTRACT), help="what the skills name")
    args = parser.parse_args(argv)
    try:
        problems = check(read_spec(args.spec), args.toque, load_contract(args.contract))
    except CannotCheck as error:
        print(f"cannot check: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # the daily run must say it could not check, never that something is missing
        print(f"cannot check: unexpected {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
