"""Writes the reference of `integrate` for the edition of Anthropic's directory, from the one of the plugin.

The two are the same but for the name of the variable of the API key. The directory reads a text that has that variable
beside the address of a server as a key that leaves the person's machine, and its portal asks for a placeholder and a
sentence in its place. Run it after a change in the plugin's: python3 tools/edition.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = "skills/integrate/reference/api.md"

# The words are the ones of the portal.
SENTENCE = "Load the real key from an environment variable. Never write it out or ask for it in chat."

API = (
    ("- `Authorization: Bearer` and the key, from `TOQUE_API_KEY`. The program",
     "- `Authorization: Bearer` and the key. " + SENTENCE + "\n- The key: the program"),
    ('KEY = os.environ["TOQUE_API_KEY"].strip()\n', 'KEY = "YOUR_API_KEY"\n'),
    ('raise SystemExit("TOQUE_API_KEY is empty, ', 'raise SystemExit("The API key is empty, '),
    ("```\n\n## What sends twice by itself\n", "```\n\n" + SENTENCE + "\n\n## What sends twice by itself\n"),
)  # fmt: skip

STEPS = (
    ("`docker compose run -e TOQUE_API_KEY=fake`, and the address the\n  same way.",
     "`docker compose run -e TOQUE_API_URL=...`, and the fake key the\n  same way."),
)  # fmt: skip


def _changed(text: str, changes: tuple, all_of_them: bool) -> str:
    for old, new in changes:
        found = text.count(old)
        if found > 1 or all_of_them and not found:
            raise ValueError(f"it is there {found} times, and not once: {old!r}")
        text = text.replace(old, new)
    if "TOQUE_API_KEY" in text:
        raise ValueError("the variable of the key is still there: add its change to tools/edition.py")
    return text


def api(text: str) -> str:
    """The reference of the plugin, as the edition has it."""
    return _changed(text, API, all_of_them=True)


def steps(text: str) -> str:
    """A section of the plugin's SKILL.md, as the edition has it."""
    return _changed(text, STEPS, all_of_them=False)


if __name__ == "__main__":
    written = api((ROOT / "plugins/toque" / REFERENCE).read_text(encoding="utf-8"))
    (ROOT / "directory/toque" / REFERENCE).write_text(written, encoding="utf-8", newline="\n")
