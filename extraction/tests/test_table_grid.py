import json

import pytest

from conftest import FIXTURES
from extraction.table_grid import grid_shape, parse_table_html


def test_plain_grid():
    cells = parse_table_html("<table><tr><td>a</td><td>b</td></tr><tr><td></td><td>A&amp;M</td></tr></table>")
    assert [(c.row, c.col, c.text) for c in cells] == [(0,0,"a"), (0,1,"b"), (1,0,""), (1,1,"A&M")]
    assert grid_shape(cells) == (2, 2)

def test_rowspan_and_colspan_shift_later_cells():
    cells = parse_table_html(
        '<table><tr><td rowspan="2">a</td><td colspan="2">b</td></tr><tr><td>c</td><td>d</td></tr></table>')
    assert [(c.row, c.col, c.text, c.rowspan, c.colspan) for c in cells] == [
        (0,0,"a",2,1), (0,1,"b",1,2), (1,1,"c",1,1), (1,2,"d",1,1)]
    assert grid_shape(cells) == (2, 3)

def test_fixture_is_54_by_8():
    blocks = json.loads((FIXTURES / "operf_2026q1_p1_table_ocr.json").read_text(encoding="utf-8"))
    assert grid_shape(parse_table_html(blocks[0]["block_content"])) == (54, 8)

@pytest.mark.parametrize("bad", ["", "<p>no table</p>", "<table></table>"])
def test_no_rows_is_an_error(bad):
    with pytest.raises(ValueError): parse_table_html(bad)
