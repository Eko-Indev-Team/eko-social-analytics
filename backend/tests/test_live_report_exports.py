"""P2-3 AC-c for live reports: the XLSX of a stored run opens and holds exactly the CSV's cells (dates, currencies kept
apart, unavailable metrics as empty cells with their status), and text that a spreadsheet would run is neutralised."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from app.services import reports_live, saved_live_reports

from .test_ads_hierarchy import ws  # noqa: F401 — fixture
from .test_dashboard_accuracy import _fb_day, _page
from .test_live_reports_accuracy import D_FROM, _account, _day, _run

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _csv_cells(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def _xlsx_cells(content: bytes) -> tuple[list[list[str]], object]:
    book = load_workbook(io.BytesIO(content))  # it opens
    sheet = book["Report"]
    for row in sheet.iter_rows():
        for cell in row:
            assert cell.data_type != "f", f"formula in {cell.coordinate}"
    return [["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)], book


def _seed(ws) -> None:  # noqa: F811
    _account(ws, "701", "INR", date(2026, 11, 1))
    for i in range(7):
        _day(ws, "701", D_FROM + timedelta(days=i), "100.10")
    _account(ws, "702", "USD", date(2026, 12, 4))  # partial coverage
    for i in range(3, 7):
        _day(ws, "702", D_FROM + timedelta(days=i), "2.50", impressions=1000, leads=0)
    _page(ws, "fbp_x", '=HYPERLINK("http://evil.example","x")')  # a page name a spreadsheet would run
    for i in range(7):
        _fb_day(ws, "fbp_x", D_FROM + timedelta(days=i), engagements=3, impressions=10)  # reach left unread: unavailable
    ws.flush()


def test_xlsx_opens_and_matches_the_csv_cell_for_cell(ws):  # noqa: F811
    _seed(ws)
    run = _run(ws)
    csv_text, csv_name = saved_live_reports.run_csv(ws, "rep_acc", run.id)
    content, xlsx_name = saved_live_reports.run_xlsx(ws, "rep_acc", run.id)
    assert csv_name.endswith("-2026-12-01-2026-12-07.csv") and xlsx_name == csv_name.removesuffix(".csv") + ".xlsx"
    from_csv = _csv_cells(csv_text)
    from_xlsx, book = _xlsx_cells(content)
    assert from_xlsx == from_csv and len(from_csv) > 20
    header = from_csv[0]
    rows = [dict(zip(header, r)) for r in from_csv[1:]]
    assert {(r["period_from"], r["period_to"]) for r in rows} == {("2026-12-01", "2026-12-07")}  # the run's dates, as text
    spend = {r["currency"]: r for r in rows if r["section"] == "ads" and r["metric"] == "spend"}
    assert set(spend) == {"INR", "USD"} and spend["INR"]["value"] == "700.7" and spend["USD"]["value"] == "10"
    assert spend["USD"]["status"] == "coverage_partial" and spend["INR"]["status"] == "coverage_full"
    reach = next(r for r in rows if r["section"] == "organic_facebook" and r["metric"] == "reach")
    assert reach["value"] == "" and reach["status"] != "reported"  # unavailable: empty, never 0
    sheet = book["Report"]
    spend_cells = [row for row in sheet.iter_rows(min_row=2) if row[0].value == "ads" and row[2].value == "spend"]
    assert all(isinstance(row[3].value, (int, float)) for row in spend_cells)  # numbers stay numbers
    assert book["About"]["A1"].value == "NADIA live performance report"


def test_formula_text_is_neutralised_in_both_files(ws):  # noqa: F811
    _seed(ws)
    run = _run(ws)
    csv_rows = _csv_cells(saved_live_reports.run_csv(ws, "rep_acc", run.id)[0])
    names = {r[1] for r in csv_rows if r[0] == "organic_facebook"}
    assert names == {"'" + '=HYPERLINK("http://evil.example","x")'}
    from_xlsx, _ = _xlsx_cells(saved_live_reports.run_xlsx(ws, "rep_acc", run.id)[0])
    assert {r[1] for r in from_xlsx if r[0] == "organic_facebook"} == names


@pytest.mark.parametrize("name", ["=1+1", "+1+1", "-1+cmd", "@SUM(A1)"])
def test_every_formula_prefix_is_neutralised(ws, name):  # noqa: F811
    _page(ws, "fbp_f", name)
    _fb_day(ws, "fbp_f", D_FROM, engagements=1)
    ws.flush()
    run = _run(ws)
    figures = saved_live_reports.run_detail(run).figures
    cells = [r[1] for r in reports_live.export_rows(figures) if r[0] == "organic_facebook"]
    assert cells and set(cells) == {"'" + name}
    from_xlsx, _ = _xlsx_cells(reports_live.report_xlsx(figures))
    assert {r[1] for r in from_xlsx if r[0] == "organic_facebook"} == {"'" + name}

