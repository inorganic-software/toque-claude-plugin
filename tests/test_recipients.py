import contextlib
import csv
import errno
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape, quoteattr

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/toque/scripts/recipients.py"


def load_script():
    spec = importlib.util.spec_from_file_location("recipients", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    with mock.patch.object(sys, "dont_write_bytecode", True):  # no __pycache__ inside the plugin
        spec.loader.exec_module(module)
    return module


recipients = load_script()

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

# The number formats of the cells: `s="1"` in a cell is the second one.
GENERAL, DATE, DATE_TIME, TIME, MONEY, HOURS, PERCENT, OTHER = range(8)
MONEY_CODE = r'#,##0.00\ "de saldo";[Red]\-#,##0.00\ "de saldo"'


def styles(other):
    """The styles of a workbook. `other` is the code of the last format."""
    codes = [r"dd\/mm\/yyyy\ hh:mm;@", MONEY_CODE, "[h]:mm", other]
    formats = "".join(f'<numFmt numFmtId="{n}" formatCode={quoteattr(code)}/>' for n, code in enumerate(codes, 164))
    cells = "".join(f'<xf numFmtId="{n}"/>' for n in (0, 14, 164, 20, 165, 166, 9, 167))
    return (
        f'<styleSheet xmlns="{MAIN_NS}"><numFmts>{formats}</numFmts>'
        f'<cellStyleXfs><xf numFmtId="22"/></cellStyleXfs><cellXfs>{cells}</cellXfs></styleSheet>'
    )


def rels(*targets):
    """The relationships file for (id, type, target)."""
    items = "".join(
        f'<Relationship Id="{id_}" Type="{OFFICE_NS}/{type_}" Target="{target}"/>' for id_, type_, target in targets
    )
    return f'<Relationships xmlns="{PACKAGE_NS}">{items}</Relationships>'


def workbook(sheets, shared="", date1904=False, hidden=(), charts=(), number_format="General"):
    """The bytes of an .xlsx. `sheets` has the rows of each sheet, as XML, and `shared` the shared strings.

    `hidden` and `charts` name the sheets that are not seen and the ones that are a chart.
    """
    names = "".join(
        f'<sheet name={quoteattr(name)} sheetId="{n}" r:id="rId{n}"'
        f'{" state=" + quoteattr("hidden") if name in hidden else ""}/>'
        for n, name in enumerate(sheets, 1)
    )
    parts = {
        "_rels/.rels": rels(("rId1", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": f'<workbook xmlns="{MAIN_NS}" xmlns:r="{OFFICE_NS}">'
                           f'<workbookPr{" date1904=" + quoteattr("1") if date1904 else ""}/>'
                           f"<sheets>{names}</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": rels(
            *[
                (f"rId{n}", "chartsheet" if name in charts else "worksheet", f"worksheets/sheet{n}.xml")
                for n, name in enumerate(sheets, 1)
            ],
            ("rId98", "sharedStrings", "/xl/sharedStrings.xml"),
            ("rId99", "styles", "styles.xml"),
        ),
        "xl/sharedStrings.xml": f'<sst xmlns="{MAIN_NS}">{shared}</sst>',
        "xl/styles.xml": styles(number_format),
    }
    for n, rows in enumerate(sheets.values(), 1):
        parts[f"xl/worksheets/sheet{n}.xml"] = (
            f'<worksheet xmlns="{MAIN_NS}"><sheetData>{rows}</sheetData></worksheet>'
        )
    return zipped(parts)


def with_entity(content):
    """The same workbook, where the first sheet has a value that is an entity."""
    parts = unzipped(content)
    sheet = "xl/worksheets/sheet1.xml"
    parts[sheet] = '<!DOCTYPE x [<!ENTITY a "Zulema">]>' + parts[sheet].replace("Zulema", "&a;")
    return zipped(parts)


def unzipped(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def zipped(parts):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def text_rows(*rows):
    """Rows of inline text, from row 1 and column A."""
    return "".join(
        f'<row r="{number}">'
        + "".join(
            f'<c r="{"ABCDEFGHI"[column]}{number}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
            for column, value in enumerate(row)
        )
        + "</row>"
        for number, row in enumerate(rows, 1)
    )


class RecipientsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, content):
        path = self.dir / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def read(self, name, content, sheet=None):
        return recipients.read_table(self.write(name, content), sheet)

    def refused(self, name, content, sheet=None):
        """The text of the SourceError that the file gives."""
        with self.assertRaises(recipients.SourceError) as caught:
            self.read(name, content, sheet)
        return str(caught.exception)

    def run_script(self, *args):
        """Run the script as a user does, from another folder."""
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT), *map(str, args)], cwd=elsewhere, capture_output=True, timeout=60
            )
        # On Windows a program ends its lines with `\r\n`. Any other `\r` would be of a value of the file.
        out, err = (output.decode("utf-8").replace(os.linesep, "\n") for output in (result.stdout, result.stderr))
        self.assertNotIn("\r", out + err)
        return result.returncode, out, err

    def run_here(self, *args):
        """Run the script in this process, where a test can change what it calls."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = recipients.main([str(arg) for arg in args])
        return code, out.getvalue(), err.getvalue()

    def assert_no_secret(self, *outputs):
        for output in outputs:
            for secret in SECRETS:
                self.assertNotIn(secret.lower(), output.lower())

    def assert_only_the_owner_reads(self, folder, *files):
        if os.name == "nt":
            return
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for file in files:
            self.assertEqual(stat.S_IMODE((folder / file).stat().st_mode), 0o600, file)


class DelimitedTest(RecipientsTest):
    def test_reads_what_a_spanish_excel_saves(self):
        text = "Teléfono;Apellido;Saldo\r\n600000001;Muñoz;12,50\r\n600000002;Peña;3,00\r\n"
        commas = text.replace(",", ".").replace(";", ",")
        files = {
            "; Windows-1252": text.encode("cp1252"),
            "; UTF-8": text.encode("utf-8"),
            ", UTF-8": commas.encode("utf-8"),
            ", UTF-8 with BOM": commas.encode("utf-8-sig"),
            "tabs UTF-16": text.replace(";", "\t").encode("utf-16"),
            "| UTF-8": text.replace(";", "|").encode("utf-8"),
        }
        for name, content in files.items():
            with self.subTest(name):
                table = self.read("clientes.csv", content)
                self.assertEqual(table.headers, ["Teléfono", "Apellido", "Saldo"])
                self.assertEqual([number for number, _ in table.rows], [2, 3])
                self.assertEqual([cells[1] for _, cells in table.rows], ["Muñoz", "Peña"])
                self.assertEqual((table.sheet, table.sheets), (None, []))

    def test_the_encoding_is_known_when_it_is_not_utf_8(self):
        text = "telefono;nombre\n600000001;Muñoz\n"
        for codec, encoding in (("utf-8", None), ("utf-8-sig", None), ("cp1252", "Windows-1252"), ("utf-16", "UTF-16")):
            with self.subTest(codec):
                self.assertEqual(self.read("a.csv", text.encode(codec)).encoding, encoding)

    def test_a_file_in_two_encodings_is_refused(self):
        good = 'telefono;nombre\n600000001;"Peña\nMuñoz"\n600000002;Núñez\n'.encode("utf-8")
        message = self.refused("a.csv", good + "600000003;Ibáñez\n600000004;Muñoz\n".encode("cp1252"))
        self.assertIn("row 4 ", message)  # as a spreadsheet counts them, with a line break inside a value
        self.assertIn("UTF-8", message)
        content = '[{"nombre": "Peña"},\n {"nombre": "Núñez"},\n'.encode("utf-8") + b' {"nombre": "Mu\xf1oz"}]'
        self.assertIn("line 3 ", self.refused("a.json", content))

    def test_a_separator_inside_quotes_is_not_one(self):
        table = self.read("a.csv", 'Dirección;Nombre\n"Gran Vía, 1";Ana\n"Calle Mayor; 2, 3º";Eva\n')
        self.assertEqual(table.headers, ["Dirección", "Nombre"])
        self.assertEqual(table.rows, [(2, ["Gran Vía, 1", "Ana"]), (3, ["Calle Mayor; 2, 3º", "Eva"])])

    def test_a_comma_in_every_record_is_not_the_separator(self):
        table = self.read("a.csv", "Apellidos, nombre;Teléfono\nMuñoz, Ana;600000001\nPeña, Eva;600000002\n")
        self.assertEqual(table.headers, ["Apellidos, nombre", "Teléfono"])

    def test_one_column_has_no_separator(self):
        table = self.read("a.csv", "telefono\n600000001\n600000002\n")
        self.assertEqual((table.headers, table.rows), (["telefono"], [(2, ["600000001"]), (3, ["600000002"])]))

    def test_rows_have_the_number_that_a_spreadsheet_shows(self):
        table = self.read("a.csv", '\ntelefono;nota\n600000001;"dos\nlíneas"\n;\n600000002;\n')
        self.assertEqual(table.rows, [(3, ["600000001", "dos\nlíneas"]), (5, ["600000002", ""])])

    def test_every_row_has_a_cell_for_each_header(self):
        table = self.read("a.csv", "telefono;nombre;nota;;\n600000001;Ana;;;\n600000002\n600000003;Eva;x;;;;\n")
        self.assertEqual(table.headers, ["telefono", "nombre", "nota"])
        self.assertEqual([len(cells) for _, cells in table.rows], [3, 3, 3])
        table = self.read("a.csv", "telefono;;nota\n600000001;Ana;x\n")
        self.assertEqual((table.headers, table.rows), (["telefono", "", "nota"], [(2, ["600000001", "Ana", "x"])]))

    def test_a_space_after_the_separator_is_not_of_the_value(self):
        table = self.read("a.csv", 'telefono, nombre, ciudad\n600000001, "Muñoz, Ana", Madrid\n')
        self.assertEqual(table.headers, ["telefono", "nombre", "ciudad"])
        self.assertEqual(table.rows, [(2, ["600000001", "Muñoz, Ana", "Madrid"])])

    def test_a_row_longer_than_the_headers_is_refused(self):
        header, good = "telefono,nombre,direccion,ciudad\n", "600000002,Eva,Gran Vía 1,Sevilla\n"
        shifted = "600000001,Ana,Calle Mayor, 2,Madrid\n"
        message = self.refused("a.csv", header + good + shifted + good + shifted)
        self.assertIn("rows 3 and 5 ", message)
        self.assertIn("quotes", message)
        message = self.refused("a.csv", header + good + shifted)
        self.assertIn("row 3 ", message)
        message = self.refused("a.csv", header + shifted * 12)
        self.assertIn("rows 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 2 more ", message)
        # Under a separator at the end of the headers, the value has no name.
        self.assertIn("row 2 ", self.refused("a.csv", "telefono;nombre;\n600000001;Ana;x\n"))

    def test_the_errors_that_excel_saves_as_text(self):
        for error in (
            "#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!",
            "#N/D", "#¡REF!", "#¡VALOR!", "#¡DIV/0!", "#¿NOMBRE?", "#¡NUM!", "#¡NULO!",
            "#SPILL!", "#CALC!", "#FIELD!", "#BLOCKED!", "#UNKNOWN!", "#¡DESBORDAMIENTO!", "#¡CÁLCULO!", "#¡CAMPO!",
        ):
            with self.subTest(error):
                text = f"movil;nombre;zona\n600000001;Eva;Sur\n{error};;\n600000002; {error} ;Sur\n"
                expected = [(2, ["600000001", "Eva", "Sur"]), (3, ["", "", ""]), (4, ["600000002", "", "Sur"])]
                for name, content in (
                    ("a.csv", text.encode("cp1252")), ("a.tsv", text.replace(";", "\t").encode("utf-16"))
                ):
                    table = self.read(name, content)
                    self.assertEqual((table.rows, table.errors), (expected, {3: [0], 4: [1]}))
        for value in ("#N/D pendiente", "N/A", "#n/a", "#1", "# N/A", "#1!", "#REBAJAS", "#¡Oferta!", "#OK! 2x1", "#!",
                      "¡SPILL!", "#2X1!"):  # fmt: skip
            table = self.read("a.csv", f"movil;nombre\n600000001;{value}\n")
            self.assertEqual((table.rows, table.errors), ([(2, ["600000001", value])], {}))
        table = self.read("a.json", '[{"movil": "600000001", "nombre": "#N/A"}]')
        self.assertEqual((table.rows, table.errors), ([(1, ["600000001", "#N/A"])], {}))
        # An address with a comma has moved the error out of the last column, and `2` is no city.
        text = "movil,direccion,ciudad\n600000001,Gran Vía 1,Madrid\n600000002,Calle Mayor, 2,#N/D\n"
        self.assertIn("row 3 has more values", self.refused("a.csv", text))

    def test_the_line_that_says_the_separator_to_excel(self):
        for line in ("sep=;\r\n", "SEP=;\n", '"sep=;"\n'):
            with self.subTest(line):
                # With the comma, the rows would have two columns too.
                table = self.read("a.csv", line + "Apellidos, nombre;telefono\r\nMuñoz, Ana;600000001\r\n")
                self.assertEqual(table.headers, ["Apellidos, nombre", "telefono"])
                self.assertEqual(table.rows, [(2, ["Muñoz, Ana", "600000001"])])
        table = self.read("a.csv", ("sep=\t\ntelefono\tnombre\n600000001\tAna\n").encode("utf-16"))
        self.assertEqual(table.headers, ["telefono", "nombre"])
        self.assertEqual(self.read("a.csv", "sep=^\ntelefono^nombre\n600000001^Ana\n").headers, ["telefono", "nombre"])

    def test_a_header_is_one_line_with_nothing_hidden(self):
        table = self.read("a.csv", 'telefono;"  fecha\r\nde  entrega ";"\x1b[31mnombre \u202e\u200b y"\n600000001;;\n')
        self.assertEqual(table.headers, ["telefono", "fecha de entrega", "[31mnombre y"])
        # The same letter in one character or in two.
        self.assertEqual(self.read("a.csv", "u\u0301ltima\nx\n").headers, ["última"])


class WorkbookTest(RecipientsTest):
    def cells(self, cells, **options):
        """The values of a row with these cells, as XML, below a header in A1:H1."""
        header = text_rows([f"Columna {letter}" for letter in "ABCDEFGH"])
        table = self.read("a.xlsx", workbook({"Hoja1": f'{header}<row r="2">{cells}</row>'}, **options))
        return table.rows[0][1]

    def test_xlsx_cells(self):
        shared = (
            "<si><t>Muñoz</t></si>"
            "<si><r><rPr><b/></rPr><t>Ana </t></r><r><t>María</t></r><rPh sb='0' eb='1'><t>no</t></rPh></si>"
        )
        values = self.cells(
            '<c r="A2" t="s"><v>0</v></c>'
            '<c r="B2" t="s"><v>1</v></c>'
            '<c r="C2" t="inlineStr"><is><r><t>Gran </t></r><r><t>Vía</t></r></is></c>'
            '<c r="D2"><v>600000001</v></c>'
            f'<c r="E2" s="{DATE}"/>'
            f'<c r="G2" s="{DATE}"><v>46402</v></c>'
            f'<c r="H2" s="{DATE_TIME}"><v>46402.395833333336</v></c>',
            shared=shared,
        )
        self.assertEqual(
            values, ["Muñoz", "Ana María", "Gran Vía", "600000001", "", "", "15/01/2027", "15/01/2027 09:30"]
        )

    def test_xlsx_dates_that_count_from_1904(self):
        values = self.cells(
            f'<c r="A2" s="{DATE}"><v>44940</v></c><c r="B2" s="{DATE_TIME}"><v>44940.395833333336</v></c>',
            date1904=True,
        )
        self.assertEqual(values[:2], ["15/01/2027", "15/01/2027 09:30"])

    def test_xlsx_other_values(self):
        cases = [
            ("a number stored with an exponent", '<c r="A2"><v>6.00000001E8</v></c>', "600000001"),
            ("a number with .0", '<c r="A2"><v>600000001.0</v></c>', "600000001"),
            ("a number with decimals", '<c r="A2"><v>12.5</v></c>', "12,5"),
            ("1.1 as a spreadsheet stores it", '<c r="A2"><v>1.1000000000000001</v></c>', "1,1"),
            ("a yes", '<c r="A2" t="b"><v>1</v></c>', "TRUE"),
            ("a no", '<c r="A2" t="b"><v>0</v></c>', "FALSE"),
            ("a formula", '<c r="A2" t="str"><f>B2&amp;C2</f><v>Ana</v></c>', "Ana"),
            ("an error is no value", '<c r="A2" t="e"><f>VLOOKUP(1,B:C,2)</f><v>#N/A</v></c>', ""),
            ("midnight is not a time", f'<c r="A2" s="{DATE_TIME}"><v>46402</v></c>', "15/01/2027"),
            ("a time a moment short", f'<c r="A2" s="{DATE_TIME}"><v>46402.00347222222</v></c>', "15/01/2027 00:05"),
            ("a time that the format hides", f'<c r="A2" s="{DATE}"><v>46402.5</v></c>', "15/01/2027"),
            ("a date that is not there", f'<c r="A2" s="{DATE}"><v>0</v></c>', ""),
            ("a date and time that is not there", f'<c r="A2" s="{DATE_TIME}"><v>0</v></c>', ""),
            ("the time of midnight", f'<c r="A2" s="{TIME}"><v>0</v></c>', "00:00"),
            ("no hours", f'<c r="A2" s="{HOURS}"><v>0</v></c>', "00:00"),
            ("a time alone", f'<c r="A2" s="{TIME}"><v>0.39583333333333331</v></c>', "09:30"),
            ("a time with the format of a date", f'<c r="A2" s="{DATE_TIME}"><v>0.39583333333333331</v></c>', "09:30"),
            ("the time of a date", f'<c r="A2" s="{TIME}"><v>46402.395833333336</v></c>', "09:30"),
            ("hours over a day", f'<c r="A2" s="{HOURS}"><v>1.1041666666666667</v></c>', "26:30"),
            ("a date as text", '<c r="A2" t="d"><v>2027-01-15T09:30:00</v></c>', "15/01/2027 09:30"),
            ("no date is so far", f'<c r="A2" s="{DATE}"><v>600000001</v></c>', "600000001"),
            ("a line break of Windows", '<c r="A2" t="inlineStr"><is><t>a_x000D_\nb</t></is></c>', "a\r\nb"),
            ("cells without a reference", '<c><v>1</v></c><c r="B2"><v>2</v></c>', "1"),
        ]
        for name, cell, expected in cases:
            with self.subTest(name):
                # A second value, so that no case is an empty row.
                self.assertEqual(self.cells(cell + '<c r="H2"><v>1</v></c>')[0], expected)

    def number(self, stored, code):
        """A number with this format, and whether the sheet shows more than what is read."""
        rows = text_rows(["telefono", "importe"]) + (
            f'<row r="2"><c r="A2"><v>1</v></c><c r="B2" s="{OTHER}"><v>{stored}</v></c></row>'
        )
        table = self.read("a.xlsx", workbook({"Hoja1": rows}, number_format=code))
        return table.rows[0][1][1], table.partial == {1}

    def test_a_number_is_read_as_the_sheet_shows_it(self):
        accounting = r'_-* #,##0.00\ "€"_-;\-* #,##0.00\ "€"_-;_-* "-"??\ "€"_-;_-@_-'
        cases = [
            # stored, format, what is read, whether the sheet shows more
            ("8001", "00000", "08001", False),
            ("0.25", "0%", "25%", False),
            ("0.12345", "0.0%", "12,3%", False),
            ("40.329299999999996", '#,##0.00 "€"', "40,33", True),
            ("40.329299999999996", "#,##0.00", "40,33", False),
            ("0.30000000000000004", "General", "0,3", False),
            ("1234.5", "General", "1234,5", False),
            ("1234567", "General", "1234567", False),
            ("3.3333333333333335", "General", "3,333333333", False),
            ("-3.3333333333333335", "General", "-3,333333333", False),
            ("0.66666666666666663", "General", "0,666666667", False),
            ("1234.5678901234", "General", "1234,56789", False),
            ("1234567.8912345", "General", "1234567,891", False),
            ("12345678901.5", "General", "12345678902", False),
            ("9.99999999999", "General", "10", False),
            ("123456789012345", "General", "123456789012345", False),
            ("3.3333333333333335", "@", "3,333333333", False),
            ("1234.5", "#,##0.00", "1.234,50", False),
            ("1234567.891", "#,##0", "1.234.568", False),
            ("12", "0.00", "12,00", False),
            ("12.5", "0.0#", "12,5", False),
            ("12", "0.##", "12", False),
            ("2.675", "0.00", "2,68", False),
            ("0.5", "0", "1", False),
            ("-12.5", "0.00", "-12,50", False),
            ("-0.001", "0.00", "0,00", False),
            ("-73915.4408", "0.00", "-73915,44", False),
            ("-600000001", "#,##0", "-600.000.001", False),
            ("-12.5", r"#,##0.00;[Red]\-#,##0.00", "-12,50", False),
            ("-12.5", "#,##0.00;[Red]#,##0.00", "-12,50", True),
            ("-12.5", "#,##0.00_);(#,##0.00)", "-12,50", True),
            ("1234.5", accounting, "1.234,50", True),
            ("-1234.5", accounting, "-1.234,50", True),
            ("0", accounting, "0,00", True),
            ("1234.5", "#,##0.00 [$€-C0A]", "1.234,50", True),
            ("1234.5", "[$-C0A]#,##0.00", "1.234,50", False),
            ("3", '0" uds"', "3", True),
            ("3", 'General" uds"', "3", True),
            ("1500000", '0.0,,"M"', "1,5", True),
            ("0.5", "# ?/?", "0,5", True),
            ("1234567", "0.00E+00", "1234567", True),
            ("5551234", "[<=9999999]###-####;(###) ###-####", "5551234", True),
            ("5551234", "[<1000]0;0.00", "5551234", True),
            ("12345", r"00\-000", "12345", True),
            ("12345", r"#\ ##0", "12345", True),
            ("1", '"si";"si";"no"', "1", True),
            ("0", "#", "0", True),
            ("3", "@", "3", False),
            ("12345678901234567", "0", "12345678901234600", False),
            ("1E-7", "General", "0,0000001", False),
            ("600000001", "#,##0", "600000001", False),
            ("600000001", "0.00E+00", "600000001", False),
            ("600000001", r"000\ 000\ 000", "600000001", False),
            ("34600000001", "0.00", "34600000001", False),
        ]
        for stored, code, shown, more in cases:
            with self.subTest(f"{stored} as {code}"):
                self.assertEqual(self.number(stored, code), (shown, more))

    def test_a_date_that_the_sheet_shows_in_another_way(self):
        for code, another in (
            ("dd/mm/yyyy", False), ("d/m/yy", False), ("yyyy-mm-dd", False), (r"dd\/mm\/yyyy\ hh:mm", False),
            ("d/m/yyyy h:mm:ss AM/PM", False), ("[$-C0A]dd/mm/yyyy;@", False),
            ("mmmm yyyy", True), ("d-mmm", True), ("yyyy", True), ("dd/mm", True), ("mm/yyyy", True),
            ("d-mmm-yy", True), ("dd hh:mm", True), ("dd/yyyy hh:mm", True), ("dddd, dd/mm/yyyy", True),
            ('d "de" mmmm "de" yyyy', True),
        ):
            with self.subTest(code):
                self.assertEqual(self.number("46402", code), ("15/01/2027", another))
        for code, another in (("dd/mm/yyyy", False), ("mmmm yyyy", True)):
            with self.subTest(f"{code}, stored as a text"):
                rows = text_rows(["cita"]) + f'<row r="2"><c r="A2" s="{OTHER}" t="d"><v>2027-01-15</v></c></row>'
                table = self.read("a.xlsx", workbook({"Hoja1": rows}, number_format=code))
                self.assertEqual((table.rows, table.partial), ([(2, ["15/01/2027"])], {0} if another else frozenset()))
        for code in ("hh:mm", "h:mm AM/PM", "[h]:mm"):
            with self.subTest(code):
                self.assertEqual(self.number("0.39583333333333331", code), ("09:30", False))

    def test_the_dates_that_excel_does_not_write_down(self):
        rows = text_rows(["cita"]) + f'<row r="2"><c r="A2" s="{DATE}"><v>46402</v></c></row>'
        parts = unzipped(workbook({"Hoja1": rows}))
        built_in = parts["xl/styles.xml"]
        for number, another in ((14, False), (22, False), (15, True), (16, True), (17, True)):
            with self.subTest(number):
                parts["xl/styles.xml"] = built_in.replace('<xf numFmtId="14"/>', f'<xf numFmtId="{number}"/>')
                table = self.read("a.xlsx", zipped(parts))
                self.assertEqual((table.rows, table.partial), ([(2, ["15/01/2027"])], {0} if another else frozenset()))

    def test_a_format_that_excel_does_not_write_down(self):
        self.assertEqual(self.cells(f'<c r="A2" s="{PERCENT}"><v>0.25</v></c>')[0], "25%")

    def test_a_text_with_more_in_its_format(self):
        for code, more in (
            ('"Sr. "@', True), ("0;-0;0;", True), ("@", False), ("0.00;-0.00;0;_-@_-", False), ("0.00", False)
        ):
            with self.subTest(code):
                rows = text_rows(["telefono", "nombre"]) + (
                    f'<row r="2"><c r="B2" s="{OTHER}" t="inlineStr"><is><t>Eva</t></is></c></row>'
                )
                table = self.read("a.xlsx", workbook({"Hoja1": rows}, number_format=code))
                self.assertEqual((table.rows, table.partial), ([(2, ["", "Eva"])], {1} if more else frozenset()))

    def test_the_format_of_a_header_says_nothing_of_its_column(self):
        rows = f'<row r="1"><c r="A1" s="{OTHER}"><v>2024</v></c></row><row r="2"><c r="A2"><v>3</v></c></row>'
        table = self.read("a.xlsx", workbook({"Hoja1": rows}, number_format='"Ventas "0'))
        self.assertEqual((table.headers, table.partial), (["2024"], frozenset()))

    def test_a_formula_that_gives_nothing_is_a_value(self):
        self.assertEqual(self.cells('<c r="A2" t="str"><f>""</f><v></v></c><c r="B2"><v>1</v></c>')[:2], ["", "1"])

    def test_xlsx_rows_keep_their_number(self):
        rows = (
            '<row r="3"><c r="B3" t="inlineStr"><is><t>telefono</t></is></c></row>'
            '<row r="4" ht="20"/><row r="5"><c r="B5" s="1"/></row>'
            '<row r="7"><c r="B7"><v>600000001</v></c></row>'
        )
        table = self.read("a.xlsx", workbook({"Hoja1": rows}))
        self.assertEqual((table.headers, table.rows), (["", "telefono"], [(7, ["", "600000001"])]))

    def test_xlsx_hidden_rows(self):
        rows = text_rows(["telefono", "nombre"], *[[f"60000000{n}", "Eva"] for n in range(1, 6)], ["", ""])
        for n, on in ((3, "1"), (4, "0"), (5, "true"), (7, "1")):  # the last one has nothing
            rows = rows.replace(f'<row r="{n}">', f'<row r="{n}" hidden="{on}">')
        table = self.read("a.xlsx", workbook({"Hoja1": rows}))
        self.assertEqual(table.hidden, frozenset({3, 5}))
        self.assertEqual([number for number, _ in table.rows], [2, 3, 4, 5, 6])
        self.assertEqual(self.read("a.csv", "telefono\n600000001\n").hidden, frozenset())
        # A header can be hidden and is not a customer.
        rows = text_rows(["telefono"], ["600000001"]).replace('<row r="1">', '<row r="1" hidden="1">')
        self.assertEqual(self.read("a.xlsx", workbook({"Hoja1": rows})).hidden, frozenset())

    def test_a_row_with_only_an_error_of_excel_is_a_customer(self):
        rows = text_rows(["movil", "nombre"], ["600000001", "Eva"]) + (
            '<row r="3"><c r="A3" t="e"><v>#N/A</v></c></row><row r="4"><c r="A4" s="1"/></row>'
            '<row r="5"><c r="B5" t="str"><f>""</f><v></v></c></row>'
            '<row r="6"><c r="A6"><v>600000002</v></c><c r="D6" t="e"><f>1/0</f><v>#DIV/0!</v></c></row>'
        )
        table = self.read("a.xlsx", workbook({"Hoja1": rows}))
        self.assertEqual(table.headers, ["movil", "nombre", "", ""])
        self.assertEqual(
            table.rows, [(2, ["600000001", "Eva", "", ""]), (3, [""] * 4), (6, ["600000002", "", "", ""])]
        )
        self.assertEqual(table.errors, {3: [0], 6: [3]})
        # The ones above the first customer are of nobody.
        rows = '<row r="1"><c r="B1" t="e"><v>#REF!</v></c></row>' + (
            '<row r="2"><c r="A2" t="inlineStr"><is><t>movil</t></is></c><c r="B2" t="e"><v>#REF!</v></c></row>'
            '<row r="3"><c r="A3"><v>600000001</v></c></row>'
        )
        table = self.read("a.xlsx", workbook({"Hoja1": rows}))
        self.assertEqual((table.headers, table.rows, table.errors), (["movil"], [(3, ["600000001"])], {}))

    def test_two_sheets_with_the_same_name_to_the_eye(self):
        sheet = ONE_SHEET["Hoja1"]
        content = workbook({"Bajas": sheet, "Clientes": sheet, "Clientes ": sheet})
        self.assertEqual(self.read("a.xlsx", content).sheet, "Bajas")
        for name in ("Clientes", "Clientes "):
            self.assertIn('two sheets with the name "Clientes"', self.refused("a.xlsx", content, sheet=name))
        content = workbook({"Clientes": sheet, "Clientes\N{NO-BREAK SPACE}": sheet})
        self.assertIn('two sheets with the name "Clientes"', self.refused("a.xlsx", content))

    def test_xlsx_sheets(self):
        content = workbook(
            {
                "Gráfico": "",
                "Listas": text_rows(["zona"], ["Norte"]),
                "Marzo & abril": text_rows(["telefono"], ["600000001"]),
                "Bajas": text_rows(["movil"], ["600000002"]),
            },
            hidden=["Listas"],
            charts=["Gráfico"],
        )
        names = ["Listas", "Marzo & abril", "Bajas"]
        table = self.read("a.xlsx", content)
        self.assertEqual((table.sheet, table.sheets, table.headers), ("Marzo & abril", names, ["telefono"]))
        table = self.read("a.xlsx", content, sheet="Bajas")
        self.assertEqual((table.sheet, table.sheets, table.headers), ("Bajas", names, ["movil"]))
        message = self.refused("a.xlsx", content, sheet="Abril")
        for name in names:
            self.assertIn(name, message)
        self.assertNotIn("Gráfico", message)

    def test_a_file_without_sheets_has_none_to_choose(self):
        self.assertIn("sheet", self.refused("a.csv", "telefono\n600000001\n", sheet="Hoja1"))


OLD_EXCEL = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 24 + b"Zulema 600000001"
ONE_SHEET = {"Hoja1": text_rows(["telefono", "nombre"], ["600000001", "Zulema"])}


def damaged(content):
    """The same zip with a byte of its first sheet changed."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entry = archive.getinfo("xl/worksheets/sheet1.xml")
    at = entry.header_offset + 30 + len(entry.filename) + entry.compress_size // 2
    return content[:at] + bytes([content[at] ^ 0xFF]) + content[at + 1:]


# Each file that is refused, with a piece of the advice that its error gives. The ones with data have SECRETS in them.
REFUSED = {
    "an old .xls": ("a.xls", OLD_EXCEL, ".xlsx"),
    "a workbook with a password": ("a.xlsx", OLD_EXCEL, "password"),
    "a web page called .xls": ("a.xls", "<table><tr><td>Zulema</td><td>600000001</td></tr></table>", ".xlsx"),
    "a formula with no value": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"], ["600000001"])
                  + '<row r="3"><c r="A3"><f>"Zulema"</f></c></row>'}),
        "cell A3",
    ),
    "a formula with an empty value": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"], ["600000001"])
                  + '<row r="3"><c r="A3"><f>"Zulema"</f><v></v></c></row>'}),
        "cell A3",
    ),
    "an empty file": ("a.csv", "", "empty"),
    "a file with blank lines": ("a.csv", "\n;;\n\n", "empty"),
    "an empty sheet": ("a.xlsx", workbook({"Hoja1": "", **{"Clientes": ONE_SHEET["Hoja1"]}}), "Clientes"),
    "an empty list": ("a.json", "[]", "empty"),
    "a header with no rows": ("a.csv", "telefono;nombre\n;\n", "no rows"),
    "text with zeros": ("a.csv", b"telefono\n600000001\0Zulema\n", "UTF-8"),
    "text in an unknown encoding": ("a.csv", b"telefono\n600000001 Zulema\x81\n", "UTF-8"),
    "UTF-8 with a byte that is not": (
        "a.csv", "telefono\n600000001 Zulema".encode("utf-8-sig") + b"\xf1\n", "UTF-8"
    ),
    "a file in two encodings": (
        "a.csv", "telefono;nombre\n600000001;Zulema Peña\n600000002;Núñez\n".encode("utf-8") + b"3;Mu\xf1oz\n", "row 4"
    ),
    "UTF-16 cut in half": ("a.csv", "telefono\n600000001 Zulema".encode("utf-16")[:-1], "UTF-8"),
    "a quote that is not closed": ("a.csv", 'telefono;nombre\n600000002;Eva\n600000001;"Zulema\n', "row 3"),
    "a row with more values than the headers": (
        "a.csv", "telefono,nombre,ciudad\n600000002,Eva,Sevilla\n600000001,Zulema,Quintanilla, 2,Madrid\n", "row 3"
    ),
    "a phone out of its column": ("a.csv", "nombre,telefono\nZulema, Quintanilla,600000001\n", "row 2"),
    "no zip": ("a.xlsx", b"PK\x03\x04 Zulema 600000001", "Excel"),
    "a zip that is not a workbook": ("a.xlsx", zipped({"Zulema 600000001.csv": "telefono\n600000001\n"}), "Excel"),
    "a damaged workbook": ("a.xlsx", damaged(workbook(ONE_SHEET)), "Excel"),
    "a sheet that is not XML": ("a.xlsx", workbook({"Hoja1": "<row><c>Zulema 600000001"}), "Excel"),
    "a number that is not one": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"]) + '<row r="2"><c r="A2"><v>Zulema</v></c></row>'}),
        "Excel",
    ),
    "a date without an end": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"]) + '<row r="2"><c r="A2" s="1"><v>1e999</v></c></row>'}),
        "Excel",
    ),
    "a number without an end": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"]) + '<row r="2"><c r="A2"><v>1e999</v></c></row>'}),
        "Excel",
    ),
    "a text that is not there": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["telefono"]) + '<row r="2"><c r="A2" t="s"><v>7</v></c></row>'}),
        "Excel",
    ),
    "a zip with the shape of a workbook and none in it": (
        "a.xlsx", zipped({"_rels/.rels": rels(("rId1", "thumbnail", "Zulema.png"))}), "Excel"
    ),
    "a sheet with entities": ("a.xlsx", with_entity(workbook(ONE_SHEET)), "Excel"),
    "JSON that is cut": ("a.json", '[{"telefono": "600000001",\n "nombre": "Zulema"', "line 2"),
    "a line that is not JSON": (
        "a.jsonl", '{"telefono": "600000002"}\n{"telefono": "600000001" "Zulema"}\n', "line 2"
    ),
    "JSON that is a text": ("a.json", '"Zulema 600000001"', "list of objects"),
    "a list with no objects": ("a.json", '[["600000001", "Zulema"]]', "list of objects"),
    "an object with a key for each customer": ("a.json", '{"Zulema": "600000001"}', "list of objects"),
    "objects with other keys each": ("a.json", '[{"Zulema": "600000001"}, {"Eva": "600000002"}]', "same keys"),
    "a value with more inside": (
        "a.json", '[{"telefono": "600000001", "envio": {"nombre": "Zulema"}}]', '"envio"'
    ),
    "no header row": ("a.csv", "600000001,Zulema\n600000002,Eva\n", "names of its columns"),
    "no header row, in a workbook": ("a.xlsx", workbook({"Hoja1": text_rows(["Zulema", "+34 600 00 00 01"])}), "names"),
    "no header row, with a phone from abroad": ("a.csv", "Zulema,910000001\nEva,600000001\n", "names of its columns"),
    "no header row, with a mobile cut short": ("a.csv", "Zulema,60000000\nEva,600000001\n", "names of its columns"),
    "no header row, with a rounded mobile": ("a.csv", "Zulema;6,00E+08\nEva;600000001\n", "names of its columns"),
    "no header row, with no phone": ("a.csv", "Zulema,\nEva,600000001\n", "has no header"),
    "no header row, with no phone, in three columns": (
        "a.csv", "Zulema,,Quintanilla\nEva,600000001,Gil\n", "names of its columns"
    ),
    "no header row, with an e-mail": ("a.csv", "Zulema;zulema@example.com\nEva;-\n", "names of its columns"),
    "no header row, with an identity number": ("a.csv", "Zulema;12345678Z\nEva;87654321X\n", "names of its columns"),
    "no header row, with a birth date": (
        "a.csv", "Zulema;Quintanilla;15/01/1980;no tiene\nEva;Gil;01/02/1981;600000001\n", "names of its columns"
    ),
    "no header row, with landlines": ("a.csv", "Zulema;91000000\nEva;910000002\n", "names of its columns"),
    "no header row, with an amount": ("a.csv", "Zulema;8264,19\nEva;3,00\n", "names of its columns"),
    "a title above the headers": (
        "a.csv", "Zulema Quintanilla\ntelefono;nombre;zona\n600000001;Zulema;Norte\n", "looks like a title"
    ),
    "a title above the headers, in a workbook": (
        "a.xlsx",
        workbook({"Hoja1": text_rows(["Zulema"], ["", "telefono", "nombre", "zona"], ["", "600000001", "Eva", "Sur"])}),
        "looks like a title",
    ),
    "one object with a key for each customer, in a list": (
        "a.json", '[{"Zulema": "600000001", "Quintanilla": 600000002, "Eva": "600000003"}]', "one object"
    ),
    "one object with a key for each customer, in a line": (
        "a.jsonl", '{"Zulema": "600000001", "Quintanilla": "+34 600 00 00 02"}', "one object"
    ),
    "an object with the same key twice": (
        "a.json",
        '[{"telefono": "600000002"}, {"telefono": "600000001", "Zulema": "xq7391", "Zulema": "xq7391"}]',
        "object 2",
    ),
    "a phone as a key": ("a.json", '[{"600000001": "Zulema"}, {"600000001": "Eva"}]', "names of its columns"),
    "no key": ("a.json", '[{"": "600000001"}, {"": "600000002"}]', "names of its columns"),
}


class RefusedTest(RecipientsTest):
    def test_refuses_what_it_cannot_read(self):
        for name, (file, content, advice) in REFUSED.items():
            with self.subTest(name):
                message = self.refused(file, content)
                self.assertIn(advice, message)
                self.assertEqual(len(message.splitlines()), 1)

    def test_a_file_with_no_header_row_is_refused(self):
        message = self.refused("a.csv", "600000001,Lucía\n600000002,Eva\n")
        self.assertNotIn("600000001", message)
        self.assertNotIn("Lucía", message)

    def test_refuses_a_path_that_is_no_file(self):
        with self.assertRaises(recipients.SourceError) as caught:
            recipients.read_table(self.dir / "nada.csv")
        self.assertIn("nada.csv", str(caught.exception))
        with self.assertRaises(recipients.SourceError):
            recipients.read_table(self.dir)

    def test_a_file_too_big_is_refused_before_it_fills_the_memory(self):
        big = workbook({"Hoja1": text_rows(["telefono"], ["0" * 100_000])})
        self.assertLess(len(big), 20_000)
        with mock.patch.object(recipients, "MAX_BYTES", 20_000):
            self.assertIn("too big", self.refused("a.xlsx", big))
            self.assertIn("too big", self.refused("a.csv", "telefono\n" + "600000001\n" * 3_000))

    def test_a_sheet_with_too_many_cells_is_refused_while_it_is_read(self):
        # The last column of a sheet is XFD, the 16,384th. The formula after the last row is never reached.
        rows = recipients.MAX_CELLS // 16_384 + 1
        far = "".join(
            f'<row r="{n}"><c r="A{n}"><v>{n}</v></c><c r="XFD{n}"><v>1</v></c></row>' for n in range(2, rows + 2)
        )
        never = f'<row r="{rows + 2}"><c r="A{rows + 2}"><f>1</f></c></row>'
        content = workbook({"Hoja1": text_rows(["telefono"]) + far + never})
        self.assertLess(len(content), 50_000)
        self.assertIn("too big", self.refused("a.xlsx", content))
        # One value there makes every row that long.
        near = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(3, rows + 3))
        far = '<row r="2"><c r="XFD2"><v>1</v></c></row>'
        self.assertIn("too big", self.refused("a.xlsx", workbook({"Hoja1": text_rows(["telefono"]) + far + near})))


class JsonTest(RecipientsTest):
    def test_json(self):
        people = [
            {"telefono": 600000001, "nombre": "Muñoz", "saldo": 12.5, "alta": True},
            {"telefono": "600000002", "saldo": 3.0, "nombre": None, "zona": "Norte\u2028Sur"},
        ]
        expected = (
            ["telefono", "nombre", "saldo", "alta", "zona"],
            [
                (1, ["600000001", "Muñoz", "12.5", "TRUE", ""]),
                (2, ["600000002", "", "3", "", "Norte\u2028Sur"]),
            ],
        )
        lines = "\r\n\r\n".join(json.dumps(person, ensure_ascii=False) for person in people)
        files = {
            "a list": ("a.json", json.dumps(people)),
            "a list on many lines": ("a.json", json.dumps(people, indent=2, ensure_ascii=False)),
            "an object in each line": ("a.jsonl", lines),
            "an object in each line, called .json": ("a.json", lines),
            "a list with no known extension": ("a.txt", json.dumps(people)),
        }
        for name, (file, content) in files.items():
            with self.subTest(name):
                table = self.read(file, content)
                self.assertEqual((table.headers, table.rows), expected)
        one = self.read("a.jsonl", json.dumps(people[0]))
        self.assertEqual(one.rows, [(1, ["600000001", "Muñoz", "12.5", "TRUE"])])

        for nested in ({"calle": "Gran Vía"}, ["Gran Vía"]):
            message = self.refused("a.json", json.dumps([{"telefono": "600000001", "direccion": nested}]))
            self.assertIn('"direccion"', message)
            self.assertNotIn("Vía", message)

    def test_a_number_of_json_is_as_it_is_written(self):
        content = '[{"a": 12.50, "b": 0.30000000000000004, "c": 6.0E8, "d": 12345678901234567890, "e": 3.0}]'
        values = ["12.50", "0.3", "600000000", "12345678901234567890", "3"]
        self.assertEqual(self.read("a.json", content).rows, [(1, values)])

    def test_a_csv_with_brackets_in_its_header_is_no_json(self):
        self.assertEqual(self.read("a.csv", "[telefono],[nombre]\n600000001,Ana\n").headers, ["[telefono]", "[nombre]"])


class HeadersTest(RecipientsTest):
    def test_a_header_that_is_a_value_is_refused(self):
        for value in (
            "15/01/1980", "15-1-80", "1980-01-15", "1980-01-15T09:30:00", "15/01/1980 9:30", "15.01.1980",
            "15-ene-1980", "15 de enero de 1980", "8264,19", "8.264,19", "8264.19", "8264 €", "12 euros", "€ 12",
            "25 %", "123456", "91000000", "91 000 00", "910000001", "12345678Z", "X1234567L", "zulema@example.com",
            "6,00E+08",
        ):
            with self.subTest(value):
                message = self.refused("a.csv", f'nombre;"{value}"\nEva;x\n')
                self.assertIn("column 2", message)
                self.assertNotIn(value, message)

    def test_a_header_with_numbers_is_not_a_value(self):
        for header in (
            "2024", "28013", "1", "curso 2024-2025", "2024-2025", "2024/25", "01/2027", "enero 2027",
            "ventas 15/01/2027", "saldo a 15 de enero", "importe (€)", "%", "zona 12", "movil 2",
        ):
            with self.subTest(header):
                self.assertEqual(self.read("a.csv", f'nombre;"{header}"\nEva;x\n').headers, ["nombre", header])

    def test_half_of_the_headers_may_be_a_title(self):
        for rows in (
            [["Clientes de marzo"], ["telefono", "nombre"], ["600000001", "Eva"]],
            [["telefono"], ["600000001", "Eva"]],
            [["telefono", "nombre"], ["600000001", "Eva", "x", "y"]],
        ):
            with self.subTest(rows[0]):
                message = self.refused("a.xlsx", workbook({"Hoja1": text_rows(*rows)}))
                self.assertIn("looks like a title", message)
                self.assertIn("has no header", message)
        rows = text_rows(["telefono", "nombre"], ["600000001", "Eva", "x"])
        self.assertEqual(self.read("a.xlsx", workbook({"Hoja1": rows})).headers, ["telefono", "nombre", ""])

    def test_a_row_that_is_longer_than_the_others_is_no_title(self):
        rows = "direccion,telefono\nGran Vía 1,600000002\nCalle Mayor, 2, 3,600000001\n"
        self.assertIn("row 3 has more values", self.refused("a.csv", rows))

    def test_one_object_with_one_mobile_is_a_customer(self):
        self.assertEqual(self.read("a.json", '[{"telefono": 600000001, "fijo": 910000001}]').rows,
                         [(1, ["600000001", "910000001"])])


class NamesTest(unittest.TestCase):
    def test_template_names(self):
        cases = {
            "fecha_entrega": "FechaEntrega",
            "FechaEntrega": "Fechaentrega",
            "última compra": "ÚltimaCompra",
            "fecha-de\nentrega": "FechaDeEntrega",
            "  PVP_2027 ": "Pvp2027",
            "importe (€)": None,
            "2pedido": None,
            "m²": None,
            "_": None,
            "": None,
        }
        for header, name in cases.items():
            with self.subTest(header):
                self.assertEqual(recipients.template_name(header), name)


class PhonesTest(unittest.TestCase):
    def test_phones(self):
        for raw in (
            "600000001",
            "+34 600 00 00 01",
            "0034600000001",
            "34600000001",
            "600.000.001",
            "600-000-001",
            "600000001.0",
            "34600000001.0",
            "+34.600000001",
            "600\u00a0000\u00a0001",
            "(+34) 600 000 001",
            "\u202a600000001\u202c",
            " 600000001\n",
        ):
            with self.subTest(raw):
                self.assertEqual(recipients.normalize_phone(raw), "600000001")
        self.assertEqual(recipients.normalize_phone("+34 700 00 00 01"), "700000001")
        for raw in (
            "910000001",
            "60000000",
            "60000000.0",
            "6000000010",
            "71234.5678",
            "-73915.4408",
            "600000001.5",
            "6,00E+08",
            "",
            "+33 600000001",
            "600000001 600000002",
            "600000001 (Ana)",
            "\u0666\u0660\u0660\u0660\u0660\u0660\u0660\u0660\u0661",
        ):
            with self.subTest(raw):
                self.assertIsNone(recipients.normalize_phone(raw))


# Values of the files below. None of them can be in the output by chance.
SECRETS = ["Zulema", "Quintanilla", "zulema@example.com", "600000001", "600 00 00 01", "600000002", "600000003",
           "no tiene", "xq7391", "8264.19", "8264,19"]
HEADERS = ["Teléfono móvil", "nombre", "importe (€)", "nota", "nota", "vacía"]
ROWS = [
    ["+34 600 00 00 01", "Zulema", "8264,19", "xq7391", "a", ""],
    ["600000002", "Quintanilla", "8264,19", "zulema@example.com", "", ""],
    ["600000003", "", "8264,19", "", "", ""],
    ["no tiene", "Zulema Quintanilla", "8264,19", "", "", ""],
]


def delimited(separator):
    return "".join(separator.join(row) + "\r\n" for row in [HEADERS, *ROWS])


class InspectTest(RecipientsTest):
    def inspect(self, path, *options):
        return self.run_script("inspect", path, *options)

    def line(self, output, header):
        """The one line of the output about a column."""
        columns = output.split("\nColumns:\n")[1]
        lines = [line for line in columns.splitlines() if line.startswith(f'- "{header}"')]
        self.assertEqual(len(lines), 1, output)
        return lines[0]

    def notes(self, output):
        """What the output says before the columns."""
        self.assertIn("\nColumns:\n", output)
        return output.split("\nColumns:\n")[0]

    def test_inspect_says_the_shape_and_no_value(self):
        files = {
            "clientes marzo.csv": delimited(";").encode("cp1252"),
            "clientes marzo.tsv": delimited("\t").encode("utf-16"),
            "clientes marzo.xlsx": workbook({"Hoja1": text_rows(HEADERS, *ROWS), "Bajas": ""}),
        }
        for name, content in files.items():
            with self.subTest(name):
                code, out, err = self.inspect(self.write(name, content))
                self.assertEqual((code, err), (0, ""))
                self.assert_no_secret(out)
                self.assertIn("clientes marzo", out)
                self.assertIn("Rows: 4", out)

                phone = self.line(out, "Teléfono móvil")
                self.assertIn("{{.TeléfonoMóvil}}", phone)
                self.assertIn("4 of 4", phone)
                self.assertIn("16 characters", phone)
                self.assertIn("PHONE", phone)
                self.assertIn("3 of its 4 values are Spanish mobiles", phone)
                self.assertEqual(out.count("PHONE"), 1)

                people = self.line(out, "nombre")
                self.assertIn("{{.Nombre}}", people)
                self.assertIn("3 of 4", people)
                self.assertIn("18 characters", people)

                self.assertIn('--column "importe (€)=importe"', self.line(out, "importe (€)"))
                self.assertIn("0 of 4", self.line(out, "vacía"))
                self.assertIn('"nota" is the header of columns 4 and 5', self.notes(out))
                self.assertNotIn("nota=", out)  # an option cannot tell one from the other
                if name.endswith(".xlsx"):
                    self.assertIn('Sheet: "Hoja1"', out)
                    self.assertIn('"Bajas"', out)

    def test_inspect_json(self):
        people = [dict(zip(["telefono", "nombre", "importe (€)", "nota"], row)) for row in ROWS]
        for name, content in {
            "a.json": json.dumps(people),
            "a.jsonl": "\n".join(json.dumps(person) for person in people),
        }.items():
            with self.subTest(name):
                code, out, err = self.inspect(self.write(name, content))
                self.assertEqual((code, err), (0, ""))
                self.assert_no_secret(out)
                self.assertIn("PHONE", self.line(out, "telefono"))
                self.assertIn("3 of 4", self.line(out, "nombre"))
                self.assertIn('--column "importe (€)=importe"', self.line(out, "importe (€)"))

    def test_inspect_says_no_value_of_a_file_it_refuses(self):
        for name, (file, content, _) in REFUSED.items():
            with self.subTest(name):
                code, out, err = self.inspect(self.write(file, content))
                self.assertEqual((code, out), (1, ""))
                self.assertRegex(err, r"\Aerror: [^\r\n]+\n\Z")
                self.assert_no_secret(err)

    def test_inspect_a_sheet(self):
        path = self.write("a.xlsx", workbook({"Hoja1": text_rows(["zona"], ["x"]), "Clientes": ONE_SHEET["Hoja1"]}))
        code, out, _ = self.inspect(path, "--sheet", "Clientes")
        self.assertEqual(code, 0)
        self.assertIn('Sheet: "Clientes"', out)
        self.assertIn("{{.Telefono}}", out)

    def test_a_name_to_use_when_the_header_gives_none(self):
        headers = ["telefono", "2pedido", "%", 'saldo "$(id)"', ""]
        path = self.write("a.xlsx", workbook({"Hoja1": text_rows(headers, ["600000001", "x", "x", "x", "x"])}))
        _, out, _ = self.inspect(path)
        self.assertIn('--column "2pedido=pedido"', out)
        self.assertIn('--column "%=column_3"', out)
        # In double quotes a shell would run it.
        self.assertIn("""--column 'saldo "$(id)"=saldo_id'""", out)
        self.assertIn("- column 5, with no header", out.split("\nColumns:\n")[1])
        self.assertIn("- column 5 has values and no header", self.notes(out))

    def test_no_column_is_the_phone_when_few_are_mobiles(self):
        path = self.write("a.csv", "telefono,nombre\n600000001,Ana\n910000001,Eva\n")
        _, out, _ = self.inspect(path)
        self.assertNotIn("PHONE", out)
        self.assertIn("no column is the phone", self.notes(out))
        self.assertIn("1 of its 2 values is a Spanish mobile", self.line(out, "telefono"))

    def phones(self, *rows):
        """The output for these rows of a CSV, and the header that is marked as the phone."""
        code, out, err = self.inspect(self.write("a.csv", "".join(";".join(row) + "\n" for row in rows)))
        self.assertEqual((code, err), (0, ""))
        for value in {value for row in rows[1:] for value in row if value}:
            self.assertNotIn(value, out)
        marked = [line.split('"')[1] for line in out.splitlines() if "PHONE" in line]
        self.assertLessEqual(len(marked), 1)
        return out, marked[0] if marked else None

    def test_the_phone_is_the_column_with_most_mobiles_among_its_values(self):
        landlines = [["91000000" + str(n), ""] for n in range(8)]
        mobiles = [[f"60000000{n}", f"60000000{n}"] for n in (1, 2, 3)] + [["600000004", ""]]
        out, marked = self.phones(["Teléfono", "Móvil"], *landlines, *mobiles)
        self.assertEqual(marked, "Móvil")
        # The other one is named as a phone too, so the person has to know what is in it.
        self.assertIn("4 of its 12 values are Spanish mobiles", self.line(out, "Teléfono"))
        self.assertIn('"Teléfono"', self.notes(out))

    def test_inspect_says_where_the_sheet_shows_more(self):
        rows = text_rows(["telefono", "saldo", "zona"]) + (
            f'<row r="2"><c r="A2"><v>600000001</v></c><c r="B2" s="{MONEY}"><v>8264.19</v></c></row>'
            '<row r="3"><c r="A3"><v>600000002</v></c><c r="C3"><v>3</v></c></row>'
        )
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows})))
        self.assertIn('the sheet shows "saldo" in another way', self.notes(out))
        self.assert_no_secret(out)
        self.assertNotIn("8.264", out)
        # The spaces between the digits of a phone are of no use to anyone.
        rows = text_rows(["telefono"]) + "".join(
            f'<row r="{n}"><c r="A{n}" s="{OTHER}"><v>{phone}</v></c></row>'
            for n, phone in ((2, 600000001), (3, 600000002), (4, 910000001))
        )
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows}, number_format=r"000\ 00\ 00\ 00")))
        self.assertNotIn("in another way", out)
        rows = text_rows(["telefono", "cita"]) + (
            f'<row r="2"><c r="A2"><v>600000001</v></c><c r="B2" s="{OTHER}"><v>46402</v></c></row>'
        )
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows}, number_format="mmmm yyyy")))
        self.assertIn('the sheet shows "cita" in another way', self.notes(out))
        self.assertIn("dd/mm/yyyy", self.notes(out))
        self.assertNotIn("2027", out)

    def test_inspect_says_that_there_are_hidden_rows(self):
        rows = text_rows(["telefono", "nombre"], *[[f"60000000{n}", "Zulema"] for n in (1, 2, 3)])
        for hidden, expected in (((2,), "1 of the rows is hidden"), ((2, 4), "2 of the rows are hidden")):
            sheet = rows
            for n in hidden:
                sheet = sheet.replace(f'<row r="{n}">', f'<row r="{n}" hidden="1">')
            _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": sheet})))
            self.assertIn(expected, self.notes(out))
            self.assertIn("read too", self.notes(out))
            self.assertIn("Rows: 3", out)
            self.assert_no_secret(out)
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows})))
        self.assertNotIn("hidden", out)

    def test_inspect_says_the_errors_of_excel(self):
        rows = text_rows(["telefono", "saldo", "zona"], ["600000001", "8264,19", "x"]) + (
            '<row r="3"><c r="A3" t="e"><v>#N/A</v></c></row>'
            '<row r="4"><c r="A4"><v>600000002</v></c><c r="B4" t="e"><v>#REF!</v></c></row>'
        )
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows})))
        self.assertIn('errors of Excel, such as #N/A: 2, in "telefono" and "saldo", rows 3 and 4', self.notes(out))
        self.assertIn("Rows: 3,", out)
        self.assertIn("2 of 3 rows", self.line(out, "telefono"))
        self.assertNotIn("#N/A", self.inspect(self.write("a.xlsx", workbook(ONE_SHEET)))[1])

    def test_every_warning_at_once_says_no_value(self):
        headers = ["movil", "telefono", "nombre", "Nombre", "nota", "nota", "saldo", "", "2pedido"]
        cells = ["600000001", "+34 600 00 00 02", "Zulema", "MuÃ±oz Quintanilla", "xq7391", "no tiene"]
        rows = text_rows(headers, cells, cells).replace('<row r="3">', '<row r="3" hidden="1">')
        for n in (2, 3):
            numbers = f'<c r="G{n}" s="{MONEY}"><v>8264.19</v></c><c r="H{n}"><v>8264.19</v></c></row>'
            before, row, after = rows.partition(f'<row r="{n}"')
            rows = before + row + after.replace("</row>", numbers, 1)
        code, out, err = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows})))
        self.assertEqual((code, err), (0, ""))
        for warning in (
            "which one is the customers'", "hidden", "accents", "in another way", "column 8 has values",
            '"nota" is the header', "the name of another column",
        ):
            self.assertIn(warning, self.notes(out))
        self.assert_no_secret(out)
        self.assertNotIn("8.264,19", out)
        self.assertNotIn("oz", out)

    def test_an_empty_column_needs_no_header(self):
        rows = text_rows(["", "telefono"], ["", "600000001"])
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": rows})))
        self.assertNotIn("To check first", out)
        self.assertIn("- column 1, with no header; 0 of 1", out)

    def test_names_that_a_message_cannot_tell_apart(self):
        headers = ["telefono", "Nombre", "nombre", "nombre 2", "importe", "importe (€)", "importe ($)", "NOMBRE"]
        path = self.write("a.csv", ";".join(headers) + "\n" + "600000001" + ";x" * 7 + "\n")
        _, out, _ = self.inspect(path)
        self.assertIn('"nombre"', self.notes(out))
        self.assertIn("{{.Nombre}}", self.notes(out))
        self.assertIn('--column "nombre=nombre_3"', self.notes(out))
        self.assertIn('--column "NOMBRE=NOMBRE_4"', self.notes(out))
        self.assertIn('--column "importe (€)=importe_2"', self.line(out, "importe (€)"))
        self.assertIn("--column 'importe ($)=importe_3'", self.line(out, "importe ($)"))

    def test_inspect_says_the_encoding_when_it_is_not_utf_8(self):
        text = "telefono;nombre\n600000001;Muñoz\n"
        for codec, expected in (("utf-8", None), ("cp1252", "Encoding: Windows-1252"), ("utf-16", "Encoding: UTF-16")):
            with self.subTest(codec):
                _, out, _ = self.inspect(self.write("a.csv", text.encode(codec)))
                if expected:
                    self.assertIn(expected, self.notes(out))
                else:
                    self.assertNotIn("Encoding", out)

    def test_inspect_says_that_the_accents_may_be_broken(self):
        names = ["Zulema Muñoz", "Núñez", "Eva", "Peña"]
        rows = "telefono;nombre;zona\n" + "".join(f"60000000{n};{name};León\n" for n, name in enumerate(names, 1))
        garbled = [[f"60000000{n}", name.encode("utf-8").decode("cp1252"), "LeÃ³n"] for n, name in enumerate(names, 1)]
        lost = [
            {"telefono": f"60000000{n}", "nombre": name.replace("ñ", "\uFFFD"), "zona": "Alcal\uFFFD"}
            for n, name in enumerate(names, 1)
        ]
        files = {
            "of a Mac": ("a.csv", rows.encode("mac_roman")),
            "of MS-DOS": ("a.csv", rows.encode("cp850")),
            "garbled before": ("a.xlsx", workbook({"Hoja1": text_rows(["telefono", "nombre", "zona"], *garbled)})),
            "lost before": ("a.json", json.dumps(lost)),
        }
        for name, (file, content) in files.items():
            with self.subTest(name):
                first = 1 if file.endswith(".json") else 2
                _, out, _ = self.inspect(self.write(file, content))
                self.assertIn('7 values, in "nombre" and "zona"', self.notes(out))
                self.assertIn(f"rows {first}, {first + 1}, {first + 2} and {first + 3}", self.notes(out))
                self.assertIn("accents", self.notes(out))
                self.assert_no_secret(out)
                self.assertNotIn("oz", out)

    def test_every_vowel_can_be_a_broken_accent(self):
        def garbled(name):
            """UTF-8 read as Windows-1252, where a few bytes have no character and stay as they are."""
            return "".join(bytes([byte]).decode("cp1252", "ignore") or chr(byte) for byte in name.encode("utf-8"))

        def notes(names):
            rows = [["telefono", "nombre"], *[["600000001", name] for name in names]]
            code, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": text_rows(*rows)})))
            self.assertEqual(code, 0)
            for name in names:
                self.assertNotIn(name, out)
            return self.notes(out)

        for name in (
            "García", "Raúl", "Adrián", "Inés", "León", "Peña", "Agüero", "Nàstic", "JOSÉ", "JESÚS", "GARCÍA", "Álvaro",
            "Úrsula",
        ):
            with self.subTest(name):
                self.assertIn('1 value, in "nombre", may have broken accents, in row 2', notes([garbled(name)]))
        # A hyphen that nobody sees is not one of the good ones, because it is half of a broken letter.
        self.assertIn("1 value", notes(["Garc\xadia"]))
        names = [garbled(name) for name in ("García Díaz", "Muñoz", "Díaz", "Jesús", "Martínez")]
        self.assertIn("5 values", notes([*names, "Zulema"]))
        self.assertIn("rows 2, 3, 4, 5 and 6: the person has to look at them", notes([*names, "Zulema"]))

    def test_a_header_that_changes_in_lower_case_ends(self):
        path = self.write("a.csv", "telefono;DİA;VİA\n600000001;x;y\n")
        _, out, _ = self.inspect(path)
        self.assertIn('--column "DİA=column_2"', out)
        self.assertIn('--column "VİA=column_3"', out)

    def test_these_accents_are_not_broken(self):
        values = [
            "Muñoz", "Col·legi", "O’Donnell", "D´Angelo", "Jean\u2010Luc", "Jean\u2011Luc", "Mun\u0303oz", "Mª José",
            "1º izq.", "12 € al mes", "«Casa»", "Ana\xa0María", "Gran\u202fVía", "Müller", "JOÃO", "Łódź", "adiós… 😀",
        ]
        rows = [["telefono", "nombre"], *[["600000001", value] for value in values]]
        _, out, _ = self.inspect(self.write("a.xlsx", workbook({"Hoja1": text_rows(*rows)})))
        self.assertNotIn("accents", out)

    def test_two_columns_named_as_a_phone_need_an_answer(self):
        rows = [["600000001", "600000009"], ["", "600000009"], ["600000003", "600000009"]]
        out, marked = self.phones(["movil_cliente", "movil_comercial"], *rows)
        self.assertIsNone(marked)
        self.assertIn('"movil_cliente" and "movil_comercial"', self.notes(out))
        self.assertIn("which one", self.notes(out))
        self.assertIn("2 of its 2 values are Spanish mobiles", self.line(out, "movil_cliente"))
        self.assertIn("3 of its 3 values are Spanish mobiles", self.line(out, "movil_comercial"))

    def test_an_order_number_is_not_the_phone(self):
        rows = [["700000001", "600000001"], ["700000002", ""], ["700000003", "600000003"]]
        out, marked = self.phones(["pedido", "telefono"], *rows)
        self.assertEqual(marked, "telefono")
        self.assertIn("3 of its 3 values are Spanish mobiles", self.line(out, "pedido"))
        self.assertIn('"pedido"', self.notes(out))
        # With few mobiles under the header of the phone, the order numbers are the only ones that look like it.
        out, marked = self.phones(["pedido", "telefono"], *rows, ["700000004", "910000001"], ["700000005", "910000002"])
        self.assertEqual(marked, "pedido")
        self.assertIn('"telefono"', self.notes(out))
        self.assertIn("the person has to say", self.notes(out))

    def test_a_column_of_mobiles_is_never_set_aside_in_silence(self):
        rows = [["Zulema", "600000001", "600000003"], ["Eva", "600000002", "600000003"]]
        for headers in (["nombre", "Tlf", "Móvil comercial"], ["nombre", "Telf.", "Teléfono tienda"]):
            with self.subTest(headers):
                out, marked = self.phones(headers, *rows)
                self.assertIsNone(marked)
                self.assertIn(f'"{headers[1]}" and "{headers[2]}"', self.notes(out))
        # A header that nobody can foresee: one is marked by its name, and the person is asked.
        out, marked = self.phones(["nombre", "contacto", "Móvil comercial"], *rows)
        self.assertEqual(marked, "Móvil comercial")
        self.assertIn('"contacto"', self.notes(out))
        self.assertIn("the person has to say which one is the customers'", self.notes(out))

    def test_the_header_says_which_of_two_is_the_phone(self):
        rows = [["600000001", "600000002"]]
        for header in (
            "tel", "Tel.", "TELÉFONO", "Móvil 1", "phone_number", "MobilePhone", "Teléfono celular", "Tlf", "Telf.",
            "tfno", "Tlfno.", "TFO", "Cel", "WhatsApp", "telefono_movil", "TelefonoMovil", "clienteMovil", "móvil1",
            "teléfonos", "Telephone", "celular", "mobile",
        ):
            with self.subTest(header):
                self.assertEqual(self.phones(["pedido", header], *rows)[1], header)
        for header in ("hotel", "contacto", "automóvil", "inmovilizado", "celda", "Televisión", "cartel"):
            with self.subTest(header):
                out, marked = self.phones(["pedido", header], *rows)
                self.assertIsNone(marked)
                self.assertIn(f'"pedido" and "{header}"', self.notes(out))

    def test_an_error_nobody_expected_says_no_value(self):
        path = self.write("a.csv", "telefono\n600000001\n")
        folder = Path(self.run_script("init", "enero", "--root", self.dir / "campaigns")[1].rstrip("\n"))
        with mock.patch.object(recipients, "read_table", side_effect=ValueError("Zulema\n600000001")):
            for options in (["inspect", path], ["build", path, "--phone", "telefono", "--out", folder]):
                code, out, err = self.run_here(*options)
                self.assertEqual((code, out), (1, ""))
                self.assertRegex(err, r"\Aerror: [^\n]*ValueError[^\n]* line [1-9][0-9]*\n\Z")
                self.assert_no_secret(err)


class InitTest(RecipientsTest):
    def init(self, name, root="toque-campaigns"):
        return self.run_script("init", name, "--root", self.dir / root)

    def test_init_keeps_the_data_out_of_git(self):
        def git(*args):
            identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
            result = subprocess.run(["git", *identity, *args], cwd=self.dir, capture_output=True, check=True)
            return result.stdout.decode("utf-8")

        git("init", "-q")
        self.write("seen.txt", "x")
        code, out, err = self.init("Rebajas")
        self.assertEqual((code, err), (0, ""))
        folder = Path(out.rstrip("\n"))
        self.assertTrue(folder.is_dir())
        (folder / "clientes.csv").write_text("x", encoding="utf-8")
        self.assertEqual(git("status", "--porcelain").splitlines(), ["?? seen.txt"])
        self.assertEqual((folder.parent / ".gitignore").read_bytes(), b"*\n")
        self.assert_only_the_owner_reads(folder)
        self.assert_only_the_owner_reads(folder.parent, ".gitignore")

    def test_the_name_of_the_folder(self):
        for name, expected in {
            "Rebajas de Enero ¡2027!": "rebajas-de-enero-2027",
            "  CAMPAÑA -- cañón_Úrsula ": "campana-canon-ursula",
            "50% dto.": "50-dto",
        }.items():
            with self.subTest(name):
                before = date.today()
                code, out, _ = self.init(name)
                self.assertEqual((code, len(out.splitlines())), (0, 1))
                folder = Path(out.rstrip("\n"))
                self.assertEqual(folder.parent, self.dir / "toque-campaigns")
                self.assertIn(folder.name, {f"{day:%Y-%m-%d}-{expected}" for day in (before, date.today())})

    def test_a_name_with_nothing_to_use_makes_nothing(self):
        for name in ("¡!", "", "日本"):
            with self.subTest(name):
                code, out, err = self.init(name)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("letters or digits", err)
                self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_campaign_that_is_there_is_not_taken_for_a_new_one(self):
        _, out, _ = self.init("Rebajas")
        code, again, err = self.init("¡rebajas!")
        self.assertEqual((code, again), (1, ""))
        self.assertIn(Path(out.rstrip("\n")).name, err)
        self.assertIn("already", err)

    def test_init_takes_no_folder_with_other_things(self):
        for name, files in {
            "a project": {"index.html": "x"},
            "a project with rules of its own": {".gitignore": "node_modules\n"},
            "rules that let a list in": {".gitignore": "*\n!*.csv\n"},
            "a rule that git does not read as everything": {".gitignore": " *\n"},
        }.items():
            with self.subTest(name):
                root = self.dir / name
                root.mkdir()
                for file, content in files.items():
                    (root / file).write_text(content, encoding="utf-8")
                code, out, err = self.init("rebajas", name)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("--root", err)
                self.assertEqual({path.name: path.read_text(encoding="utf-8") for path in root.iterdir()}, files)

    @unittest.skipIf(os.name == "nt", "a link needs permissions in Windows")
    def test_a_link_is_not_the_rules_of_git(self):
        (self.dir / "rules").write_bytes(b"*\n")
        root = self.dir / "campaigns"
        (root / "enero").mkdir(parents=True)
        (root / ".gitignore").symlink_to(self.dir / "rules")
        self.assertIn("--root", self.init("rebajas", "campaigns")[2])
        source = self.write("a.csv", "movil\n600000001\n")
        code, _, err = self.run_script("build", source, "--phone", "movil", "--out", root / "enero")
        self.assertEqual(code, 1)
        self.assertIn("init", err)

    def test_what_git_reads_as_everything(self):
        def git(*args):
            return subprocess.run(["git", *args], cwd=self.dir, capture_output=True).stdout.decode("utf-8")

        git("init", "-q")
        (self.dir / "enero").mkdir()
        (self.dir / "enero/recipients.csv").write_text("x", encoding="utf-8")
        for rules, everything in {
            b"*\n": True, b"*": True, b"*  \r\n": True, b"# data\n\n*\n!.gitignore\n": True,
            b" *\n": False, b"*\t\n": False, b"*\x0c\n": False, b"*\r\r\n": False, b"#*\n": False,
            b"\n": False, b"*\n!*/\n!recipients.csv\n": False,
        }.items():
            with self.subTest(rules):
                (self.dir / ".gitignore").write_bytes(rules)
                self.assertEqual("enero" not in git("status", "--porcelain"), everything)
                self.assertEqual(recipients._leaves_all_out(self.dir), everything)

    def test_init_takes_a_folder_that_git_leaves_out(self):
        (self.dir / "empty").mkdir()
        (self.dir / "ignored").mkdir()
        rules = "# customers' data\n*\n!.gitignore\n"
        (self.dir / "ignored/.gitignore").write_text(rules, encoding="utf-8")
        for root in ("empty", "ignored"):
            self.assertEqual(self.init("rebajas", root)[0], 0)
            self.assertEqual(self.init("otra", root)[0], 0)
        self.assertEqual((self.dir / "ignored/.gitignore").read_text(encoding="utf-8"), rules)


def files_in(folder):
    """The content of every file of a folder, by its path in it, and None for each folder."""
    return {
        path.relative_to(folder).as_posix(): None if path.is_dir() else path.read_bytes() for path in folder.rglob("*")
    }


class CampaignTest(RecipientsTest):
    """With the folder of a campaign, in `self.out`."""

    def setUp(self):
        super().setUp()
        self.out = self.dir / "campaigns/campaña de enero"
        self.out.mkdir(parents=True)
        (self.dir / "campaigns/.gitignore").write_bytes(b"*\n")

    def build(self, name, content, *options):
        """Run `build`, that has to go well, and return what it says."""
        code, out, err = self.run_script("build", self.write(name, content), "--out", self.out, *options)
        self.assertEqual((code, err), (0, ""))
        return out

    def refuses(self, *args):
        """The error of a command that must change nothing."""
        before = files_in(self.dir)
        code, out, err = self.run_script(*args)
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"\Aerror: [^\r\n]+\n\Z")
        self.assertEqual(files_in(self.dir), before)
        return err

    def refuses_to_build(self, name, content, *options):
        return self.fails_to_build(self.write(name, content), *options)

    def fails_to_build(self, source, *options):
        """The error of a `build` that has begun: it leaves nothing that can be sent, and touches nothing else."""
        before = files_in(self.out).keys() & {"message.txt"}
        code, out, err = self.run_script("build", source, "--out", self.out, *options)
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"\Aerror: [^\r\n]+\n\Z")
        self.assertEqual(files_in(self.out).keys(), before)
        return err

    def table(self, name="recipients.csv", folder=None):
        """The rows of a CSV of the campaign, the headers first."""
        text = ((folder or self.out) / name).read_bytes().decode("utf-8")
        return list(csv.reader(io.StringIO(text, newline=""), strict=True))


class BuildTest(CampaignTest):
    def test_build_writes_what_the_api_reads(self):
        text = (
            "nombre;Teléfono móvil;ciudad;importe (€);fecha entrega\r\n"
            'Muñoz;+34 600 00 00 01;Madrid;"12,50";15/01/2027\r\n'
            '"Ana ""la Rubia""";600000002;Sevilla;3;16/01/2027\r\n'
        )
        columns = ("--phone", "Teléfono móvil", "--column", "importe (€)=importe", "--column", "nombre",
                   "--column", "fecha entrega")
        out = self.build("clientes marzo.csv", text.encode("cp1252"), *columns)
        self.assertEqual(
            (self.out / "recipients.csv").read_bytes().decode("utf-8"),
            'phone,importe,nombre,fecha entrega\n600000001,"12,50",Muñoz,15/01/2027\n'
            '600000002,3,"Ana ""la Rubia""",16/01/2027\n',
        )
        self.assertEqual((self.out / "rejected.csv").read_bytes(), b"row,reason\n")
        for name in ("{{.Phone}}", "{{.Importe}}", "{{.Nombre}}", "{{.FechaEntrega}}"):
            self.assertIn(name, out)
        self.assertNotIn("ciudad", out)
        self.assertIn("Encoding: Windows-1252", out)

    def test_only_the_owner_reads_the_list(self):
        _, out, _ = self.run_script("init", "enero", "--root", self.dir / "campaigns")
        folder = Path(out.rstrip("\n"))
        self.run_script("build", self.write("a.csv", "tel\n600000001\n"), "--phone", "tel", "--out", folder)
        self.assert_only_the_owner_reads(folder, "recipients.csv", "rejected.csv")

    def test_build_refuses_a_second_phone_column(self):
        text = "movil;phone_number;Tel;PHONE\n600000001;600000002;600000003;600000004\n"
        for option in ("phone_number", "Tel=Phone", "PHONE", "Tel=phone-number", "movil=Phone Number"):
            with self.subTest(option):
                err = self.refuses_to_build("a.csv", text, "--phone", "movil", "--column", option)
                self.assertIn("for the phone", err)
                self.assertIn("=", err.split("--column")[1])
        self.build("a.csv", text, "--phone", "phone_number", "--column", "movil", "--column", "PHONE=otro")
        self.assertEqual(self.table(), [["phone", "movil", "otro"], ["600000002", "600000001", "600000004"]])

    def test_build_refuses_names_that_collide_or_cannot_be_used(self):
        text = "movil;fecha entrega;fecha_entrega;importe (€);nota;nota\n600000001;a;b;c;d;e\n"
        for options, advice in (
            (["fecha entrega", "fecha_entrega"], "{{.FechaEntrega}}"),
            (["fecha entrega", "importe (€)=Fecha-Entrega"], "{{.FechaEntrega}}"),
            (["fecha entrega", "fecha entrega"], "{{.FechaEntrega}}"),
            (["importe (€)"], '--column "importe (€)=importe"'),
            (["importe (€)=2 importe"], "no message can use"),
            (["importe (€)="], "no message can use"),
            (["nota"], '"nota" is the header of columns 5 and 6'),
            (["nota=otra"], '"nota" is the header of columns 5 and 6'),
            (["Nota"], '"fecha entrega"'),  # the ones that there are
            (["=nota"], 'no column ""'),
            ([""], 'no column ""'),
        ):
            with self.subTest(options):
                columns = [part for option in options for part in ("--column", option)]
                self.assertIn(advice, self.refuses_to_build("a.csv", text, "--phone", "movil", *columns))
        self.assertIn('no column "Movil"', self.refuses_to_build("a.csv", text, "--phone", "Movil"))
        self.assertIn("columns 5 and 6", self.refuses_to_build("a.csv", text, "--phone", "nota"))
        self.build("a.csv", text, "--phone", "movil", "--column", "fecha entrega", "--column", "fecha_entrega=otra")
        self.assertEqual(self.table()[0], ["phone", "fecha entrega", "otra"])

    def test_a_column_with_no_header_is_not_chosen_by_nothing(self):
        content = workbook({"Hoja1": text_rows(["movil", "nombre", ""], ["600000001", "Eva", "x"])})
        for option in ("", "=nota"):
            self.assertIn('no column ""', self.refuses_to_build("a.xlsx", content, "--phone", "movil",
                                                                "--column", option))

    def test_the_name_of_a_column_is_after_the_last_equals(self):
        text = "movil;a=b;a;total = 1\n600000001;x;y;z\n"
        columns = ("--phone", "movil", "--column", "a=b=uno", "--column", " a = dos ", "--column", "total  = 1=tres")
        self.build("a.csv", text, *columns)
        self.assertEqual(self.table(), [["phone", "uno", "dos", "tres"], ["600000001", "x", "y", "z"]])
        # `a=b` is a column, so it is not `a` with the name `b`.
        self.assertIn('"a=b"', self.refuses_to_build("a.csv", text, "--phone", "movil", "--column", "a=b"))

    def test_a_name_with_something_hidden_is_found(self):
        content = workbook({"Hoja 1": text_rows(["Tele\u0301fono  mo\u0301vil", "u\u0301ltima\ncompra"],
                                                ["600000001", "x"])})
        self.build("a.xlsx", content, "--phone", " Teléfono móvil", "--column", "última  compra", "--sheet", "Hoja  1")
        self.assertEqual(self.table()[0], ["phone", "última compra"])

    def test_build_rejects_and_counts(self):
        phones = ["600000001", "", "no tiene", "+34 600 00 00 01", "6,00E+08", "3.46E+10", "910000001", "0034600000001",
                  "600000002"]
        rows = "".join(f"{phone};Zulema\n" for phone in phones)
        out = self.build("a.csv", "movil;nombre\n" + rows, "--phone", "movil", "--column", "nombre")
        self.assertEqual([row[0] for row in self.table()], ["phone", *["600000001"] * 3, "600000002"])
        self.assertEqual(
            self.table("rejected.csv"),
            [["row", "reason"], ["3", "empty"], ["4", "not_a_spanish_mobile"], ["6", "rounded_by_a_spreadsheet"],
             ["7", "rounded_by_a_spreadsheet"], ["8", "not_a_spanish_mobile"]],
        )
        self.assertIn("4 accepted + 5 rejected + 0 skipped = 9 ", out)
        self.assertIn("empty: 1, row 3", out)
        self.assertIn("not_a_spanish_mobile: 2, rows 4 and 8", out)
        self.assertIn("rounded_by_a_spreadsheet: 2, rows 6 and 7", out)
        self.assertRegex(out, "2 of the accepted rows .* rows 5 and 9")  # the repeated ones
        self.assert_no_secret(out)

    def test_a_phone_that_is_an_error_of_excel_is_rejected(self):
        error = '<row r="{0}"><c r="A{0}" t="e"><v>#N/A</v></c></row>'
        content = workbook({"Hoja1": text_rows(["movil"], ["600000001"]) + error.format(3) + error.format(4)})
        out = self.build("a.xlsx", content, "--phone", "movil")
        self.assertIn("1 accepted + 2 rejected + 0 skipped = 3 ", out)
        self.assertEqual(self.table("rejected.csv"), [["row", "reason"], ["3", "empty"], ["4", "empty"]])
        text = "movil;nombre\n600000001;#N/D\n#N/D;Zulema\n"
        _, out, _ = self.run_script("inspect", self.write("a.csv", text))
        self.assertIn('errors of Excel, such as #N/A: 2, in "movil" and "nombre", rows 2 and 3', out)
        out = self.build("a.csv", text, "--phone", "movil", "--column", "nombre")
        self.assertEqual(self.table(), [["phone", "nombre"], ["600000001", ""]])
        self.assertIn("1 accepted + 1 rejected + 0 skipped = 2 ", out)
        self.assertIn("empty in 1 of the 1 accepted rows: row 2", out)

    def test_a_value_that_no_message_can_have_is_rejected(self):
        people = [
            {"movil": "600000001", "nota": "ñ" * 1600, "otra": ""},
            {"movil": "600000002", "nota": "x" * 1601, "otra": ""},
            {"movil": "600000003", "nota": "", "otra": "x" * 200_000},
            {"movil": "x" * 1601, "nota": "x" * 1601, "otra": ""},
        ]
        out = self.build("a.json", json.dumps(people), "--phone", "movil", "--column", "nota")
        self.assertEqual([row[0] for row in self.table()], ["phone", "600000001", "600000003"])
        self.assertEqual(
            self.table("rejected.csv"), [["row", "reason"], ["2", "value_too_long"], ["4", "not_a_spanish_mobile"]]
        )
        self.assertIn("value_too_long: 1, row 2", out)
        self.assertIn("2 accepted + 2 rejected + 0 skipped = 4 ", out)

    def test_a_header_that_starts_with_a_hyphen(self):
        text = "-movil;-nombre;-importe (€)\n600000001;Eva;3\n"
        path = self.write("a.csv", text)
        _, said, _ = self.run_script("inspect", path)
        self.assertIn('"--column=-nombre"', said)
        self.assertIn('"--column=-importe (€)=importe"', said)
        self.build("a.csv", text, "--phone=-movil", "--column=-nombre", "--column=-importe (€)=importe")
        self.assertEqual(self.table(), [["phone", "-nombre", "importe"], ["600000001", "Eva", "3"]])
        for options in (["--phone", "-movil"], ["--phone=-movil", "--column", "-nombre"]):
            code, out, err = self.run_script("build", path, "--out", self.out, *options)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("--column=-nombre", err)
        self.assertIn('"--column=-importe (€)=importe"',
                      self.refuses_to_build("a.csv", text, "--phone=-movil", "--column=-importe (€)"))

    def test_all_rejected_is_an_error(self):
        self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
        err = self.refuses_to_build("b.csv", "movil;nombre\n910000001;Eva\n;Ana\n", "--phone", "movil")
        self.assertIn("not_a_spanish_mobile: 1, row 2", err)
        self.assertIn("empty: 1, row 3", err)

    def test_no_earlier_list_stays_beside_a_build_that_failed(self):
        good = self.write("a.csv", "movil\n" + "600000001\n" * 9)
        (self.out / "message.txt").write_text("Hola", encoding="utf-8")
        for name, source, options in (
            ("a column that is not there", good, ["--phone", "tel"]),
            ("a file that is not there", self.dir / "nada.csv", ["--phone", "movil"]),
            ("a file that cannot be read", self.write("b.csv", 'movil\n"600000001\n'), ["--phone", "movil"]),
        ):
            with self.subTest(name):
                self.assertEqual(self.run_script("build", good, "--out", self.out, "--phone", "movil")[0], 0)
                self.assertEqual(self.run_script("split", self.out, "--max-bytes", 40)[0], 0)
                self.assertIn("part-3", files_in(self.out))
                self.fails_to_build(source, *options)

    def test_a_phone_that_a_spreadsheet_may_have_rounded_is_said(self):
        # A file with `6,12E+08` that was opened and saved as a workbook has a number, and so may a JSON.
        people = '[{"movil": 6.12e8}, {"movil": 34612000000}, {"movil": 612000001}]'
        out = self.build("a.json", people, "--phone", "movil")
        self.assertRegex(out, "2 of the accepted phones may have been rounded .* person has to look at rows 1 and 2")
        self.assertNotIn("rounded", self.build("a.json", '[{"movil": 612000001}]', "--phone", "movil"))

    def test_build_says_where_a_column_is_empty(self):
        rows = "".join(f"60000000{n};;Madrid;x\n" for n in range(9)) + (
            "600000009;\xa0;Madrid;x\n600000010;;;x\n600000011;Eva;Madrid;x\n910000001;;;x\n"
        )
        out = self.build("a.csv", "movil;nombre;ciudad;zona\n" + rows, "--phone", "movil",
                         "--column", "nombre", "--column", "ciudad=localidad", "--column", "zona")
        lines = {line.split('"')[1]: line for line in out.splitlines() if line.startswith('- "')}
        self.assertIn("empty in 11 of the 12 accepted rows: rows 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 1 more",
                      lines["nombre"])
        self.assertIn("empty in 1 of the 12 accepted rows: row 12", lines["ciudad"])
        self.assertIn("{{.Localidad}}", lines["ciudad"])
        self.assertIn("empty in none", lines["zona"])

    def test_build_and_the_hidden_rows(self):
        rows = text_rows(["movil"], ["600000001"], ["600000002"], ["910000001"], ["600000003"], ["910000002"])
        for n in (3, 4):
            rows = rows.replace(f'<row r="{n}">', f'<row r="{n}" hidden="1">')
        content = workbook({"Hoja1": rows})
        out = self.build("a.xlsx", content, "--phone", "movil")
        self.assertEqual(self.table(), [["phone"], ["600000001"], ["600000002"], ["600000003"]])
        self.assertIn("3 accepted + 2 rejected + 0 skipped = 5 ", out)
        self.assertIn("2 of the rows are hidden", out)
        self.assertIn("--skip-hidden", out)
        out = self.build("a.xlsx", content, "--phone", "movil", "--skip-hidden")
        self.assertEqual(self.table(), [["phone"], ["600000001"], ["600000003"]])
        self.assertEqual(self.table("rejected.csv"), [["row", "reason"], ["6", "not_a_spanish_mobile"]])
        self.assertIn("2 accepted + 1 rejected + 2 skipped = 5 ", out)
        self.assertNotIn("are hidden", out)
        everything = workbook({"Hoja1": text_rows(["movil"], ["600000001"]).replace(
            '<row r="2">', '<row r="2" hidden="1">')})
        self.assertIn("1 skipped", self.refuses_to_build("b.xlsx", everything, "--phone", "movil", "--skip-hidden"))

    def test_build_says_what_it_read_in_one_of_two_ways(self):
        rows = text_rows(["movil", "nombre", "saldo", "nota"], ["600000001", "MuÃ±oz"], ["600000002", "Eva"]) + (
            f'<row r="4"><c r="A4"><v>600000003</v></c><c r="C4" s="{MONEY}"><v>8264.19</v></c>'
            f'<c r="D4" s="{MONEY}"><v>8264.19</v></c></row>'
        )
        content = workbook({"Hoja1": rows, "Bajas": ONE_SHEET["Hoja1"]})
        out = self.build("a.xlsx", content, "--phone", "movil", "--column", "saldo=importe", "--column", "nombre")
        self.assertIn('Sheet: "Hoja1" (the others: "Bajas")', out)
        self.assertIn('1 value, in "nombre", may have broken accents, in row 2', out)
        self.assertIn('the sheet shows "saldo" in another way', out)
        self.assertNotIn('"nota"', out)  # nobody asked for it
        out = self.build("a.xlsx", content, "--phone", "movil")
        self.assertNotIn("accents", out)
        self.assertNotIn("in another way", out)

    def test_a_line_break_is_the_same_in_every_python(self):
        people = [{"movil": "600000001", "nota": "uno\r\ndos\rtres\ncuatro"}]
        self.build("a.json", json.dumps(people), "--phone", "movil", "--column", "nota")
        self.assertEqual(
            (self.out / "recipients.csv").read_bytes(), b'phone,nota\n600000001,"uno\ndos\ntres\ncuatro"\n'
        )

    def test_a_character_that_no_file_can_have_is_refused(self):
        for text in ("Zulema \ud83d", "Zulema\0"):
            people = [{"movil": "600000001", "nombre": "Eva"}, {"movil": "600000002", "nombre": text}]
            options = ("--phone", "movil", "--column", "nombre")
            err = self.refuses_to_build("a.json", json.dumps(people), *options)
            self.assertIn("row 2 ", err)
            self.assert_no_secret(err)
        self.build("a.json", json.dumps(people), "--phone", "movil")  # it is not in a column that is taken

    def test_build_again_replaces_the_list_whole(self):
        self.build("a.csv", "movil\n600000001\n600000002\nx\n", "--phone", "movil")
        out = self.build("b.csv", "tel;nombre\n600000003;Eva\n", "--phone", "tel", "--column", "nombre")
        self.assertEqual(self.table(), [["phone", "nombre"], ["600000003", "Eva"]])
        self.assertEqual(self.table("rejected.csv"), [["row", "reason"]])
        self.assertEqual(sorted(files_in(self.out)), ["recipients.csv", "rejected.csv"])
        self.assertNotIn("earlier split", out)
        (self.out / "part-1").mkdir()
        (self.out / "part-1/recipients.csv").write_text("phone\n600000001\n", encoding="utf-8")
        out = self.build("b.csv", "tel\n600000003\n", "--phone", "tel")
        self.assertIn("Removed: 1 folder of an earlier split", out)
        self.assertEqual(sorted(files_in(self.out)), ["recipients.csv", "rejected.csv"])

    def test_build_does_not_touch_a_campaign_that_was_sent(self):
        self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
        source = self.write("b.csv", "movil\n600000002\n")
        for sent in ("sent.txt", "part-2/sent.txt"):
            with self.subTest(sent):
                mark = self.out / sent
                mark.parent.mkdir(exist_ok=True)
                mark.write_text("2027-01-15T09:30:00Z sending\n", encoding="utf-8")
                self.assertIn("sent.txt", self.refuses("build", source, "--phone", "movil", "--out", self.out))
                mark.unlink()
        # The one of a test, in a folder of its own, is not the campaign's.
        (self.out / "test-1").mkdir()
        (self.out / "test-1/sent.txt").write_text("x", encoding="utf-8")
        self.build("b.csv", "movil\n600000002\n", "--phone", "movil")

    def test_a_closed_folder_is_no_reason_to_make_another_one(self):
        # A new folder has no sent.txt: the same people would get the message again, and nothing would stop it.
        source = self.write("a.csv", "movil\n600000001\n")
        (self.out / "sent.txt").write_text("2027-01-15T09:30:00Z sending\n", encoding="utf-8")
        for command in (("build", source, "--phone", "movil", "--out", self.out), ("split", self.out)):
            with self.subTest(command[0]):
                err = self.refuses(*command)
                self.assertIn("may have been sent", err)
                self.assertIn("Find out first how that send went", err)
                self.assertIn("A new campaign is for other people", err)
                self.assertNotIn("init", err)

    def test_a_campaign_is_open_when_all_its_sends_were_refused(self):
        source = self.write("a.csv", "movil\n600000001\n")
        build = ("build", source, "--phone", "movil", "--out", self.out)
        now = "2027-01-15T09:30:00Z"
        for steps, is_open in {
            ("sending", "failed"): True,
            ("sending", "failed", "sending", "failed"): True,
            ("sending",): False,
            ("sending", "sent sms-bulk-1"): False,
            ("sending", "not-confirmed"): False,
            ("sending", "failed", "sending"): False,
            ("sending", "sent sms-bulk-1", "sending", "failed"): False,
            ("sending", "sending", "failed"): False,
            ("failed",): False,
            ("sending", "failed", "failed"): False,
            ("sending", "failed", "something else"): False,
            ("sending", "failed", ""): False,
            (): False,
        }.items():
            for end in ("\n", "\r\n"):
                for place in ("sent.txt", "part-2/sent.txt"):
                    with self.subTest(steps, end=end, place=place):
                        mark = self.out / place
                        mark.parent.mkdir(exist_ok=True)
                        mark.write_bytes("".join(f"{now} {step}{end}" for step in steps).encode("ascii"))
                        if is_open:
                            self.assertEqual(self.run_here(*build)[0], 0)
                        else:
                            self.assertIn("sent.txt", self.refuses(*build))
                        mark.unlink(missing_ok=True)

    def test_build_does_not_replace_the_file_that_it_reads(self):
        for name in ("recipients.csv", "rejected.csv", "part-1/recipients.csv"):
            source = self.out / name
            source.parent.mkdir(exist_ok=True)
            source.write_text("movil\n600000001\n", encoding="utf-8")
            err = self.refuses("build", source, "--phone", "movil", "--out", self.out)
            self.assertIn(name.split("/")[-1], err)
            self.assertIn("another name", err)

    def test_a_failure_half_way_leaves_no_list(self):
        source = self.write("b.csv", "movil\n600000002\nx\n")
        replace = os.replace

        def no_space(descriptor, mode):
            os.close(descriptor)
            raise OSError(errno.ENOSPC, "No space left on device")

        def in_use(file, place):
            if place.name == "rejected.csv":
                raise PermissionError(errno.EACCES, "Permission denied", file, None, place)
            replace(file, place)

        for name, failing, reason in (
            ("fdopen", no_space, "No space left on device"), ("replace", in_use, "rejected.csv")
        ):
            with self.subTest(name):
                self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
                with mock.patch.object(recipients.os, name, failing):
                    code, out, err = self.run_here("build", source, "--phone", "movil", "--out", self.out)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(reason, err)
                self.assertNotIn("has a bug", err)
                self.assertEqual(files_in(self.out), {})

    def test_the_data_goes_only_where_git_leaves_it_out(self):
        source = self.write("a.csv", "movil\n600000001\n")
        project = self.dir / "project"
        (project / "src").mkdir(parents=True)
        (project / ".gitignore").write_bytes(b"node_modules\n")
        for folder in (project, project / "src", self.dir / "campaigns"):  # the last one is not a campaign's
            with self.subTest(folder.name):
                (folder / "recipients.csv").write_bytes(b"phone\n600000001\n")
                self.assertIn("init", self.refuses("build", source, "--phone", "movil", "--out", folder))
                self.assertIn("init", self.refuses("split", folder))
        (project / ".git").mkdir()
        (self.dir / ".gitignore").write_bytes(b"*\n")  # git does not read the one above a repository
        self.assertIn("init", self.refuses("build", source, "--phone", "movil", "--out", project / "src"))
        (self.out / "test-1").mkdir()
        for folder in (self.out, self.out / "test-1"):
            self.assertEqual(self.run_script("build", source, "--phone", "movil", "--out", folder)[0], 0)
        (self.out / ".git").mkdir()
        self.assertIn("init", self.refuses("build", source, "--phone", "movil", "--out", self.out))

    def test_build_notes_the_file_that_the_list_came_from(self):
        notes = self.dir / "campaigns/.sources"
        first = self.write("clientes de María.csv", "movil\n600000001\n")
        self.assertFalse(notes.exists())
        for source in (first, first, self.dir / "campaigns/.." / first.name):
            self.assertEqual(self.run_script("build", source, "--phone", "movil", "--out", self.out)[0], 0)
            self.assertEqual(notes.read_bytes().decode("utf-8"), f"{first}\n")
        self.build("b.csv", "movil\n600000002\n", "--phone", "movil")
        self.assertEqual(notes.read_bytes().decode("utf-8"), f"{first}\n{self.dir / 'b.csv'}\n")

    def test_a_relative_path_is_noted_whole(self):
        self.write("a.csv", "movil\n600000001\n")
        command = [sys.executable, "-I", str(SCRIPT), "build", "a.csv", "--phone", "movil", "--out", str(self.out)]
        subprocess.run(command, cwd=self.dir, capture_output=True, check=True, timeout=60)
        noted = (self.dir / "campaigns/.sources").read_bytes().decode("utf-8").rstrip("\n")
        self.assertTrue(os.path.isabs(noted))
        self.assertTrue(os.path.samefile(noted, self.dir / "a.csv"))

    def test_what_is_not_noted(self):
        notes = self.dir / "campaigns/.sources"
        (self.out / "source.csv").write_text("movil\n600000001\n", encoding="utf-8")
        self.assertEqual(self.run_here("build", self.out / "source.csv", "--phone", "movil", "--out", self.out)[0], 0)
        self.assertFalse(notes.exists())  # what is in the folder of the campaigns is locked by its place
        (self.out / "source.csv").unlink()
        self.refuses_to_build("a.csv", "movil\n600000001\n", "--phone", "telefono")
        self.assertFalse(notes.exists())  # no list came from it

    @unittest.skipIf(os.name == "nt", "Windows has no such names")
    def test_an_odd_path_breaks_nothing(self):
        notes = self.dir / "campaigns/.sources"
        for name, noted in (('the "good" one\'s.csv', True), ("a\nb.csv", False), ("a\rb.csv", False)):
            with self.subTest(name):
                self.build(name, "movil\n600000001\n", "--phone", "movil")
                text = notes.read_bytes().decode("utf-8")
                self.assertEqual(f"{self.dir / name}\n" in text, noted)
                self.assertEqual(text.count("\n"), 1)

    @unittest.skipUnless(sys.platform == "linux", "a name that is not text")
    def test_a_name_in_another_encoding_is_noted_as_it_is(self):
        source = os.path.join(os.fsencode(self.dir), b"clientes a\xf1o.csv")
        with open(source, "wb") as file:
            file.write(b"movil\n600000001\n")
        self.assertEqual(self.run_script("build", os.fsdecode(source), "--phone", "movil", "--out", self.out)[0], 0)
        self.assertEqual((self.dir / "campaigns/.sources").read_bytes(), source + b"\n")

    def test_a_note_that_cannot_be_written_stops_no_build(self):
        notes = self.dir / "campaigns/.sources"
        notes.mkdir()
        self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
        self.assertEqual(self.table(), [["phone"], ["600000001"]])
        notes.rmdir()
        with mock.patch.object(recipients.os, "open", side_effect=PermissionError(errno.EACCES, "Permission denied")):
            with mock.patch.object(recipients, "_write_files"):
                source = self.write("b.csv", "movil\n600000002\n")
                code, _, err = self.run_here("build", source, "--phone", "movil", "--out", self.out)
        self.assertEqual((code, err), (0, ""))

    def test_the_note_is_the_last_thing_and_at_the_end(self):
        notes = self.dir / "campaigns/.sources"
        notes.write_bytes(b"/home/me/old.csv")  # somebody corrected it, and left no line end
        self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
        self.assertEqual(notes.read_bytes().decode("utf-8"), f"/home/me/old.csv\n{self.dir / 'a.csv'}\n")
        before = notes.read_bytes()
        source = self.write("b.csv", "movil\n600000002\n")
        with mock.patch.object(recipients, "_write_files", side_effect=OSError(errno.ENOSPC, "No space left")):
            self.assertEqual(self.run_here("build", source, "--phone", "movil", "--out", self.out)[0], 1)
        self.assertEqual(notes.read_bytes(), before)

    @unittest.skipIf(os.name == "nt", "a link needs permissions in Windows")
    def test_a_note_that_is_a_link_is_not_followed(self):
        other = self.write("other.txt", "keep\n")
        (self.dir / "campaigns/.sources").symlink_to(other)
        self.build("a.csv", "movil\n600000001\n", "--phone", "movil")
        self.assertEqual(other.read_text(encoding="utf-8"), "keep\n")

    def test_build_makes_no_folder(self):
        # With an error in its path, the data would be out of the folder that git leaves out.
        source = self.write("a.csv", "movil\n600000001\n")
        err = self.refuses("build", source, "--phone", "movil", "--out", self.dir / "2027-01-15-enero")
        self.assertIn("no folder", err)
        self.assertFalse((self.dir / "2027-01-15-enero").exists())
        self.assertIn("no folder", self.refuses("build", source, "--phone", "movil", "--out", source))


class SplitTest(CampaignTest):
    MESSAGE = "Hola {{.Nombre}},\r\nte esperamos en la tienda.\n".encode("utf-8")

    def list_of(self, rows, longest=0):
        """Build a list with this many rows. A name has a line break, and up to `longest` characters more."""
        (self.out / "message.txt").write_bytes(self.MESSAGE)
        people = [{"movil": str(600000001 + n), "nombre": f'Zulema {n}\n"{"x" * (n * 7 % (longest + 1))}", ñ'}
                  for n in range(rows)]
        self.build("a.json", json.dumps(people), "--phone", "movil", "--column", "nombre")

    def split(self, *options):
        code, out, err = self.run_script("split", self.out, *options)
        self.assertEqual((code, err), (0, ""))
        return out

    def refuses_to_split(self, *options):
        return self.refuses("split", self.out, *options)

    def parts(self):
        """The parts in the order that they are sent."""
        folders = [path for path in self.out.iterdir() if path.name.startswith("part-")]
        return sorted(folders, key=lambda path: int(path.name.split("-")[1]))

    def test_split_loses_and_repeats_nobody(self):
        self.list_of(20_000, longest=60)
        whole = self.table()
        out = self.split()
        parts = self.parts()
        self.assertEqual([part.name for part in parts], [f"part-{n}" for n in range(1, len(parts) + 1)])
        size = (self.out / "recipients.csv").stat().st_size
        self.assertEqual(len(parts), size // 204_800 + 1)
        rows = []
        for part in parts:
            self.assertEqual(sorted(files_in(part)), ["message.txt", "recipients.csv"])
            self.assertLessEqual((part / "recipients.csv").stat().st_size, 204_800)
            self.assertEqual((part / "message.txt").read_bytes(), self.MESSAGE)
            header, *people = self.table(folder=part)
            self.assertEqual(header, ["phone", "nombre"])
            self.assertIn(f"- {part.name}: {len(people)} rows", out)
            rows += people
            self.assert_only_the_owner_reads(part, "recipients.csv", "message.txt")
        self.assertEqual(rows, whole[1:])
        self.assertEqual(len(rows), 20_000)
        self.assertIn("= 20000 ", out)
        self.assertEqual(self.table(), whole)

    def test_a_part_is_as_big_as_it_can_be(self):
        self.list_of(3)
        header, *rows = [recipients._csv_bytes([row]) for row in self.table()]
        two = len(header) + len(rows[0]) + len(rows[1])
        self.split("--max-bytes", two)
        self.assertEqual([len(self.table(folder=part)) - 1 for part in self.parts()], [2, 1])
        self.split("--max-bytes", two - 1)
        self.assertEqual([len(self.table(folder=part)) - 1 for part in self.parts()], [1, 1, 1])

    def test_a_list_that_fits_in_one_is_not_split(self):
        self.list_of(3)
        size = (self.out / "recipients.csv").stat().st_size
        before = files_in(self.out)
        self.assertIn("nothing to split", self.split("--max-bytes", size))
        self.assertEqual(files_in(self.out), before)
        self.split("--max-bytes", size - 1)
        self.assertEqual(len(self.parts()), 2)

    def test_split_again_leaves_no_part_of_the_earlier_list(self):
        self.list_of(100)
        self.split("--max-bytes", 200)
        many = len(self.parts())
        self.assertGreater(many, 10)
        out = self.split("--max-bytes", 300)
        self.assertIn(f"Removed: {many} folders of an earlier split", out)
        self.assertLess(len(self.parts()), many)
        self.assertEqual([row for part in self.parts() for row in self.table(folder=part)[1:]], self.table()[1:])
        out = self.split()
        self.assertIn("nothing to split", out)
        self.assertIn("of an earlier split", out)
        self.assertEqual(self.parts(), [])

    def test_split_does_not_touch_a_campaign_that_was_sent(self):
        self.list_of(10)
        self.split("--max-bytes", 200)
        for sent in ("part-2/sent.txt", "sent.txt"):
            with self.subTest(sent):
                (self.out / sent).write_text("x", encoding="utf-8")
                self.assertIn("sent.txt", self.refuses_to_split("--max-bytes", 200))
                self.assertIn("sent.txt", self.refuses_to_split())
                (self.out / sent).unlink()

    def test_parts_whose_sends_were_all_refused_are_replaced(self):
        self.list_of(10)
        self.split("--max-bytes", 200)
        for place in (self.out, self.out / "part-1"):
            (place / "sent.txt").write_bytes(b"2027-01-15T09:30:00Z sending\n2027-01-15T09:30:01Z failed")
        self.split("--max-bytes", 200)
        self.assertEqual(sorted(files_in(self.out / "part-1")), ["message.txt", "recipients.csv"])
        self.assertIn("sent.txt", files_in(self.out))

    def test_only_what_a_split_makes_is_removed(self):
        for name in ("part-1/notas.txt", "part-old/recipients.csv", "part-0/recipients.csv", "part-1"):
            with self.subTest(name):
                self.list_of(10)
                self.split("--max-bytes", 200)
                if name == "part-1":
                    for file in (self.out / name).iterdir():
                        file.unlink()
                    (self.out / name).rmdir()
                path = self.out / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("x", encoding="utf-8")
                refused = f'{path.relative_to(self.out).parts[0]}" is not as a split leaves it'
                for options in ((), ("--max-bytes", 200)):
                    self.assertIn(refused, self.refuses_to_split(*options))
                parts = {file for file in files_in(self.out) if file.startswith("part-")}
                code, _, err = self.run_script("build", self.dir / "a.json", "--phone", "movil", "--out", self.out)
                self.assertEqual(code, 1)
                self.assertIn(refused, err)
                self.assertEqual(files_in(self.out).keys(), parts | {"message.txt"})
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()

    def test_what_a_system_leaves_in_a_part_goes_with_it(self):
        names = (".DS_Store", "._recipients.csv", "Thumbs.db", "desktop.ini", "~$recipients.csv")
        for again in (("split", self.out, "--max-bytes", 200), ("build", self.dir / "a.json", "--phone", "movil",
                                                               "--out", self.out)):  # fmt: skip
            with self.subTest(again[0]):
                self.list_of(10)
                self.split("--max-bytes", 200)
                for name in names:
                    (self.out / "part-1" / name).write_bytes(b"x")
                code, out, err = self.run_script(*again)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Removed: ", out)
                self.assertEqual([file for file in files_in(self.out) if file.endswith(names)], [])
        # The lock of a send that was cut is not one of them.
        self.list_of(10)
        self.split("--max-bytes", 200)
        (self.out / "part-1/.lock").mkdir()
        self.assertIn("not as a split leaves it", self.refuses_to_split("--max-bytes", 200))

    @unittest.skipIf(os.name == "nt", "a link needs permissions in Windows")
    def test_split_removes_nothing_through_a_link(self):
        self.list_of(10)
        other = self.dir / "other"
        other.mkdir()
        (other / "recipients.csv").write_text("x", encoding="utf-8")
        (self.out / "part-1").symlink_to(other)
        self.assertIn("part-1", self.refuses_to_split("--max-bytes", 200))
        self.assertTrue((other / "recipients.csv").exists())

    def test_split_refuses_what_it_cannot_cut(self):
        self.list_of(10)
        self.split("--max-bytes", 200)
        self.assertIn("204800", self.refuses_to_split("--max-bytes", 204_801))
        err = self.refuses_to_split("--max-bytes", 30)
        self.assertIn("row 1 of recipients.csv", err)
        self.assert_no_secret(err)
        (self.out / "message.txt").unlink()
        self.assertIn('"message.txt"', self.refuses_to_split("--max-bytes", 200))
        self.list_of(1)
        for name, content in {
            "saved by a Spanish Excel": "phone;nombre\n600000001;Zulema\n600000002;Eva\n".encode("cp1252"),
            "in another encoding": "phone,nombre\n600000001,Muñoz Zulema\n".encode("cp1252"),
            "with a BOM": "phone,nombre\n600000001,Zulema\n".encode("utf-8-sig"),
            "another list": b"nombre,phone\nZulema,600000001\n",
            "a row with less": b"phone,nombre\n600000001,Zulema\n600000002\n",
            "a quote that is not closed": b'phone,nombre\n600000001,"Zulema\n600000002,Eva\n',
            "no rows": b"phone,nombre_y_apellidos_de_la_persona\n",
            "a line with nothing": b"\nphone,nombre\n600000001,Zulema\n",
        }.items():
            with self.subTest(name):
                (self.out / "recipients.csv").write_bytes(content)
                err = self.refuses_to_split("--max-bytes", len(content) - 1)
                self.assertIn("run build again", err)
                self.assert_no_secret(err)
        (self.out / "recipients.csv").unlink()
        self.assertIn('"recipients.csv"', self.refuses_to_split())
        self.assertIn("no folder", self.refuses("split", self.dir / "nada"))

    def test_a_failure_half_way_leaves_no_part(self):
        self.list_of(10)
        before = files_in(self.out)
        replace, rename = os.replace, os.rename

        def no_space(file, place):
            if place.parent.name == "part-2" and place.name == "message.txt":
                raise OSError(errno.ENOSPC, "No space left on device", file, None, place)
            replace(file, place)

        def not_there(place, target):
            if target == self.out / "part-2":
                raise OSError(errno.EACCES, "Permission denied", place, None, target)
            rename(place, target)

        for name, failing in (("replace", no_space), ("rename", not_there)):
            with self.subTest(name):
                self.split("--max-bytes", 200)
                with mock.patch.object(recipients.os, name, failing):
                    code, out, err = self.run_here("split", self.out, "--max-bytes", 200)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("part-2", err)
                self.assertNotIn("has a bug", err)
                self.assertEqual(files_in(self.out), before)

    def test_the_earlier_parts_are_all_taken_away_or_none(self):
        self.list_of(100)
        self.split("--max-bytes", 200)
        before = files_in(self.out)
        rename = os.rename

        def in_use(place, target):
            if place == self.out / "part-10":
                raise PermissionError(errno.EACCES, "Permission denied", place, None, target)
            rename(place, target)

        with mock.patch.object(recipients.os, "rename", in_use):
            for command in (
                ["split", self.out], ["split", self.out, "--max-bytes", 200],
                ["build", self.dir / "a.json", "--phone", "movil", "--out", self.out],
            ):
                with self.subTest(command[0]):
                    code, out, err = self.run_here(*command)
                    self.assertEqual((code, out), (1, ""))
                    self.assertRegex(err, "part-10.* no part has been taken away")
                    if command[0] == "build":
                        del before["recipients.csv"], before["rejected.csv"]
                    self.assertEqual(files_in(self.out), before)

    def test_a_second_run_waits_for_nobody(self):
        self.list_of(10)
        self.split("--max-bytes", 200)
        lock = self.out / ".lock"
        lock.mkdir()
        for command in (["split", self.out], ["build", self.dir / "a.json", "--phone", "movil", "--out", self.out]):
            err = self.refuses(*command)
            self.assertIn(str(lock), err)
            self.assertIn("another build, split or send", err)
            self.assertIn("delete", err)
        lock.rmdir()
        self.split()

    def test_two_runs_at_once(self):
        self.list_of(40)
        build = ["build", self.dir / "a.json", "--phone", "movil", "--column", "nombre", "--out", self.out]
        split = ["split", self.out, "--max-bytes", 200]
        others = []

        def with_others(step):
            def wrapped(*args):
                others.extend(self.run_script(*command) for command in (build, split))
                return step(*args)
            return wrapped

        for command, steps in (
            (split, ["_remove_parts", "_write_parts", "_move_all", "_read_list"]),
            (build, ["_remove_parts", "read_table", "_write_files"]),
        ):
            for name in steps:
                with self.subTest(f"{command[0]}, at {name}"):
                    others.clear()
                    with mock.patch.object(recipients, name, with_others(getattr(recipients, name))):
                        code, _, err = self.run_here(*command)
                    self.assertEqual((code, err), (0, ""))
                    self.assertGreater(len(others), 0)
                    for other_code, out, other_err in others:
                        self.assertEqual((other_code, out), (1, ""))
                        self.assertIn(".lock", other_err)
                    self.assertNotIn(".lock", files_in(self.out))
                    rows = [row for part in self.parts() for row in self.table(folder=part)[1:]]
                    self.assertEqual(rows, self.table()[1:] if command is split else [])

    def test_the_lock_goes_away_after_any_error(self):
        self.list_of(10)
        with mock.patch.object(recipients, "_cut", side_effect=ValueError("Zulema")):
            code, _, err = self.run_here("split", self.out, "--max-bytes", 200)
        self.assertEqual(code, 1)
        self.assertIn("has a bug", err)
        self.assert_no_secret(err)
        self.assertNotIn(".lock", files_in(self.out))

    def test_split_counts_the_rows_that_are_there(self):
        self.list_of(40)
        before = files_in(self.out)
        move_all = recipients._move_all

        def lose_a_row(part):
            header, _, *rows = self.table(folder=part)
            (part / "recipients.csv").write_bytes(recipients._csv_bytes([header, *rows]))

        def lose_the_list(part):
            (part / "recipients.csv").unlink()

        def lose_the_part(part):
            for file in part.iterdir():
                file.unlink()
            part.rmdir()

        for lose in (lose_a_row, lose_the_list, lose_the_part):
            def move_and_lose(places, folder):
                move_all(places, folder)
                if folder == self.out:
                    lose(folder / "part-2")

            with self.subTest(lose.__name__), mock.patch.object(recipients, "_move_all", move_and_lose):
                code, out, err = self.run_here("split", self.out, "--max-bytes", 200)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("run split again", err)
                self.assert_no_secret(err)
                self.assertEqual(files_in(self.out), before)


class NoValueTest(CampaignTest):
    def test_no_command_prints_a_value(self):
        columns = ("--phone", "Teléfono móvil", "--column", "nombre", "--column", "importe (€)=importe",
                   "--column", "vacía")
        (self.out / "message.txt").write_text("Hola {{.Nombre}}", encoding="utf-8")
        for name, content in {
            "a.csv": delimited(";").encode("cp1252"),
            "a.tsv": delimited("\t").encode("utf-16"),
            "a.xlsx": workbook({"Hoja1": text_rows(HEADERS, *ROWS), "Bajas": ""}),
        }.items():
            with self.subTest(name):
                out = self.build(name, content, *columns)
                self.assertIn("3 accepted + 1 rejected", out)
                self.assert_no_secret(out, (self.out / "rejected.csv").read_bytes().decode("utf-8"))
                self.assertIn("quintanilla", (self.out / "recipients.csv").read_text(encoding="utf-8").lower())
                code, out, err = self.run_script("split", self.out, "--max-bytes", 80)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("part-2", out)
                self.assert_no_secret(out)
                for options in (["--phone", "nombre"], ["--phone", "nota"], [*columns, "--column", "nota"]):
                    self.assert_no_secret(self.refuses_to_build(name, content, *options))
                self.assert_no_secret(self.refuses("split", self.out, "--max-bytes", 40))

    def test_no_command_prints_a_value_of_a_file_it_refuses(self):
        for name, (file, content, _) in REFUSED.items():
            with self.subTest(name):
                self.assert_no_secret(self.refuses_to_build(file, content, "--phone", "telefono"))


if __name__ == "__main__":
    unittest.main()
