"""Regenerate the .xlsx fixtures of the spreadsheet editor tests.

Run from this folder:  uv run --with openpyxl python generate_fixtures.py

The files are written by openpyxl on purpose: the editor reads and writes with
ExcelJS, so a fixture ExcelJS wrote itself would only prove it agrees with itself.

One file here is NOT written by this script: saved-by-editor.xlsx is invoice.xlsx after the
workbook editor in the running app changed B6 and saved it (ExcelJS output). The backend's
indexer test reads it; regenerate it by doing the same in the app.
"""
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

HERE = Path(__file__).parent
YELLOW = PatternFill("solid", fgColor="FFFF00")
GREY = PatternFill("solid", fgColor="D9D9D9")
BLUE = PatternFill("solid", fgColor="BDD7EE")
THIN = Side(style="thin", color="808080")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def invoice() -> None:
    """Three chained tables: settings -> line items -> invoice."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Invoice"

    def put(ref, value, fill=None, bold=False, fmt=None):
        c = ws[ref]
        c.value = value
        c.font = Font(name="Arial", size=10, bold=bold)
        c.border = BOX
        if fill:
            c.fill = fill
        if fmt:
            c.number_format = fmt

    ws["A1"].value = "Sample invoice"
    ws["A1"].font = Font(name="Arial", size=12, bold=True)
    put("A5", "Setting", bold=True)
    put("B5", "Value", bold=True)
    put("A6", "USD/NIS rate")
    put("B6", 3.0, YELLOW, fmt="0.0000")
    put("A7", "VAT")
    put("B7", 0.18, YELLOW, fmt="0%")
    for col, head in zip("ABCD", ["Line item", "Currency", "Amount", "VAT included (Yes/No)"]):
        put(f"{col}10", head, bold=True)
    for i, (name, cur, amount, vat) in enumerate([("Development", "USD", 48000, "Yes"), ("Tokens", "NIS", 16000, "Yes")]):
        r = 11 + i
        put(f"A{r}", name, YELLOW)
        put(f"B{r}", cur, YELLOW)
        put(f"C{r}", amount, YELLOW, fmt="#,##0.00")
        put(f"D{r}", vat, YELLOW)
    currency = DataValidation(type="list", formula1='"USD,NIS"')
    yes_no = DataValidation(type="list", formula1='"Yes,No"')
    ws.add_data_validation(currency)
    ws.add_data_validation(yes_no)
    currency.add("B11:B12")
    yes_no.add("D11:D12")
    for col, head in zip("ABCDE", ["Line item", "Currency", "Pre VAT (original)", "Pre VAT (NIS)", "Inc VAT (NIS)"]):
        put(f"{col}15", head, bold=True)
    for i in range(2):
        s, r = 11 + i, 16 + i
        put(f"A{r}", f"=A{s}", GREY)
        put(f"B{r}", f"=B{s}", GREY)
        put(f"C{r}", f'=IF(D{s}="Yes",C{s}/(1+$B$7),C{s})', BLUE, fmt="#,##0.00")
        put(f"D{r}", f'=IF(B{r}="USD",C{r}*$B$6,C{r})', BLUE, fmt="#,##0.00")
        put(f"E{r}", f"=D{r}*(1+$B$7)", BLUE, fmt="#,##0.00")
    put("A18", "Total", bold=True)
    put("D18", "=SUM(D16:D17)", BLUE, bold=True, fmt="#,##0.00")
    put("E18", "=SUM(E16:E17)", BLUE, bold=True, fmt="#,##0.00")
    for col, width in zip("ABCDE", [28, 24, 32, 22, 22]):
        ws.column_dimensions[col].width = width
    wb.save(HERE / "invoice.xlsx")


def styles() -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Styles"
    ws["A1"].value = "Bold red"
    ws["A1"].font = Font(name="Arial", size=14, bold=True, italic=True, color="FF0000")
    ws["B1"].value = "Underlined"
    ws["B1"].font = Font(underline="single", strike=True)
    ws["A2"].value = "Centered"
    ws["A2"].alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
    ws["A3"].value = "Boxed"
    ws["A3"].border = Border(left=Side(style="medium", color="0000FF"), bottom=Side(style="double", color="000000"))
    ws["A4"].value = 1234.5
    ws["A4"].number_format = "#,##0.00"
    ws["A5"].value = date(2026, 12, 17)
    ws["A5"].number_format = "yyyy-mm-dd"
    ws["A6"].value = True
    ws["A7"].value = "Merged title"
    ws.merge_cells("A7:C7")
    ws["A8"].value = "Themed"
    ws["A8"].fill = PatternFill("solid", fgColor="00B050")
    ws.column_dimensions["A"].width = 30
    ws.row_dimensions[2].height = 45
    ws.freeze_panes = "B2"
    wb.save(HERE / "styles.xlsx")


def multi_sheet() -> None:
    wb = Workbook()
    data = wb.active
    data.title = "Data"
    for i, v in enumerate([10, 20, 30], start=1):
        data[f"A{i}"].value = v
    summary = wb.create_sheet("Summary Sheet")
    summary["A1"].value = "=SUM(Data!A1:A3)"
    summary["A2"].value = "=Data!A1*2"
    wb.save(HERE / "multi-sheet.xlsx")


def with_chart() -> None:
    """A part ExcelJS drops on write: the editor must open this read-only."""
    wb = Workbook()
    ws = wb.active
    for i, v in enumerate([3, 5, 8], start=1):
        ws[f"A{i}"].value = v
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=1, min_row=1, max_row=3))
    ws.add_chart(chart, "C1")
    wb.save(HERE / "with-chart.xlsx")


def extras() -> None:
    """Features the editor does not model; a save must carry them over."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Extras"
    ws["A1"].value = 5
    ws["A2"].value = 50
    ws.conditional_formatting.add("A1:A2", CellIsRule(operator="greaterThan", formula=["10"], fill=YELLOW))
    choice = DataValidation(type="list", formula1='"Red,Green"')
    ws.add_data_validation(choice)
    choice.add("B1")
    ws["B1"].value = "Red"
    wb.defined_names["Threshold"] = DefinedName("Threshold", attr_text="Extras!$A$2")
    ws["C1"].value = "=Threshold*2"
    wb.save(HERE / "extras.xlsx")


def with_comment() -> None:
    """openpyxl writes the comment under a part name ExcelJS cannot resolve: opens read-only."""
    wb = Workbook()
    ws = wb.active
    ws["A1"].value = 5
    ws["A1"].fill = YELLOW
    ws["A1"].comment = Comment("Check this number", "Reviewer")
    wb.save(HERE / "with-comment.xlsx")


if __name__ == "__main__":
    invoice()
    styles()
    multi_sheet()
    with_chart()
    extras()
    with_comment()
    print("wrote", sorted(p.name for p in HERE.glob("*.xlsx")))
