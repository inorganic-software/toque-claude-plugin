"""What the skills of the plugin name of the API and of `toque`, and what of it the contract does not have."""

import re
from pathlib import Path
from typing import Iterable, List

FENCE = re.compile(r"^\s*(```|~~~)")
SPAN = re.compile(r"`([^`]+)`")
FLAG = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")
PROSE_COMMAND = re.compile(r"(?<![\w./-])toque\s+sms\s+([A-Za-z][\w-]*)")
PLACEHOLDER = re.compile(r"[A-Za-z][\w-]*")
ALWAYS_OK = "--help"


def _without_subshells(code: str):
    """The code with each `$( ... )` made one word, and the text inside each of them, to be read as code too."""
    inner = []
    while True:
        code, found = re.subn(r"\$\(([^()]*)\)", lambda m: inner.append(m.group(1)) or "$X", code)
        if not found:
            return code, inner


def _commands(code: str) -> List[List[str]]:
    """The commands of a line of code, each as its words with their quotes. A command ends at `|`, `&&`, `||`, `;` or
    `)` that is not in quotes; a `|` or a `(` that is followed by a flag belongs to a synopsis, and does not end it."""
    commands, words, word, quote, i = [], [], "", None, 0

    def end_word():
        nonlocal word
        if word:
            words.append(word)
        word = ""

    def end_command():
        nonlocal words
        end_word()
        if words:
            commands.append(words)
        words = []

    while i < len(code):
        char, after = code[i], code[i + 1:].lstrip()
        op = next((o for o in ("&&", "||", ";", "|", ")") if code.startswith(o, i)), None) if not quote else None
        if quote:
            word += char
            quote = None if char == quote else quote
        elif char in "\"'":
            word += char
            quote = char
        elif char.isspace():
            end_word()
        elif op == "|" and after.startswith("--"):  # `--csv FILE | --upload ID`
            end_word()
        elif op:
            end_command()
            i += len(op) - 1
        elif char == "(" and not word and not after.startswith(("--", "[")):
            end_command()
        else:
            word += char
        i += 1
    end_command()
    return commands


def _flag(word: str):
    """The flag that a word is, without the marks of a synopsis. What is in quotes is not a flag."""
    match = re.match(r"^[\[(<]*(--[A-Za-z][\w-]*)", word)
    return match.group(1) if match else None


def _is_toque(word: str) -> bool:
    value = word.strip("\"'")
    return value in ("$TOQUE", "${TOQUE}") or re.search(r"(^|[/\\])toque(\.exe)?$", value) is not None


def _read_code(code: str, contract: dict, every_flag: set) -> list:
    problems = []
    outer, inner = _without_subshells(code)
    for text in inner:
        problems += _read_code(text, contract, every_flag)
    commands = _commands(outer)
    if outer.lstrip().lstrip("[({<").startswith("-"):  # a flag alone: of which command, it does not say
        return problems + [f"flag `{_flag(w)}`" for c in commands for w in c if _flag(w) not in (None, ALWAYS_OK)
                           and _flag(w) not in every_flag]  # fmt: skip
    for words in commands:
        while words and (words[0] in ("$", "!") or re.match(r"^\w+=", words[0])):
            words = words[1:]
        if not words or not _is_toque(words[0]):
            continue  # another program: its flags are not ours
        args = [w.strip("\"'") if not _flag(w) else w for w in words[1:]]
        if args and args[0] == "sms" and len(args) > 1 and PLACEHOLDER.fullmatch(args[1]):
            command, args = "sms " + args[1], args[2:]
        elif args and args[0] == "version":
            command, args = "version", args[1:]
        elif args and args[0] not in ("sms", ALWAYS_OK) and not _flag(args[0]):
            problems.append(f"command `toque {args[0]}`")
            continue
        else:
            continue
        if command not in contract["commands"]:
            problems.append(f"command `toque {command}`")
            continue
        known = contract["commands"][command]
        problems += [f"flag `{_flag(w)}` of `toque {command}`" for w in args
                     if _flag(w) not in (None, ALWAYS_OK) and _flag(w) not in known]  # fmt: skip
    return problems


def _path_ends(text: str) -> list:
    """The `/v1/...` paths of a text: up to a space, a quote or a backtick that is outside braces."""
    paths = []
    for match in re.finditer(r"/v1/", text):
        depth, end = 0, match.start()
        for end, char in enumerate(text[match.start():], match.start()):
            depth += (char == "{") - (char == "}" and depth > 0)
            if depth == 0 and (char.isspace() or char in "\"'`"):
                break
        else:
            end += 1
        path = re.sub(r"[?#].*$", "", text[match.start():end])
        paths.append(re.sub(r"(\.\.\.|[*_.,;:)])+$", "", path))
    return paths


def _path_is_right(path: str, templates: list) -> bool:
    """Right if it is a path of the contract or the start of one, by whole segments. A segment with `{`, `$`, `%`, `<`,
    `:` or a digit stands for a `{param}`."""
    segments = path.split("/")
    if segments[-1] == "":
        segments.pop()
    for template in templates:
        if len(segments) <= len(template) and all(
            s == t or (t.startswith("{") and re.search(r"[{$%<:\d]", s)) for s, t in zip(segments, template)
        ):
            return True
    return False


def unknown_names(text: str, contract: dict, script_flags: Iterable[str] = ()) -> list:
    """What the text names that the contract does not have, each once."""
    every_flag = {f for flags in contract["commands"].values() for f in flags} | set(script_flags)
    code, prose, fenced, pending = [], [], False, ""
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
        elif fenced:
            pending += line.rstrip()[:-1] + " " if line.rstrip().endswith("\\") else line
            if not line.rstrip().endswith("\\"):
                code.append(pending)
                pending = ""
        else:
            code += SPAN.findall(line)
            prose.append(SPAN.sub(" ", line))
    prose_text = "\n".join(prose)
    problems = []
    for unit in code:
        problems += _read_code(unit, contract, every_flag)
    for match in PROSE_COMMAND.finditer(prose_text):
        if "sms " + match.group(1) not in contract["commands"]:
            problems.append(f"command `toque sms {match.group(1)}`")
    problems += [f"flag `{f}`" for f in FLAG.findall(prose_text) if f != ALWAYS_OK and f not in every_flag]
    templates = [op.split(" ", 1)[1].split("/") for op in contract["operations"]]
    problems += [f"path `{p}`" for p in _path_ends(text) if not _path_is_right(p, templates)]
    return list(dict.fromkeys(problems))


def script_flags(folder: Path) -> set:
    """The flags that the scripts of the plugin name in their text."""
    found = set()
    for path in Path(folder).glob("*"):
        if path.is_file():
            found |= set(FLAG.findall(path.read_text(encoding="utf-8", errors="replace")))
    return found


def skill_files(folder: Path) -> list:
    return sorted(Path(folder).rglob("*.md")) if Path(folder).is_dir() else []


def unknown_in_folder(folder: Path, contract: dict, flags_of_scripts: Iterable[str] = ()) -> list:
    """What the skills in a folder name that the contract does not have, each with its file."""
    problems = []
    for path in skill_files(folder):
        names = unknown_names(path.read_text(encoding="utf-8"), contract, flags_of_scripts)
        problems += [f"{path.relative_to(folder).as_posix()}: {name}" for name in names]
    return problems
