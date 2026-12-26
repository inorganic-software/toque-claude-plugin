"""What the skills of the plugin name of the API and of `toque`, and what of it the contract does not have."""

import re
from pathlib import Path
from typing import List, Tuple

# `toque`, with a path before it, in quotes, or as $TOQUE.
_TOQUE = r"""["']?(?:(?:[\w$.{}~-]*/)*toque|\$TOQUE|\$\{TOQUE\})["']?"""
MENTION = re.compile(r"(?<![\w./-])" + _TOQUE + r"\s+(?:sms\s+([A-Za-z][\w-]*)|(version)(?![\w-]))")
FLAG = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")
SEPARATORS = re.compile(r"\|\||\||&&|;|\$\(|\)")
PATH = re.compile(r"/v1/(?:[^\s`\"'),;<>]|<[^\s<>]*>)*")
FENCE = re.compile(r"^\s*(```|~~~)")
NEW_PARAGRAPH = re.compile(r"^\s*(\||#|[-*+]\s|\d+[.)]\s)")
OTHER_PROGRAMS = {"git", "curl", "jq", "python", "python3", "sh", "bash", "claude", "gh", "sed", "grep"}
PARAM = re.compile(r"\{[^{}]+\}|\$\{?\w+\}?|:\w+|<[^<>]+>")

OTHER = "other program"


def _is_other_program(segment: str) -> bool:
    words = [w for w in segment.split() if not re.match(r"^\w+=", w)]
    if not words:
        return False
    first = words[0].strip("\"'").rsplit("/", 1)[-1]
    return first in OTHER_PROGRAMS or first.endswith((".sh", ".py"))


def _scan(text: str, in_code: bool) -> list:
    """What a text says of toque: ("mention", command, flags), ("lead", flags) for flags that come before any command
    in a piece of prose, and ("other",) for a program that is not toque."""
    events = []
    for segment in SEPARATORS.split(text):
        mentions = list(MENTION.finditer(segment))
        if not mentions:
            if in_code and _is_other_program(segment):
                events.append(("other",))
            elif not in_code:
                events.append(("lead", FLAG.findall(segment)))
            continue
        if not in_code:
            events.append(("lead", FLAG.findall(segment[: mentions[0].start()])))
        for number, mention in enumerate(mentions):
            end = mentions[number + 1].start() if number + 1 < len(mentions) else len(segment)
            command = "sms " + mention.group(1) if mention.group(1) else "version"
            events.append(("mention", command, FLAG.findall(segment[mention.end():end])))
    return events


def _paragraphs(text: str) -> Tuple[List[str], List[str]]:
    """The prose, as paragraphs with their lines joined, and the lines of code, with `\\` continuations joined."""
    prose, code = [], []
    paragraph = []
    fenced = False
    pending = ""

    def flush():
        if paragraph:
            prose.append(" ".join(paragraph))
            paragraph.clear()

    for line in text.splitlines():
        if FENCE.match(line):
            flush()
            fenced = not fenced
            if pending:
                code.append(pending)
                pending = ""
        elif fenced:
            if line.rstrip().endswith("\\"):
                pending += line.rstrip()[:-1] + " "
            else:
                code.append(pending + line)
                pending = ""
        elif not line.strip():
            flush()
        else:
            if NEW_PARAGRAPH.match(line):
                flush()
            paragraph.append(line.strip())
    flush()
    return prose, code


def names_in(text: str) -> list:
    """What a text names: ("command", "sms check"), ("flag", "sms check", "--csv") and ("path", "/v1/...")."""
    names = []
    prose, code = _paragraphs(text)
    for line in code:
        for event in _scan(line, in_code=True):
            if event[0] == "mention":
                names.append(("command", event[1]))
                names += [("flag", event[1], flag) for flag in event[2]]
    for paragraph in prose:
        current = None  # the command that the flags that come alone belong to, or OTHER
        for part in re.split(r"(`[^`]+`)", paragraph):
            is_code = len(part) > 1 and part.startswith("`") and part.endswith("`")
            text_of_part = part[1:-1].strip() if is_code else part
            if is_code and text_of_part.startswith("--"):
                events = [("lead", FLAG.findall(SEPARATORS.split(text_of_part)[0]))]
            else:
                events = _scan(text_of_part, in_code=is_code)
            for event in events:
                if event[0] == "mention":
                    current = event[1]
                    names.append(("command", current))
                    names += [("flag", current, flag) for flag in event[2]]
                elif event[0] == "other":
                    current = OTHER
                elif current not in (None, OTHER):
                    names += [("flag", current, flag) for flag in event[1]]
    for match in PATH.finditer(text):
        names.append(("path", re.sub(r"[?#].*$|[.:]+$", "", match.group(0))))
    return names


def _path_fits(path: list, template: list) -> bool:
    """Where the contract has `{id}`, a text has what stands for one: `{x}`, `$X`, `${X}`, `:x`, `<x>`, or a word
    with a digit in it, as a real id has."""
    return len(path) == len(template) and all(
        p == t or (t.startswith("{") and (PARAM.fullmatch(p) or re.search(r"\d", p))) for p, t in zip(path, template)
    )


def unknown_names(text: str, contract: dict) -> list:
    """What `names_in` finds in the text that the contract does not have, each once."""
    templates = [op.split(" ", 1)[1].split("/") for op in contract["operations"]]
    unknown = []
    for name in names_in(text):
        if name[0] == "command":
            if name[1] not in contract["commands"]:
                unknown.append(f"command `toque {name[1]}`")
        elif name[0] == "flag":
            if name[1] in contract["commands"] and name[2] not in contract["commands"][name[1]]:
                unknown.append(f"flag `{name[2]}` of `toque {name[1]}`")
        elif not any(_path_fits(name[1].split("/"), template) for template in templates):
            unknown.append(f"path `{name[1]}`")
    return list(dict.fromkeys(unknown))


def skill_files(folder: Path) -> list:
    return sorted(Path(folder).rglob("*.md")) if Path(folder).is_dir() else []


def unknown_in_folder(folder: Path, contract: dict) -> list:
    """What the skills in a folder name that the contract does not have, each with its file."""
    problems = []
    for path in skill_files(folder):
        text = path.read_text(encoding="utf-8")
        problems += [f"{path.relative_to(folder).as_posix()}: {name}" for name in unknown_names(text, contract)]
    return problems
