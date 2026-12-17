"""합성 PDF 좌표로 숫자 복구와 열 검증의 보류 조건을 확인한다."""
import pytest

from test_integrity import read


def table(*rows):
    return "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>"
                   for row in [("Item", "Paid", "NAV"), *rows])


def line(y, label, a, b, x=100):
    return [(label, 0, y), (a, x, y), (b, 200, y)]


TOP = ("Alpha", "11", "22")
BOTTOM = ("Beta", "33", "44")
LOST = ("Costs with a very long bilingual name", "(60)", "72")
SOURCE = line(20, *TOP) + line(40, "Costs", "(60)", "72") + line(60, *BOTTOM)


def test_recover_unique_amounts_with_source_coordinates_and_audit():
    rows, rest = read(table(TOP, LOST, BOTTOM), SOURCE)
    cells = [x for x in rows if x["row"] == 2 and x["col"]]
    assert [(x["value"], x["status"], x["col_header"]) for x in cells] == [
        ("(60)", "match", "Paid"), ("72", "match", "NAV")]
    assert cells[0]["bbox_px"] == [100, 40, 112, 50]
    assert cells[0]["bbox_pt"] == pytest.approx([36, 14.4, 40.32, 18])
    assert all(x["match_rule"] == "exact" for x in cells)
    assert rest["coverage"]["recovered_numbers"] == [[2, 1], [2, 2]]
    assert rest["coverage"]["unassigned_numbers"] == 0
    assert [w["text"] for w in rest["unassigned_words"]] == ["Costs"]
    assert rest["coverage"]["status"] == "review"  # 행 이름은 여전히 미확인


@pytest.mark.parametrize("middle", [
    line(40, "Other", "(60)", "72"),
    line(40, "Costs", "60", "27"),
    line(40, "Costs", "72", "(60)"),
    line(40, "Costs", "(60)", "72") + line(50, "Costs", "(60)", "72"),
    line(80, "Costs", "(60)", "72"),
])
def test_wrong_label_sign_column_duplicate_or_row_order_is_not_recovered(middle):
    words = line(20, *TOP) + middle + line(60, *BOTTOM)
    rows, rest = read(table(TOP, LOST, BOTTOM), words)
    assert rest["coverage"]["recovered_numbers"] == []
    assert all(x["status"] == "unmatched" for x in rows if x["row"] == 2)


def test_one_source_word_cannot_fill_two_possible_rows():
    _, rest = read(table(TOP, LOST, LOST, BOTTOM), SOURCE)
    assert rest["coverage"]["recovered_numbers"] == []


def test_one_reference_row_is_insufficient():
    _, rest = read(table(TOP, LOST), SOURCE[:6])
    assert rest["coverage"]["recovered_numbers"] == []
    assert rest["coverage"]["unassigned_numbers"] == 2


def test_shift_into_gutter_is_detected_without_overlapping_other_values():
    words = line(20, *TOP) + line(40, "Sales", "55", "66", x=166) + line(60, *BOTTOM)
    rows, rest = read(table(TOP, ("Sales", "55", "66"), BOTTOM), words)
    wrong = next(x for x in rows if x["value"] == "55")
    assert wrong["col_conflict"]
    assert rest["coverage"]["column_violations"] == [[2, 1]]
    assert rest["coverage"]["status"] == "review"
    assert rest["coverage"]["column_boundaries_px"] == [[1, 2, 156.0]]


def test_reread_cannot_confirm_an_amount_across_the_boundary():
    words = line(20, *TOP) + line(40, "Sales", "55", "66", x=166) + line(60, *BOTTOM)
    rows, rest = read(table(TOP, ("Sales", "56", "66"), BOTTOM), words, {(2, 1): "55"})
    wrong = next(x for x in rows if x["ocr_value"] == "56")
    assert wrong["status"] == "mismatch" and wrong["col_conflict"]
    assert rest["reread"]["matched"] == 0


def test_no_text_layer_never_creates_anchors():
    _, rest = read(table(TOP, LOST, BOTTOM))
    assert rest["coverage"]["column_boundaries_px"] == []
    assert rest["coverage"]["recovered_numbers"] == []
    assert rest["coverage"]["status"] == "unverifiable"


def test_new_row_assignments_cannot_cross_each_other():
    extra = ("Fees with another long bilingual name", "88", "99")
    words = line(20, *TOP) + line(35, "Fees", "88", "99") + line(45, "Costs", "(60)", "72") + line(60, *BOTTOM)
    _, rest = read(table(TOP, LOST, extra, BOTTOM), words)
    assert rest["coverage"]["recovered_numbers"] == []


@pytest.mark.parametrize("fragment", ["-", "1", "("])
def test_do_not_recover_part_of_a_number(fragment):
    _, rest = read(table(TOP, LOST, BOTTOM), SOURCE + [(fragment, 187, 40)])
    assert [2, 2] not in rest["coverage"]["recovered_numbers"]


def test_wrongly_shifted_value_must_not_count_as_clean_even_when_text_matches():
    words = line(20, *TOP) + line(40, "Sales", "55", "66", x=166) + line(60, *BOTTOM)
    rows, rest = read(table(TOP, ("Sales", "55", "66"), BOTTOM), words)
    assert [x["value"] for x in rows if x["col_conflict"]] == ["55"]
    assert rest["col_conflicts"] == [1]


def test_recovery_uses_right_alignment_even_when_amount_lengths_differ():
    from extraction.cell_extractor import _cell_lines
    from extraction.table_grid import parse_table_html

    words = [dict(text=t, bbox_px=[x, y, x+12, y+10], superscript=False, outside_region=False)
             for t, x, y in SOURCE]
    for w in words:
        if w["text"] == "11":
            w["bbox_px"][0] -= 14
        if w["text"] == "(60)":
            w["bbox_px"][0] -= 23
    meta = dict(document=dict(id="synthetic", version=1), table_id="t", page=1,
                crop_origin_px=[0, 0], dpi=200, footnotes=[], words=words)
    rows, rest = _cell_lines(meta, parse_table_html(table(TOP, LOST, BOTTOM)))
    assert rest["coverage"]["recovered_numbers"] == [[2, 1], [2, 2]]
    assert next(x for x in rows if x["value"] == "(60)")["bbox_px"] == [77, 40, 112, 50]
