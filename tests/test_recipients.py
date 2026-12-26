import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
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
        """Run the script as a user does, from another folder."""
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT), "inspect", str(path), *options], cwd=elsewhere, capture_output=True,
                timeout=60,
            )
        return result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")

    def assert_no_secret(self, *outputs):
        for output in outputs:
            for secret in SECRETS:
                self.assertNotIn(secret.lower(), output.lower())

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
                self.assertRegex(err, r"\Aerror: [^\r\n]+\r?\n\Z")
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
        self.assertIn("rows 2, 3, 4, 5 and 6:", notes([*names, "Zulema"]))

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
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(recipients, "read_table", side_effect=ValueError("Zulema\n600000001")):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = recipients.main(["inspect", str(path)])
        self.assertEqual((code, out.getvalue()), (1, ""))
        self.assertRegex(err.getvalue(), r"\Aerror: [^\n]*ValueError[^\n]* line [1-9][0-9]*\n\Z")
        self.assert_no_secret(err.getvalue())


if __name__ == "__main__":
    unittest.main()
