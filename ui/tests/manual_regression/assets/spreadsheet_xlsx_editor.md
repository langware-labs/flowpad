test 1: A workbook saved by the editor opens cleanly in Microsoft Excel
(manual only — the automated counterpart is tests/playwright/spreadsheet-xlsx.spec.ts, which
cannot drive Excel itself)
- [setup] copy ui/tests/fixtures/xlsx/invoice.xlsx into a project folder
- [browser] open the file in Flowpad; validate yellow input cells, grey and blue computed cells, borders, and that the Total row shows numbers
- [browser] change B6 (USD/NIS rate) to 3.5; validate the unsaved marker appears and row 16 and the totals change
- [browser] press Save; validate the unsaved marker clears and no "Save failed" text appears
- [desktop] open the same file in Microsoft Excel
- [desktop] validate Excel shows NO "We found a problem with some content… recover?" prompt
- [desktop] validate B6 is 3.5000 on yellow, C16:E17 are blue with formulas (not typed numbers), E18 is 184,000.00
- [desktop] validate B11 still offers the USD / NIS dropdown and D11 the Yes / No dropdown
- [desktop] change B6 in Excel to 3 and save; validate Flowpad reloads the grid with the new totals (no unsaved marker)

test 2: A workbook the editor cannot save safely stays untouched
- [setup] copy ui/tests/fixtures/xlsx/with-chart.xlsx into a project folder and note its modified time
- [browser] open it; validate the Read-only badge and its tooltip naming "charts"; validate there is no Save button
- [browser] try typing into a cell, pressing Delete on A1 and pasting; validate nothing changes
- [desktop] validate the file's modified time is unchanged, and that Excel still shows the chart
