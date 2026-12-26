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
# The operations whose texts say what happens when a send is repeated.
RESEND_OPERATIONS = ("SendSingleSMS", "CreateBulkSMS")
METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
ATTEMPTS = 3
RETRY_DELAY = 2  # seconds, times the number of the attempt
DOWNLOAD_TIMEOUT = 30
TOQUE_TIMEOUT = 30


class CannotCheck(Exception):
    pass


class MissingOperation(Exception):
    pass


class Operation(NamedTuple):
    method: str
    path: str
    id: Optional[str]
    block: str  # from its method line to the next one


def operations(spec: str) -> List[Operation]:
    """The operations of `paths:`, read by lines and indentation: there is no YAML parser in the standard library."""
    found = []
    in_paths = False
    path_indent = method_indent = None
    path = None
    current = None  # [method, path, lines]

    def close():
        nonlocal current
        if current:
            block = "\n".join(current[2])
            ident = re.search(r"^\s*operationId:\s*(\S+)", block, re.M)
            found.append(Operation(current[0], current[1], ident.group(1) if ident else None, block))
        current = None

    for line in spec.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            if current:
                current[2].append(line)
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_paths:
            in_paths = line.rstrip() == "paths:"
            continue
        if indent == 0:
            break
        if path_indent is None:
            path_indent = indent
        if indent == path_indent:
            close()
            match = re.match(r"""^["']?(/[^\s"']*)["']?:\s*$""", stripped)
            path, method_indent = (match.group(1) if match else None), None
            continue
        if path is None:
            continue
        match = re.match(r"^(\w+):\s*$", stripped)
        if match and match.group(1) in METHODS and method_indent in (None, indent):
            close()
            method_indent = indent
            current = [match.group(1).upper(), path, [line]]
        elif current and indent > method_indent:
            current[2].append(line)
        else:
            close()
    close()
    return found


def rules_hash(spec: str) -> str:
    """The hash of the texts that say what a repeated send does: the whole of the two operations, white space aside."""
    by_id = {op.id: op for op in operations(spec) if op.id}
    for wanted in RESEND_OPERATIONS:
        if wanted not in by_id:
            raise MissingOperation(wanted)
    text = "\n".join(" ".join(by_id[wanted].block.split()) for wanted in RESEND_OPERATIONS)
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
    owner = re.search(r"^\s+-h, --help\S*\s+help for (\S+)\s*$", result.stdout, re.M)
    if not owner:
        raise CannotCheck(f"the help of `toque {command}` cannot be read")
    return result.stdout if owner.group(1) == words[-1] else None


def flags_of(help_text: str) -> set:
    """The flags that the help lists under `Flags:` and `Global Flags:`, not the ones its text talks about."""
    flags = set()
    listing = False
    for line in help_text.splitlines():
        if re.match(r"^(Global )?Flags:\s*$", line):
            listing = True
        elif not line.strip():
            listing = False
        elif listing:
            match = re.match(r"^\s+(?:-\w,\s+)?(--[\w-]+)", line)
            if match:
                flags.add(match.group(1))
    return flags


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
        # Already said, when the operation went with its method and path.
        if not any(p.startswith("missing operation:") for p in problems):
            problems.append(f"missing operation: {error.args[0]}")
    else:
        if actual != contract["resend_rules_sha256"]:
            problems.append(
                f"changed: the texts of {' and '.join(RESEND_OPERATIONS)} on repeating a send are not the ones "
                f"the skills were written for (hash {actual}, expected {contract['resend_rules_sha256']}). "
                f"Read the two operations again, correct the skills if the rules on repeating a send changed, "
                f"and then write {actual} as resend_rules_sha256 in tests/contract.json"
            )
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="check_contract.py")
    parser.add_argument("--spec", default=SPEC_URL, help="the OpenAPI reference: a file or an URL")
    parser.add_argument("--toque", required=True, help="the `toque` to read the help of")
    parser.add_argument("--contract", default=str(DEFAULT_CONTRACT), help="what the skills name")
    args = parser.parse_args(argv)
    try:
        try:
            contract = json.loads(Path(args.contract).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CannotCheck(f"cannot read the contract {args.contract}: {error}")
        problems = check(read_spec(args.spec), args.toque, contract)
    except CannotCheck as error:
        print(f"cannot check: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
