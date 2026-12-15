import json

import pytest

from conftest import FixtureLayout, FixtureReader, make_pdf
from extraction.__main__ import main, parse_pages
from extraction.records import InputError, LayoutBox


@pytest.mark.parametrize("spec, expected", [("1", {1}), ("1-3", {1, 2, 3}), ("1-2,5", {1, 2, 5})])
def test_parse_pages(spec, expected): assert parse_pages(spec, 9) == expected
@pytest.mark.parametrize("spec", ["0", "3-1", "10", "a", "1-", ""])
def test_parse_pages_rejects(spec):
    with pytest.raises(InputError): parse_pages(spec, 9)


def test_catalog_then_cells(tmp_path, capsys):
    pdf = make_pdf(tmp_path / "doc.pdf", [[(120, 150, "2000")]])
    layout = FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]])
    assert main(["catalog", str(pdf), "--out", str(tmp_path / "out"), "--as-of", "2026-03-31"], detector=layout) == 0
    d = tmp_path / "out" / "doc_v1"
    assert json.loads((d / "catalog.json").read_text(encoding="utf-8"))["document"]["as_of"] == "2026-03-31"
    assert main(["cells", str(d)], reader=FixtureReader("<table><tr><td>2000</td></tr></table>")) == 0
    assert (d / "tables/p001_t0.cells.jsonl").exists()
    assert main(["cells", str(d)], reader=FixtureReader(ValueError("x")), ) == 0          # 건너뜀은 오류가 아니다
    assert main(["cells", str(d), "--force"], reader=FixtureReader(ValueError("x"))) == 1


@pytest.mark.parametrize("args", [
    ["catalog", "none.pdf", "--out", "o"], ["cells", "no-such-dir"],
])
def test_input_errors_exit_2_with_reason(args, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(args, detector=FixtureLayout([]), reader=FixtureReader("")) == 2
    assert capsys.readouterr().err.startswith("오류:")
def test_bad_as_of_and_bad_pages(tmp_path, capsys):
    pdf = make_pdf(tmp_path / "doc.pdf", [[]])
    assert main(["catalog", str(pdf), "--out", str(tmp_path / "o"), "--as-of", "March"], detector=FixtureLayout([[]])) == 2
    assert main(["catalog", str(pdf), "--out", str(tmp_path / "o"), "--pages", "4"], detector=FixtureLayout([[]])) == 2
    assert not (tmp_path / "o").exists()                    # 검증에서 걸리면 아무것도 쓰지 않는다


def test_cells_reads_with_vl_1_8_unless_told_otherwise(tmp_path, monkeypatch):
    made = []

    class FakeReader:
        def __init__(self, model_dir, version): made.append((model_dir.name, version))
        def read(self, image): return "<table><tr><td>2000</td></tr></table>"

    monkeypatch.setattr("extraction.table_reader.TableReader", FakeReader)
    pdf = make_pdf(tmp_path / "doc.pdf", [[(120, 150, "2000")]])
    main(["catalog", str(pdf), "--out", str(tmp_path / "out")],
         detector=FixtureLayout([[LayoutBox("table", 0.9, (278, 278, 833, 833))]]))
    d = str(tmp_path / "out" / "doc_v1")
    assert main(["cells", d]) == 0
    assert main(["cells", d, "--force", "--vl", "1.6"]) == 0
    assert main(["cells", d, "--force", "--model-dir", str(tmp_path)]) == 0
    assert made == [("PaddleOCR-VL-1.8", "1.8"), ("PaddleOCR-VL-1.6", "1.6"), (tmp_path.name, "1.8")]
