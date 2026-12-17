"""합성 표로 병합 머리글, 숫자 결합과 누락 검사를 검증한다."""
import pytest
from conftest import FixtureReader
from test_cell_extractor import HTML, doc_dir, lines, summary

from extraction.cell_extractor import _cell_lines, extract_cells
from extraction.table_grid import parse_table_html


def read(html, words=(), reread=None):
    meta = dict(document=dict(id="synthetic", version=1), table_id="t", page=1,
                crop_origin_px=[0, 0], dpi=200, footnotes=[], words=[
                    dict(text=t, bbox_px=[x, y, x+12, y+10], superscript=False, outside_region=False)
                    for t, x, y in words])
    return _cell_lines(meta, parse_table_html(html), reread)


@pytest.mark.parametrize("label", ['<td rowspan="2">Item</td>', '<td>Item</td>'])
def test_period_belongs_to_the_right_parent(label):
    stub = "" if "rowspan" in label else "<td></td>"
    rows, rest = read(f'<tr>{label}<td colspan="2">LP</td><td colspan="2">Fund</td></tr>'
                      f'<tr>{stub}<td>QTD</td><td>YTD</td><td>QTD</td><td>YTD</td></tr>'
                      '<tr><td>NAV</td><td>1</td><td>2</td><td>3</td><td>4</td></tr>')
    assert [x["col_header"] for x in rows[-5:]] == ["Item", "LP / QTD", "LP / YTD", "Fund / QTD", "Fund / YTD"]
    assert rows[-1]["col_header_path"] == ["Fund", "YTD"]
    assert rest["coverage"]["status"] == "unverifiable"


def test_explicit_three_level_header():
    rows, _ = read('<thead><tr><th>A</th></tr><tr><th>B</th></tr><tr><th>C</th></tr></thead>'
                   '<tr><td>42</td></tr>')
    assert rows[-1]["col_header_path"] == ["A", "B", "C"]


def test_merged_heading_does_not_consume_numeric_body():
    rows, _ = read('<tr><td colspan="2">Revenue</td></tr><tr><td>Sales</td><td>123</td></tr>')
    assert rows[-1]["col_header_path"] == ["Revenue"]


@pytest.mark.parametrize("ocr", ["1234", "1235"])
def test_distant_numbers_cannot_be_confirmed_even_by_reread(ocr):
    rows, rest = read(f"<tr><td>Alpha</td><td>{ocr}</td><td></td></tr>",
                      [("Alpha", 0, 20), ("12", 100, 20), ("34", 200, 20)], {(0, 1): "1234"})
    assert rows[-1]["status"] != "match" and rows[-1]["match_rule"] is None
    assert rest["coverage"]["status"] == "review"
    assert rest["coverage"]["numeric_conflicts"] == [[0, 1]]


def test_adjacent_number_fragments_still_match():
    rows, rest = read("<tr><td>1234</td></tr>", [("12", 0, 20), ("34", 13, 20)])
    assert rows[0]["status"] == "match"
    assert rest["coverage"]["status"] == "ok"


def test_missing_row_and_ragged_grid_distinguished_from_blank():
    _, rest = read('<tr><td rowspan="2">A</td><td>B</td><td>C</td></tr>'
                   '<tr><td></td><td>D</td></tr><tr><td>Net</td><td>10</td></tr>',
                   [("Net", 0, 50), ("10", 50, 50), ("999", 50, 90)])
    check = rest["coverage"]
    assert check["status"] == "review"
    assert check["missing_cells"] == [[2, 2]]
    assert check["blank_cells"] == [[1, 1]]
    assert check["unassigned_numbers"] == 1


@pytest.mark.parametrize("bad", ["<tr><td>12", "<tr></tr>", "<tr><td> </td></tr>",
                                 "<tr><td>1</td><td>2", "<tr><td colspan=0>1</td></tr>"])
def test_invalid_table_is_not_published(doc_dir, bad):
    result = extract_cells(doc_dir, FixtureReader(bad))
    assert result["p001_t0"].startswith("error:")
    assert "error" in summary(doc_dir)["stage2"]
    assert not (doc_dir / "tables/p001_t0.cells.jsonl").exists()


def test_zero_byte_output_is_rebuilt(doc_dir):
    (doc_dir / "tables/p001_t0.cells.jsonl").touch()
    assert extract_cells(doc_dir, FixtureReader(HTML)) == {"p001_t0": "written"}
    assert len(lines(doc_dir)) == 6


def test_truncated_cache_is_rebuilt(doc_dir):
    extract_cells(doc_dir, FixtureReader(HTML))
    path = doc_dir / "tables/p001_t0.cells.jsonl"
    path.write_bytes(path.read_bytes()[:-5])
    assert extract_cells(doc_dir, FixtureReader(HTML)) == {"p001_t0": "written"}
    assert len(lines(doc_dir)) == 6


def test_parent_header_is_not_mislabeled_as_first_child():
    rows, _ = read('<tr><td colspan="2">Fund</td></tr><tr><td>QTD</td><td>YTD</td></tr>'
                   '<tr><td>10</td><td>20</td></tr>')
    assert rows[0]["col_header_path"] == ["Fund"]
    assert rows[-1]["col_header_path"] == ["Fund", "YTD"]


def test_text_only_omitted_row_is_flagged():
    _, rest = read("<tr><td>Name</td></tr><tr><td>Alpha</td></tr>",
                   [("Name", 10, 0), ("Alpha", 10, 20), ("Beta", 10, 40)])
    assert rest["coverage"]["status"] == "review"


def test_numbered_fund_label_stays_intact():
    rows, _ = read("<tr><td>2000 Fund 2</td></tr>",
                   [("2000", 0, 20), ("Fund", 20, 20), ("2", 40, 20)])
    assert rows[0]["status"] == "match"


def test_truncated_table_wrapper_is_rejected():
    with pytest.raises(ValueError):
        parse_table_html("<table><tr><td>12</td></tr>")


def test_unassigned_version_is_not_counted_as_a_number():
    _, rest = read("<tr><td>Name</td></tr><tr><td>Alpha</td></tr>",
                   [("Name", 10, 0), ("Alpha", 10, 20), ("v2.0)", 10, 40),
                    ("(1,200)", 10, 60), ("$42.00", 10, 80), ("-7%", 10, 100)])
    assert rest["coverage"]["unassigned_numbers"] == 3


def test_header_only_output_requires_review():
    _, rest = read("<tr><th>Name</th><th>Amount</th></tr>",
                   [("Name", 10, 0), ("Amount", 100, 0)])
    assert rest["coverage"]["status"] == "review"
