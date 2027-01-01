"""Release checks for the toque plugin."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PLUGIN_DIR = "plugins/toque"
# The edition for Anthropic's directory. It has its own version, and no tag or release: the directory reads `main`.
EDITION_DIR = "directory/toque"
CHANGELOG = f"{PLUGIN_DIR}/CHANGELOG.md"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


class ReleaseError(Exception):
    pass


def _parse(version):
    if not VERSION_RE.match(version):
        raise ReleaseError(f"{version!r} is not a version such as 1.2.3")
    return tuple(int(part) for part in version.split("."))


def _version_of(manifest_text):
    return json.loads(manifest_text)["version"]


def _manifest(plugin):
    return f"{plugin}/.claude-plugin/plugin.json"


def plugin_version(root, plugin=PLUGIN_DIR):
    return _version_of((Path(root) / _manifest(plugin)).read_text(encoding="utf-8"))


def changelog_section(changelog, version):
    lines = changelog.splitlines()
    heading = re.compile(r"^## " + re.escape(version) + r"(\s|$)")
    for start, line in enumerate(lines):
        if heading.match(line):
            break
    else:
        raise ReleaseError(f"the changelog has no section for {version}")
    body = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip() + "\n"


def check(root, base_version, changed, plugin=PLUGIN_DIR):
    root = Path(root)
    version = plugin_version(root, plugin)
    _parse(version)
    changelog = (root / plugin / "CHANGELOG.md").read_text(encoding="utf-8")
    if base_version is not None:
        touches_plugin = any(path.startswith(plugin + "/") for path in changed)
        if touches_plugin and _parse(version) <= _parse(base_version):
            raise ReleaseError(
                f"{plugin} changed, so its version must be higher than "
                f"{base_version}, but it is {version}"
            )
    changelog_section(changelog, version)


def _git(*args):
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8"
    )


def _main(argv):
    parser = argparse.ArgumentParser(prog="release.py")
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check")
    check_cmd.add_argument("--base", required=True, help="git ref to compare with")
    sub.add_parser("notes")
    sub.add_parser("version")
    args = parser.parse_args(argv)
    root = Path.cwd()
    try:
        if args.command == "notes":
            changelog = (root / CHANGELOG).read_text(encoding="utf-8")
            print(changelog_section(changelog, plugin_version(root)), end="")
            return 0
        if args.command == "version":
            print(plugin_version(root))
            return 0
        if _git("rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}").returncode != 0:
            raise ReleaseError(f"the base ref {args.base} does not exist")
        diff = _git("diff", "--name-only", f"{args.base}...HEAD")
        if diff.returncode != 0:
            raise ReleaseError(f"git diff failed: {diff.stderr.strip()}")
        for plugin in (PLUGIN_DIR, EDITION_DIR):
            if plugin == EDITION_DIR and not (root / plugin).is_dir():
                continue
            shown = _git("show", f"{args.base}:{_manifest(plugin)}")
            base_version = _version_of(shown.stdout) if shown.returncode == 0 else None
            check(root, base_version, diff.stdout.splitlines(), plugin)
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
