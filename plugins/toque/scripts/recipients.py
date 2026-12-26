"""Reads a customers' file (CSV, Excel or JSON) and says its shape: its columns and counts, never a value.

Claude runs this and reads what it prints, so a value of the file in the output, in an error or in a traceback would
put a customer's data in a conversation. An error names a column, a row or a cell, and nothing else of the file.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import io
import json
import posixpath
import re
import shlex
import sys
import unicodedata
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple
from xml.etree import ElementTree

# What is read of a file, and of the zip that a workbook is. A campaign has at most 100,000 recipients.
MAX_BYTES = 200_000_000
# Cells in memory, rows by columns: 100,000 recipients with 200 columns. One value in the last column of a sheet makes
# every row 16,384 cells long.
MAX_CELLS = 20_000_000


class SourceError(Exception):
    """The file cannot be used. Its text is for the user: names and row numbers, never a value of the file."""


class Table(NamedTuple):
    headers: list[str]
    rows: list[tuple[int, list[str]]]  # the row's number in the source, and a value for each header
    sheet: str | None
    sheets: list[str]
    encoding: str | None = None  # of a text, when it is not UTF-8
    hidden: frozenset[int] = frozenset()  # the numbers of the rows that the sheet hides, also with a filter
    partial: frozenset[int] = frozenset()  # the columns, from 0, that the sheet shows with more, or in another way


def read_table(path: Path, sheet: str | None = None) -> Table:
    """The rows of a file that have a value, all as long as the headers.

    The number of a row is the one a spreadsheet shows; in JSON, the object's place in the file. `sheet` is for a
    workbook: without it, the first sheet that is not hidden.
    """
    data = _read_bytes(path)
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise SourceError(
            "the file is an old .xls or a workbook with a password: open it in Excel and save it as .xlsx, "
            "without a password"
        )
    if data.startswith(b"PK\x03\x04"):
        return _read_workbook(data, sheet)
    if sheet is not None:
        raise SourceError("only an Excel workbook has sheets, and the file is not one: leave the sheet out")
    text, encoding = _decode(data)
    start = text.lstrip()[:1]
    suffix = path.suffix.lower()
    if start == "<":
        raise SourceError("the file is a web page or XML, not a table: open it in Excel and save it as .xlsx")
    is_json = suffix in (".json", *_JSON_LINES) or (start in ("[", "{") and suffix != ".csv")
    if encoding == _TWO_ENCODINGS:
        raise SourceError(
            f"{_first_odd_place(text, is_json)} has a character that is not in UTF-8, as the rest of the file is: "
            "correct it there, or export the file again as CSV UTF-8"
        )
    if is_json:
        table = _table(*_read_json(text, suffix))
    else:
        table = _table(*_split_header(_read_delimited(text)), delimited=True)
    return table._replace(encoding=encoding)


def template_name(header: str) -> str | None:
    """The name that a message uses for a column, as the API makes it, or None when no message can use it."""
    words = re.split(r"[_\-\s]+", header)
    name = "".join(word[:1].upper() + word[1:].lower() for word in words)
    if name[:1].isalpha() and all(char.isalpha() or char.isdecimal() for char in name):
        return name
    return None


# What people and programs put between the digits of a phone, and characters that no one sees.
_PHONE_FILLING = re.compile(r"[\s.()\-\u2010-\u2015\u2212\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]+")


def normalize_phone(raw: str) -> str | None:
    """The nine digits of a Spanish mobile, or None when it is not one."""
    # First the decimals of a number: without its dot, 60000000.0 or 71234.5678 would be the phone of someone else.
    whole = re.sub(r"^\s*(\+?[0-9]+)\.0+\s*$", r"\1", raw)
    if re.fullmatch(r"\s*-?[0-9]+\.[0-9]+\s*", whole):
        return None
    match = re.fullmatch(r"(?:\+34|0034|34)?([67][0-9]{8})", _PHONE_FILLING.sub("", whole))
    return match[1] if match else None


# --- The table: headers and rows of any format ---


def _one_line(text: str) -> str:
    """A name on one line, without the characters that a terminal obeys or that no one sees."""
    shown = "".join(char for char in text if char.isprintable() or char.isspace())
    return " ".join(unicodedata.normalize("NFC", shown).split())


# What is in a customer's row and in no header. A year or the number of a zone is a good header.
_CUSTOMER_VALUE = re.compile(
    r"""
      (?:[0-9]\D*){9}                   # a phone or an account
    | \S@\S                             # an e-mail
    | ^(?:
        [XYZ]?[0-9]{7,8}-?[A-Z]         # a DNI or a NIE
      | [0-9](?:\s?[0-9]){5,}           # a bare number
      | [-+]?[0-9]+(?:[.,][0-9]+)+      # an amount
      | [-+]?[0-9][0-9.,\s]*(?:€|\$|£|%|eur|euros?|usd)
      | (?:€|\$|£|eur|usd)\s*[-+]?[0-9][0-9.,\s]*
      | [0-9]+(?:[.,][0-9]+)?E\+[0-9]+  # a number that a spreadsheet has rounded
      | (?:                             # a date, and maybe a time
          [0-9]{1,2}([/.-])[0-9]{1,2}\1(?:[0-9]{4}|[0-9]{2})
        | [0-9]{4}([/.-])[0-9]{1,2}\2[0-9]{1,2}
        | [0-9]{1,2}[\s/.-]+(?:de\s+)?(?:ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)[a-z]*[\s/.-]+
          (?:del?\s+)?(?:[0-9]{4}|[0-9]{2})
        )(?:[T\s]+[0-9]{1,2}:[0-9]{2}.*)?
      )$
    """,
    re.VERBOSE | re.IGNORECASE,
)


def _no_names(column: int) -> SourceError:
    return SourceError(
        f"the first row has a customer's data, or nothing, where the name of column {column + 1} should be: the file "
        "needs a first row with the names of its columns (in JSON, the keys)"
    )


def _clean_headers(cells: Iterable[str]) -> list[str]:
    headers = [_one_line(cell) for cell in cells]
    for column, header in enumerate(headers):
        if _CUSTOMER_VALUE.search(header):
            raise _no_names(column)
    return headers


def _is_blank(cells: list[str]) -> bool:
    return not any(cell.strip() for cell in cells)


def _split_header(rows: Iterable[tuple[int, list[str]]]) -> tuple[list[str], Iterator[tuple[int, list[str]]]]:
    """The headers, which are the first row that has something, and the rows after them."""
    rows = iter(rows)
    for _, cells in rows:
        if not _is_blank(cells):
            return _clean_headers(cells), rows
    return [], rows


def _used_width(cells: list[str]) -> int:
    width = len(cells)
    while width and not cells[width - 1].strip():
        width -= 1
    return width


def _table(
    headers: list[str],
    rows: Iterable[tuple[int, list[str]]],
    sheet: str | None = None,
    sheets: Iterable[str] = (),
    delimited: bool = False,
) -> Table:
    sheets = list(sheets)
    where = "the file" if sheet is None else f'the sheet "{sheet}"'
    kept: list[tuple[int, list[str]]] = []
    width = _used_width(headers)
    for number, cells in rows:
        cells = cells[:_used_width(cells)]
        if cells:
            kept.append((number, cells))
            width = max(width, len(cells))
        if width * len(kept) > MAX_CELLS:
            raise SourceError(
                f"{where} is too big: over {MAX_CELLS // 1_000_000} million cells, rows by columns, and a row has "
                f"{width} columns. Leave only the rows and columns you need"
            )
    others = [name for name in sheets if name != sheet]
    advice = f", or choose another sheet with --sheet: {_quoted(others)}" if others else ""
    if not headers and not kept:
        raise SourceError(f"{where} is empty: it needs a row with the names of its columns and a row for each customer"
                          + advice)
    if not kept:
        raise SourceError(f"{where} has the names of its columns and no rows: add a row for each customer" + advice)

    places = len(headers)
    headers = headers[:width] + [""] * (width - len(headers))
    rows = [(number, cells + [""] * (width - len(cells))) for number, cells in kept]
    _check_first_row(headers, rows, places if delimited else width)
    if delimited:
        _refuse_longer(rows, _used_width(headers))
    return Table(headers, rows, sheet, sheets)


def _check_first_row(headers: list[str], rows: list[tuple[int, list[str]]], places: int) -> None:
    """Refuse a first row that is not the names of the columns. `places` is how many values a row can have."""
    named = sum(bool(header) for header in headers)
    used = sum(bool(header) or bool(_filled(rows, column)) for column, header in enumerate(headers))
    if any(_used_width(cells) <= places for _, cells in rows):
        _refuse_longer(rows, places)  # under a title every row is longer, and here only some are
    if used > 1 and named * 2 <= used:
        raise SourceError(
            f"the first row has a value in {named} of the {used} columns: it looks like a title, or a column with data "
            "has no header. Delete the title, or give every column a header"
        )
    _refuse_longer(rows, places)
    for column, header in enumerate(headers):
        # A first row with a phone that is missing or wrong is a customer too.
        if not any(char.isalpha() for char in header) and _has_phones(_filled(rows, column)):
            raise _no_names(column)


def _refuse_longer(rows: list[tuple[int, list[str]]], width: int) -> None:
    """A separator inside a value moves the ones after it to the next column: a message would have a wrong city."""
    longer = [number for number, cells in rows if _used_width(cells) > width]
    if longer:
        raise SourceError(
            f"{_rows_text(longer)} {'has' if len(longer) == 1 else 'have'} more values than there are headers: put "
            "quotes around a value that has the separator inside, and a header in every column"
        )


def _rows_text(numbers: list[int]) -> str:
    """Some rows by number: the first ten, and how many more."""
    more = [f"{len(numbers) - 10} more"] if len(numbers) > 10 else []
    return ("row " if len(numbers) == 1 else "rows ") + _listed([*numbers[:10], *more])


def _listed(items: Iterable[object]) -> str:
    texts = [str(item) for item in items]
    return " and ".join([", ".join(texts[:-1]), texts[-1]] if len(texts) > 1 else texts)


def _filled(rows: list[tuple[int, list[str]]], column: int) -> list[str]:
    return [cells[column] for _, cells in rows if cells[column].strip()]


def _count_mobiles(values: list[str]) -> int:
    return sum(normalize_phone(value) is not None for value in values)


def _has_phones(values: list[str]) -> bool:
    return _count_mobiles(values) * 2 > len(values)


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(f'"{name}"' for name in names)


# --- Bytes and text ---


def _too_big() -> SourceError:
    return SourceError(
        f"the file is too big: over {MAX_BYTES // 1_000_000} MB of data. Leave only the rows and columns you need"
    )


def _read_bytes(path: Path) -> bytes:
    name = _one_line(path.name)
    try:
        if not path.exists():
            raise SourceError(f'there is no file "{name}": check its path')
        if not path.is_file():
            raise SourceError(f'"{name}" is not a file: give the path of a CSV, .xlsx or JSON file')
        if path.stat().st_size > MAX_BYTES:
            raise _too_big()
        return path.read_bytes()
    except OSError as error:
        raise SourceError(
            f'"{name}" cannot be read ({error.strerror}): check its permissions, and close it in other programs'
        ) from None


_TWO_ENCODINGS = "UTF-8 and another"
_ODD_BYTE = re.compile(r"[\udc80-\udcff]")  # what `surrogateescape` gives for a byte that is not UTF-8


def _decode(data: bytes) -> tuple[str, str | None]:
    """The text and its encoding, None for UTF-8. With _TWO_ENCODINGS, the bytes that are not UTF-8 are _ODD_BYTE."""
    text, encoding = None, None
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text, encoding = _try_decode(data, "utf-16"), "UTF-16"
    else:
        text = _try_decode(data, "utf-8-sig")
        if text is None:
            text, encoding = data.decode("utf-8-sig", "surrogateescape"), _TWO_ENCODINGS
            odd = len(_ODD_BYTE.findall(text))
            if len(re.findall(r"[^\x00-\x7f]", text)) - odd <= odd and not data.startswith(codecs.BOM_UTF8):
                text, encoding = _try_decode(data, "cp1252"), "Windows-1252"
    if text is None or "\0" in text:
        raise SourceError(
            "the file is not text that can be read: open it in Excel and save it as .xlsx or as CSV UTF-8"
        )
    return text, encoding


def _try_decode(data: bytes, encoding: str) -> str | None:
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        return None


def _first_odd_place(text: str, is_json: bool) -> str:
    """Where the first byte in another encoding is: a line of a JSON, a row of anything else."""
    if not is_json:
        for number, cells in _read_delimited(text):
            if any(_ODD_BYTE.search(cell) for cell in cells):
                return f"row {number}"
    before = text[:_ODD_BYTE.search(text).start()]
    return f"line {before.count(chr(10)) + 1}"


# --- CSV ---


def _records(text: str, separator: str) -> Iterator[list[str]]:
    # strict: without it, a quote that is not closed takes the customers after it into one value, in silence.
    # skipinitialspace: without it, the quotes of `600000001, "Muñoz, Ana"` are part of the value.
    return csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True, skipinitialspace=True)


def _find_separator(text: str) -> str:
    """The separator that gives the same number of columns, over one, in the most of the first records."""

    def agreement(separator: str) -> int:
        widths: Counter[int] = Counter()
        try:
            for cells in _records(text, separator):
                if cells:
                    widths[len(cells)] += 1
                if sum(widths.values()) == 20:
                    break
        except csv.Error:
            pass  # what was read until here counts
        return max((count for width, count in widths.items() if width > 1), default=0)

    # When two are equal the first wins, and the comma is last: it is the one that is inside values.
    return max((";", "\t", "|", ","), key=agreement)


def _read_delimited(text: str) -> Iterator[tuple[int, list[str]]]:
    # Excel writes and reads a first line that only says the separator, and does not count it as a row.
    said = re.match(r'"?sep=([^\w\s"]|\t)"?(?:\r\n|\r|\n)', text, re.IGNORECASE)
    records = _records(text[said.end():], said[1]) if said else _records(text, _find_separator(text))
    number = 0
    try:
        for number, cells in enumerate(records, 1):
            yield number, cells
    except csv.Error:
        raise SourceError(
            f"row {number + 1} cannot be read: a quote is not closed, or has text after it. Correct the row, or open "
            "the file in Excel and save it as .xlsx"
        ) from None


# --- JSON ---

_JSON_LINES = (".jsonl", ".ndjson")


def _number_text(stored: str) -> str:
    """A number as it is stored, without a trailing `.0` nor an exponent."""
    if not re.fullmatch(r"-?[0-9]+|-?[0-9.]{1,16}", stored):
        # Many programs write 0.3 as 0.30000000000000004: 15 digits are the ones that count.
        stored = format(Decimal(f"{float(stored):.15g}"), "f")
    return re.sub(r"\.0+$", "", stored)


class _RepeatedKey(dict):
    """An object with the same key twice: one of the two values is lost."""


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    item = dict(pairs)
    return item if len(item) == len(pairs) else _RepeatedKey(item)


def _load_json(text: str) -> object:
    return json.loads(
        text, parse_int=_number_text, parse_float=_number_text, parse_constant=str, object_pairs_hook=_json_object
    )


def _load_json_lines(text: str) -> list[object]:
    items = []
    for number, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                items.append(_load_json(line))
            except ValueError:
                raise SourceError(f"line {number} is not valid JSON: export the file again") from None
    return items


def _load_objects(text: str, suffix: str) -> list[dict]:
    try:
        document = _load_json(text)
    except json.JSONDecodeError as error:
        first_line = text.lstrip().split("\n", 1)[0]
        try:
            _load_json(first_line)
        except ValueError:
            raise SourceError(f"the JSON is not valid at line {error.lineno}: export the file again") from None
        document = _load_json_lines(text)
    # One object alone may have a key for each customer, so it counts only where each line is an object.
    if isinstance(document, dict) and suffix in _JSON_LINES:
        document = [document]
    if not isinstance(document, list) or not all(isinstance(item, dict) for item in document):
        raise SourceError(
            "the JSON is not a list of objects: it needs one for each customer, with the names of the columns as keys, "
            "in a list or one in each line"
        )
    return document


def _read_json(text: str, suffix: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    if not text.strip():
        return [], []
    objects = _load_objects(text, suffix)
    for number, item in enumerate(objects, 1):
        if isinstance(item, _RepeatedKey):
            raise SourceError(f"object {number} of the JSON has the same key twice: leave one of them")
    # The keys of these are printed as the names of the columns, and here they may be the names of the customers.
    if len(objects) == 1 and _count_mobiles([value for value in objects[0].values() if isinstance(value, str)]) > 1:
        raise SourceError(
            "the JSON has one object, with mobiles in more than one key: it needs an object for each customer, with "
            "the names of the columns as keys"
        )
    uses = Counter(key for item in objects for key in item)
    if len(objects) > 1 and uses and max(uses.values()) == 1:
        raise SourceError("no key is in two objects of the JSON: give all of them the same keys, one for each column")
    headers = _clean_headers(uses)
    rows = []
    for number, item in enumerate(objects, 1):
        cells = []
        for header, key in zip(headers, uses):
            value = item.get(key)
            if isinstance(value, (dict, list)):
                raise SourceError(
                    f'the column "{header}" has a list or an object in row {number}: each value must be a text or a '
                    "number"
                )
            cells.append({None: "", True: "TRUE", False: "FALSE"}.get(value, value))
        rows.append((number, cells))
    return headers, rows


# --- Excel: a zip of XML files ---

# Its formats by number, when the styles do not say them, in the form that a Spanish Excel gives them.
_BUILT_IN_FORMATS = {
    "1": "0",
    "2": "0.00",
    **dict.fromkeys(("3", "37", "38", "41"), "#,##0"),
    **dict.fromkeys(("4", "39", "40", "43"), "#,##0.00"),
    **dict.fromkeys(("5", "6", "42"), '#,##0 "€"'),
    **dict.fromkeys(("7", "8", "44"), '#,##0.00 "€"'),
    "9": "0%",
    "10": "0.00%",
    **dict.fromkeys(("11", "48"), "0.00E+00"),
    **dict.fromkeys(("12", "13"), "# ?/?"),
    "14": "dd/mm/yyyy",
    "15": "d-mmm-yy",
    "16": "d-mmm",
    "17": "mmm-yy",
    **dict.fromkeys(("18", "19", "20", "21", "45", "47"), "h"),
    "22": "dd/mm/yyyy h:mm",
    "46": "[h]",
}


class _Workbook:
    """The parts of an .xlsx, with a limit on what is read of them in all."""

    def __init__(self, data: bytes) -> None:
        self._zip = zipfile.ZipFile(io.BytesIO(data))
        self._left = MAX_BYTES

    def part(self, name: str) -> io.BytesIO:
        entry = self._zip.getinfo(name)
        self._left -= entry.file_size  # `zipfile` gives no more than this, even when the zip lies
        if self._left < 0:
            raise _too_big()
        data = self._zip.read(entry)
        if b"<!DOCTYPE" in data:
            raise ValueError("a workbook has no entities, which can grow without end")
        return io.BytesIO(data)

    def root(self, name: str) -> ElementTree.Element:
        return ElementTree.parse(self.part(name)).getroot()

    def elements(self, name: str, wanted: str) -> Iterator[ElementTree.Element]:
        """The elements of a big part, one by one."""
        for _, element in ElementTree.iterparse(self.part(name)):
            if _tag(element) == wanted:
                yield element
                element.clear()

    def targets(self, name: str) -> list[tuple[str, str, str]]:
        """The id, the type and the part of each relationship of a part."""
        folder, base = posixpath.split(name)
        found = []
        for item in self.root(posixpath.join(folder, "_rels", f"{base}.rels")):
            target = posixpath.normpath(posixpath.join("/", folder, item.get("Target", ""))).lstrip("/")
            found.append((item.get("Id", ""), item.get("Type", "").rsplit("/", 1)[-1], target))
        return found


def _tag(element: ElementTree.Element) -> str:
    """The name of an element without its namespace, which is not the same in every kind of .xlsx."""
    return element.tag.rsplit("}", 1)[-1]


def _read_workbook(data: bytes, wanted: str | None) -> Table:
    try:
        return _table_of_sheet(_Workbook(data), wanted)
    except (
        zipfile.BadZipFile, zlib.error, EOFError, ElementTree.ParseError, LookupError, ValueError, ArithmeticError,
        RuntimeError,  # a zip with a password or, as NotImplementedError, with a compression that Excel does not use
    ):
        raise SourceError(
            "the file is not an Excel workbook, or it is damaged: open it in Excel and save it as .xlsx"
        ) from None


def _table_of_sheet(book: _Workbook, wanted: str | None) -> Table:
    main = {type_: target for _, type_, target in book.targets("")}["officeDocument"]
    targets = book.targets(main)
    worksheets = {id_: target for id_, type_, target in targets if type_ == "worksheet"}

    epoch = datetime(1899, 12, 30)
    sheets: list[tuple[str, str]] = []  # the name and the part of each
    visible: list[str] = []
    for element in book.root(main).iter():
        if _tag(element) == "workbookPr" and _is_on(element.get("date1904")):
            epoch = datetime(1904, 1, 1)
        if _tag(element) == "sheet":
            part = worksheets.get(next((value for key, value in element.items() if key.endswith("}id")), ""))
            if part:  # a chart can have a sheet of its own
                name = _one_line(element.get("name", ""))
                sheets.append((name, part))
                if element.get("state", "visible") == "visible":
                    visible.append(name)

    names = [name for name, _ in sheets]
    name = [*visible, *names][0] if wanted is None else _one_line(wanted)
    chosen = [part for sheet_name, part in sheets if sheet_name == name]
    if not chosen:
        raise SourceError(f'the workbook has no sheet "{name}": choose one of {_quoted(names)}')
    if len(chosen) > 1:
        raise SourceError(
            f'the workbook has two sheets with the name "{name}", but for spaces or characters that are not seen: '
            "change one of the names in Excel"
        )

    parts = {type_: target for _, type_, target in targets}
    shared = []
    if "sharedStrings" in parts:
        shared = [_rich_text(item) for item in book.elements(parts["sharedStrings"], "si")]
    formats = _cell_formats(book.root(parts["styles"])) if "styles" in parts else []
    cells = _Cells(shared, formats, epoch)
    table = _table(*_split_header(cells.rows(book.elements(chosen[0], "row"))), sheet=name, sheets=names)
    numbers = [number for number, _ in table.rows]
    return table._replace(
        hidden=frozenset(cells.hidden.intersection(numbers)),
        partial=frozenset(column for column, last in cells.partial.items() if last >= numbers[0]),
    )


def _is_on(value: str | None) -> bool:
    return value in ("1", "true")


def _cell_formats(styles: ElementTree.Element) -> list[str]:
    """The format of each style that a cell can have, by its number."""
    codes = dict(_BUILT_IN_FORMATS)
    formats: list[str] = []
    for group in styles:
        if _tag(group) == "numFmts":
            codes.update((item.get("numFmtId", ""), item.get("formatCode", "")) for item in group)
        elif _tag(group) == "cellXfs":
            formats = [item.get("numFmtId", "") for item in group]
    return [codes.get(number, "General") for number in formats]


class _Cells:
    """Reads the cells of a sheet as the sheet shows them to a Spanish reader."""

    def __init__(self, shared: list[str], formats: list[str], epoch: datetime) -> None:
        self._shared = shared
        self._formats = formats
        self._epoch = epoch
        self.hidden: set[int] = set()
        self.partial: dict[int, int] = {}  # a column that the sheet shows in another way, and its last such row

    def rows(self, elements: Iterable[ElementTree.Element]) -> Iterator[tuple[int, list[str]]]:
        # A cell or a row may not say where it is: then it is after the one before.
        number = 0
        for row in elements:
            number = int(row.get("r", number + 1))
            if _is_on(row.get("hidden")):
                self.hidden.add(number)
            cells: list[str] = []
            column = -1
            for cell in row:
                if _tag(cell) != "c":
                    continue
                column = _column_index(cell.get("r")) if cell.get("r") else column + 1
                value, more = self._read(cell, f"{_column_letters(column)}{number}")
                if value:
                    cells += [""] * (column + 1 - len(cells))
                    cells[column] = value
                    if more:
                        self.partial[column] = number
            yield number, cells

    def _read(self, cell: ElementTree.Element, place: str) -> tuple[str, bool]:
        """The value of a cell, and whether the sheet shows it with more, or in another way."""
        children = {_tag(child): child for child in cell}
        type_ = cell.get("t", "n")
        code = self._formats[int(cell.get("s", 0))] if self._formats else "General"
        if type_ == "inlineStr":
            return _rich_text(children["is"]) if "is" in children else "", _adds_to_text(code)
        stored = (children["v"].text or "") if "v" in children else ""
        if not stored:
            # A formula that gives an empty text has the type of a text and a value with nothing in it.
            if "f" in children and not (type_ == "str" and "v" in children):
                raise SourceError(
                    f"the cell {place} has a formula with no stored value: open the file in Excel, save it and try "
                    "again"
                )
            return "", False
        if type_ == "s":
            return self._shared[int(stored)], _adds_to_text(code)
        if type_ == "str":
            return _unescape(stored), _adds_to_text(code)
        if type_ == "b":
            return "TRUE" if stored == "1" else "FALSE", False
        if type_ == "e":
            return "", False  # nobody wants "#N/A" in a message
        if type_ == "d":
            moment = datetime.fromisoformat(stored.rstrip("Z"))
            return _date_text(moment, with_time=True), not _has_date_in_figures(code)
        return _shown_moment(float(stored), code, self._epoch) or _shown_number(stored, code)


def _column_index(reference: str) -> int:
    match = re.fullmatch(r"([A-Z]{1,3})[0-9]+", reference)
    if not match:
        raise ValueError("not the reference of a cell")
    index = 0
    for letter in match[1]:
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1


def _column_letters(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def _rich_text(element: ElementTree.Element) -> str:
    """The text of a shared or an inline string: whole, or in runs of different looks."""
    pieces = []
    for child in element:
        if _tag(child) == "t":
            pieces.append(child.text or "")
        elif _tag(child) == "r":
            pieces += [item.text or "" for item in child if _tag(item) == "t"]
    return _unescape("".join(pieces))


def _unescape(text: str) -> str:
    """A text without the `_x000D_` that a workbook has for a control character."""
    return re.sub(r"_x(00[01][0-9A-Fa-f]|005[Ff])_", lambda match: chr(int(match[1], 16)), text)


# A text in quotes, a character on its own, room for one, a character that fills, a colour or a currency, and signs.
_FORMAT_PIECE = re.compile(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]|General|E[+-]|.', re.IGNORECASE | re.DOTALL)
_EXACT = Context(prec=400, rounding=ROUND_HALF_UP)


@lru_cache(maxsize=None)
def _format_sections(code: str) -> list[str]:
    """The sections of a format (positive, negative, zero and text), with only the signs that matter to read a value.

    `0#?.,%@-` and the space are what they are in the format, `G` is a number without a format, and `x` is anything
    else that the sheet shows.
    """
    sections = [""]
    for piece in _FORMAT_PIECE.findall(code):
        if piece == ";":
            sections.append("")
        elif piece in "0#?.,%@-":
            sections[-1] += piece
        elif piece.lower() == "general":
            sections[-1] += "G"
        elif piece == "/" or piece.upper() in ("E+", "E-"):
            sections[-1] += "Gx"  # a fraction or an exponent
        elif re.match(r"\[[<>=]", piece):
            return ["Gx"]  # its sections are for other numbers
        elif re.match(r"\[(?!\$[^-\]])|[_*].", piece):
            continue  # a colour, a language or room: nothing that a person reads
        else:
            text = piece[-1] if piece[0] == "\\" else piece.strip('"')
            shown = text.strip()
            sections[-1] += "x" if shown.strip("-") else shown or text[:1]
    return sections


def _adds_to_text(code: str) -> bool:
    sections = _format_sections(code)
    section = sections[3] if len(sections) > 3 else next((section for section in sections if "@" in section), "@")
    return section.strip() != "@"


def _shown_number(stored: str, code: str) -> tuple[str, bool]:
    """A number as its format shows it, with a decimal comma, and whether the sheet shows more than that.

    A phone is its digits, whatever its format.
    """
    # A spreadsheet stores 1.1 as 1.1000000000000001, and shows no more than 15 digits.
    number = Decimal(f"{float(stored):.15g}")
    if not number.is_finite():
        raise ValueError("a number without an end")
    digits = f"{number:f}"
    if number > 0 and normalize_phone(digits):
        return digits, False
    # Without a format, a sheet has room for 11 characters: 3,333333333. A whole number is never cut here.
    plain = _placed(number, "0." + "#" * (10 - len(digits.lstrip("-").partition(".")[0])))

    sections = _format_sections(code)
    section, more = sections[0], False
    if number < 0 and len(sections) > 1:
        section = sections[1].strip()
        more = not section.startswith("-")  # it is red, or in brackets
        section = section.lstrip("-")
    elif number == 0 and len(sections) > 2:
        more = "0" not in sections[2]  # it is a hyphen, or nothing
        section = section if more else sections[2]
    if "G" in section or not re.search("[0#?]", section):
        return plain, more or section.strip() not in ("G", "@")
    text = _placed(number, re.sub(r"[^0#?.,%]", "", section))
    hidden_zero = number == 0 and "0" not in section
    return text, more or hidden_zero or re.search(r"[x-]|[0#?] +[0#?]", section) is not None


def _placed(number: Decimal, places: str) -> str:
    """A number in the places of a format such as `#,##0.00`, with the signs of Spain."""
    percent = places.count("%")
    whole_places, _, decimal_places = places.replace("%", "").partition(".")
    # A comma at the end is not for the thousands: it leaves three digits out.
    scaling = len(whole_places + decimal_places) - len(whole_places.rstrip(",") + decimal_places.rstrip(","))
    whole_places, decimal_places = whole_places.rstrip(","), decimal_places.rstrip(",")

    scaled = number.scaleb(2 * percent - 3 * scaling, _EXACT)
    rounded = scaled.quantize(Decimal(1).scaleb(-len(decimal_places)), context=_EXACT)
    whole, _, decimals = f"{abs(rounded):f}".partition(".")
    while decimals.endswith("0") and len(decimals) > decimal_places.rfind("0") + 1:
        decimals = decimals[:-1]
    padding = whole_places.replace(",", "").lstrip("#?")
    whole = whole.zfill(len(padding))
    if "," in whole_places:
        whole = re.sub(r"(?<=[0-9])(?=(?:[0-9]{3})+$)", ".", whole)
    return ("-" if rounded < 0 else "") + whole + ("," + decimals if decimals else "") + "%" * percent


def _shown_moment(serial: float, code: str, epoch: datetime) -> tuple[str, bool] | None:
    """A number of days as a date, a time or hours, and whether the sheet shows it in another way.

    None when its format is the one of a number.
    """
    elapsed = re.search(r"\[[hms]+\]", code, re.IGNORECASE)
    letters = _date_letters(code)
    has_time = "h" in letters or "s" in letters
    has_date = "d" in letters or "y" in letters or ("m" in letters and not has_time)
    if serial < 0 or not (elapsed or has_time or has_date):
        return None
    if has_date and not elapsed and serial == 0:
        return "", False  # a date that nobody wrote
    seconds = round(serial * 86400)
    if has_date and not elapsed and serial >= 1:  # less than a day is a time, whatever its format
        try:
            text = _date_text(epoch + timedelta(seconds=seconds), with_time=has_time)
            return text, not _has_date_in_figures(code)
        except OverflowError:
            return None
    minutes = seconds // 60 if elapsed else seconds % 86400 // 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}", False


@lru_cache(maxsize=None)
def _date_letters(code: str) -> str:
    """The format of a positive number without its texts, its colours and what follows a backslash, in lower case."""
    return re.sub(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]', "", code).split(";")[0].lower()


@lru_cache(maxsize=None)
def _has_date_in_figures(code: str) -> bool:
    """Whether a format shows the day, the month and the year in figures, and not `15-ene` or `viernes`."""
    letters = re.sub(r"am/pm|a/p|h+[^a-z]*m+|m+[^a-z]*s+", "", _date_letters(code))  # an `m` can be the minutes
    day, month = re.search(r"(?<!d)dd?(?!d)", letters), re.search(r"(?<!m)mm?(?!m)", letters)
    return bool(day and month) and "y" in letters and "ddd" not in letters


def _date_text(moment: datetime, with_time: bool) -> str:
    """The date as it is written in Spain. Midnight is a date without a time."""
    return f"{moment:%d/%m/%Y %H:%M}" if with_time and (moment.hour or moment.minute) else f"{moment:%d/%m/%Y}"


# --- Commands ---


def _suggested_name(header: str, column: int) -> str:
    """A name for a column whose header no message can use."""
    letters = "".join(char if char.isalpha() or char.isdecimal() else " " for char in header)
    name = re.sub(r"^[\d_]+", "", "_".join(letters.split()))
    # `DİA` has only letters, and one of them is two characters in lower case.
    return name if template_name(name) else f"column_{column + 1}"


def _shell_quoted(text: str) -> str:
    # In double quotes a shell runs a $(command), and a header can have one.
    return shlex.quote(text) if re.search(r'["$`\\!]', text) else f'"{text}"'


def _describe(table: Table) -> list[str]:
    """What `inspect` says of a table, line by line: first what needs an answer or a correction, then the columns."""
    values = [_filled(table.rows, column) for column in range(len(table.headers))]
    mobiles = [_count_mobiles(column_values) for column_values in values]
    candidates = [column for column, count in enumerate(mobiles) if count * 2 > len(values[column])]
    phone = _phone_column(table.headers, candidates)
    free_names = _free_names(table.headers)

    lines = []
    if table.sheet is not None:
        others = [name for name in table.sheets if name != table.sheet]
        lines.append(f'Sheet: "{table.sheet}"' + (f" (the others: {_quoted(others)})" if others else ""))
    if table.encoding:
        lines.append(f"Encoding: {table.encoding}")
    lines.append(f"Rows: {len(table.rows)}, without the headers")

    notes = [
        *_phone_notes(table.headers, mobiles, candidates, phone),
        *_value_notes(table, phone),
        *_header_notes(table.headers, values, free_names),
    ]
    if notes:
        lines += ["", "To check first:", *(f"- {note}" for note in notes)]

    lines += ["", "Columns:"]
    for column, header in enumerate(table.headers):
        filled = len(values[column])
        line = f"- {_describe_header(header, column, free_names)}; {filled} of {len(table.rows)} rows have a value"
        if filled:
            line += f", the longest of {max(map(len, values[column]))} characters"
        if column in candidates or (filled and _names_a_phone(header)):
            line += "; PHONE: " if column == phone else "; "
            line += f"{mobiles[column]} of its {filled} values "
            line += "is a Spanish mobile" if mobiles[column] == 1 else "are Spanish mobiles"
        lines.append(line)
    return lines


# At the start of a word, so that `automóvil` is not one, and the short ones whole: `cel` is not `celda`.
_PHONE_WORD = re.compile(
    r"(?<![a-z])(?:telefono|movil|(?:tele|cell)?phone|mobile|celular|whats ?app"
    r"|(?:tel|telf|tlf|tlfno|tfno|tfo|cel)(?![a-z]))"
)


def _names_a_phone(header: str) -> bool:
    letters = unicodedata.normalize("NFD", header)
    plain = "".join(char for char in letters if not unicodedata.combining(char))
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", plain)  # TelefonoMovil
    return _PHONE_WORD.search(words.lower()) is not None


def _phone_column(headers: list[str], candidates: list[int]) -> int | None:
    """The column with the phones, or None when only a person can say which one it is."""
    if len(candidates) > 1:
        candidates = [column for column in candidates if _names_a_phone(headers[column])]
    return candidates[0] if len(candidates) == 1 else None


def _phone_notes(headers: list[str], mobiles: list[int], candidates: list[int], phone: int | None) -> list[str]:
    if not candidates:
        return ["no column is the phone: in none are more than half of the values Spanish mobiles"]
    if phone is None:
        return [
            f"{_columns_text(headers, candidates)} look like phones: the person has to say which one is the customers'"
        ]
    aside = [column for column in candidates if column != phone]
    if aside:
        return [
            f"most values are Spanish mobiles in {_columns_text(headers, aside)} too, and "
            f"{_columns_text(headers, [phone])} is taken as the phone for its name: the person has to say which one is "
            "the customers'"
        ]
    others = [column for column, header in enumerate(headers) if column != phone and _names_a_phone(header)]
    if others and not _names_a_phone(headers[phone]):
        return [
            f"{_columns_text(headers, [phone])} looks like the phone by its values, and "
            f"{_columns_text(headers, others)} by its name: the person has to say which one is the customers'"
        ]
    others = [column for column in others if mobiles[column]]
    if others:
        return [
            f"there are Spanish mobiles in {_columns_text(headers, others)} too, and "
            f"{_columns_text(headers, [phone])} is the one taken as the phone"
        ]
    return []


def _columns_text(headers: list[str], columns: Iterable[int]) -> str:
    """The names of some columns, with the number of the ones that a name does not tell apart."""
    return _listed(
        f'"{headers[column]}"' + (f" (column {column + 1})" if headers.count(headers[column]) > 1 else "")
        if headers[column] else f"column {column + 1}"
        for column in columns
    )


# What is between two letters when an accent has been read in the wrong encoding, as in `MuÃ±oz` or `Mu¤oz`.
_BETWEEN_LETTERS = re.compile(r"(?<=[^\W\d_])[^\x00-\x7f]+(?=[^\W\d_])")
_GOOD_BETWEEN_LETTERS = "·´’\u2010\u2011\xa0\u202f"  # Col·legi, O’Donnell, the hyphens and no-break spaces
# The two bytes of an accent in UTF-8, read one by one in Windows-1252. The second one can be a letter, as in `RaÃºl`,
# or have nothing to see, as with the `í` of `García`.
_TWO_BYTES = re.compile(r"[ÃÂ][\x80-\xbf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]")


def _may_be_garbled(value: str) -> bool:
    if value.isascii():
        return False
    return "\ufffd" in value or _TWO_BYTES.search(value) is not None or any(
        not (char.isalpha() or unicodedata.combining(char) or char in _GOOD_BETWEEN_LETTERS)
        for between in _BETWEEN_LETTERS.findall(value)
        for char in between
    )


def _value_notes(table: Table, phone: int | None) -> list[str]:
    notes = []
    if table.hidden:
        notes.append(
            f"{len(table.hidden)} of the rows {'is' if len(table.hidden) == 1 else 'are'} hidden in the sheet, by a "
            "filter or by hand, and read too: the person has to say if they are for the campaign"
        )
    garbled = [
        (number, column)
        for number, cells in table.rows for column, value in enumerate(cells) if _may_be_garbled(value)
    ]
    if garbled:
        rows = sorted({number for number, _ in garbled})
        columns = sorted({column for _, column in garbled})
        notes.append(
            f"{len(garbled)} value{'s' * (len(garbled) > 1)}, in {_columns_text(table.headers, columns)}, may have "
            f"broken accents, in {_rows_text(rows)}: look at them, and if they are, export the file again in UTF-8"
        )
    partial = sorted(table.partial - {phone})
    if partial:
        notes.append(
            f"the sheet shows {_columns_text(table.headers, partial)} in another way, such as with a currency, a unit "
            "or the name of a month: here a number is alone and a date is dd/mm/yyyy, so write the rest in the message"
        )
    return notes


def _header_notes(headers: list[str], values: list[list[str]], free_names: dict[int, str]) -> list[str]:
    notes = [
        f"column {column + 1} has values and no header: give it one in the file to use it"
        for column, header in enumerate(headers) if not header and values[column]
    ]
    for header, times in Counter(header for header in headers if header).items():
        if times > 1:
            columns = _listed(column for column, other in enumerate(headers, 1) if other == header)
            notes.append(f'"{header}" is the header of columns {columns}: give each one its own in the file')
    for column, free_name in free_names.items():
        name = template_name(headers[column])
        if name:
            notes.append(
                f'"{headers[column]}" has the name of another column in a message, {{{{.{name}}}}}: to use it, give it '
                f"its own with {_column_option(headers[column], free_name)}"
            )
    return notes


def _free_names(headers: list[str]) -> dict[int, str]:
    """A name for each column that no message can use, or that it cannot tell from another."""
    names = [template_name(header) for header in headers]
    taken = {name for name in names if name}
    free_names = {}
    for column, header in enumerate(headers):
        if not header or header in headers[:column]:
            continue  # only the file can give these a name
        if names[column] and names[column] not in names[:column]:
            continue
        base = free_name = _suggested_name(header, column)
        number = 2
        while template_name(free_name) in taken:
            free_name = f"{base}_{number}"
            number += 1
        taken.add(template_name(free_name))
        free_names[column] = free_name
    return free_names


def _column_option(header: str, name: str) -> str:
    return f"--column {_shell_quoted(f'{header}={name}')}"


def _describe_header(header: str, column: int, free_names: dict[int, str]) -> str:
    if not header:
        return f"column {column + 1}, with no header"
    name = template_name(header)
    if name:
        return f'"{header}": {{{{.{name}}}}}'
    if column not in free_names:
        return f'"{header}": no message can use this name'
    option = _column_option(header, free_names[column])
    return f'"{header}": no message can use this name, so give it another with {option}'


def _own_line(error: Exception) -> int:
    """The last line of this file that an error went through."""
    line, trace = 0, error.__traceback__
    while trace:
        if trace.tb_frame.f_code.co_filename == _own_line.__code__.co_filename:
            line = trace.tb_lineno
        trace = trace.tb_next
    return line


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="recipients.py", description="Reads a customers' file without showing its data."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="say the columns of a file, and no value of it")
    inspect.add_argument("file", metavar="FILE", type=Path, help="a CSV, .xlsx or JSON file")
    inspect.add_argument("--sheet", metavar="NAME", help="the sheet of the workbook, when it is not the first")
    args = parser.parse_args(argv)
    try:
        lines = [f"File: {_one_line(args.file.name)}", *_describe(read_table(args.file, args.sheet))]
    except SourceError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # its text and its traceback may have a customer's data
        print(f"error: recipients.py has a bug: {type(error).__name__} at its line {_own_line(error)}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    # Claude reads UTF-8, and Windows would write in its own encoding.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
