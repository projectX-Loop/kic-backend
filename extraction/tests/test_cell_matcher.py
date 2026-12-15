from conftest import w

from extraction.cell_matcher import match_cells
from extraction.records import GridCell


def grid(*rows): return [GridCell(r, c, t) for r, row in enumerate(rows) for c, t in enumerate(row)]
def by_pos(cells): return {(c.row, c.col): c for c in cells}
def texts(ws): return [x.text for x in ws]


def test_exact_row_with_defined_marker_dropped_by_ocr():
    star = w("*", 0, 0, width=4)
    row = [star, w("2006", 20, 0), w("Affinity", 60, 0), w("Asia", 120, 0), w("$100.0", 200, 0), w("8.7%", 260, 0)]
    cells, rest = match_cells(grid(["2006", "Affinity Asia", "100.0", "8.7%"]), row, {"*"})
    m = by_pos(cells)
    assert [m[0, c].status for c in range(4)] == ["match"] * 4 and rest == []
    assert texts(m[0, 0].value_words) == ["2006"] and m[0, 0].marker_words == (star,)
    assert texts(m[0, 1].value_words) == ["Affinity", "Asia"] and texts(m[0, 2].value_words) == ["$100.0"]
    assert all(m[0, c].marker_words == () for c in (1, 2, 3))


def test_ocr_misread_is_mismatch_with_source_words():
    words = [w("1999", 20, 0), w("BCI", 60, 0), w("$5.0", 200, 0)]
    m = by_pos(match_cells(grid(["2009", "BCI", "5.0"]), words, set())[0])
    assert (m[0, 0].status, texts(m[0, 0].value_words)) == ("mismatch", ["1999"])
    assert m[0, 1].status == m[0, 2].status == "match"


def test_ocr_row_missing_from_source_is_unmatched_and_coordinate_free():
    words = [w("2000", 20, 0), w("Alpha", 60, 0)]
    cells, rest = match_cells(grid(["2000", "Alpha"], ["7777", "Ghost fund"]), words, set())
    m = by_pos(cells)
    assert m[1, 0].status == m[1, 1].status == "unmatched" and m[1, 0].value_words == () and rest == []


def test_source_line_ocr_never_saw_is_reported_not_glued_onto_a_good_row():
    lost = [w("2001", 20, 40), w("Beta", 60, 40)]
    cells, rest = match_cells(grid(["2000", "Alpha"]), [w("2000", 20, 0), w("Alpha", 60, 0)] + lost, set())
    assert rest == lost and all(c.status == "match" for c in cells)


def test_wrapped_cell_joins_the_row_above():
    words = [w("2000", 20, 0), w("Long", 60, 0), w("$1.0", 200, 0), w("Name", 60, 12)]
    m = by_pos(match_cells(grid(["2000", "Long Name", "1.0"]), words, set())[0])
    assert (m[0, 1].status, texts(m[0, 1].value_words)) == ("match", ["Long", "Name"])


def test_undefined_marker_stays_in_value():
    words = [w("†", 0, 0, width=4), w("2006", 20, 0), w("Fund", 60, 0)]
    m = by_pos(match_cells(grid(["2006", "Fund"]), words, set())[0])
    assert texts(m[0, 0].value_words) == ["†", "2006"] and m[0, 0].status == "mismatch" and m[0, 0].marker_words == ()


def test_empty_ocr_cells_are_skipped_and_a_word_is_used_once():
    words = [w("2000", 20, 0), w("2000", 60, 0), w("Fund", 100, 0)]
    cells, rest = match_cells(grid(["2000", "2000 Fund", ""]), words, set())
    assert [(c.row, c.col) for c in cells] == [(0, 0), (0, 1)]
    used = [x for c in cells for x in c.value_words]
    assert len(used) == len(set(map(id, used))) == 3 and rest == []


def test_marker_does_not_jump_over_unassigned_words_to_a_far_cell():
    star = w("*", 0, 0, width=4)
    row = [star, w("2006", 20, 0), w("Affinity", 60, 0), w("Asia", 120, 0), w("$100.0", 200, 0), w("8.7%", 260, 0)]
    cells, rest = match_cells(grid(["2009", "Afinity Asia", "100.0", "8.7%"]), row, {"*"})
    assert all(c.marker_words == () for c in cells) and star in rest


def test_ocr_duplicate_value_does_not_pull_neighbour_column_word():
    words = [w("2006", 0, 0), w("Fund", 40, 0), w("$4.0", 140, 0), w("$5.0", 240, 0)]
    m = by_pos(match_cells(grid(["2006", "Fund", "5.0", "5.0"]), words, set())[0])
    assert (m[0, 1].status, texts(m[0, 1].value_words)) == ("match", ["Fund"])
    assert (m[0, 2].status, texts(m[0, 2].value_words)) == ("mismatch", ["$4.0"])
    assert (m[0, 3].status, texts(m[0, 3].value_words)) == ("match", ["$5.0"])


def test_lost_line_is_not_glued_onto_a_mismatch_cell():
    lost = [w("2001", 20, 40), w("Beta", 60, 40), w("$2.0", 200, 40)]
    words = [w("2000", 20, 0), w("Alpha", 60, 0), w("$1.0", 200, 0)] + lost
    cells, rest = match_cells(grid(["2000", "Alpha", "7.0"]), words, set())
    m = by_pos(cells)
    assert (m[0, 2].status, texts(m[0, 2].value_words)) == ("mismatch", ["$1.0"]) and rest == lost


def test_ambiguous_duplicates_are_left_unassigned():
    m = by_pos(match_cells(grid(["1.0", "1.0", "1.0"]), [w("1.0", 0, 0), w("1.0", 40, 0)], set())[0])
    assert all(m[0, c].status == "unmatched" for c in range(3))
    m = by_pos(match_cells(grid(["5.0", "X", "5.0"]), [w("5.0", 0, 0), w("Y", 40, 0), w("5.0", 80, 0)], set())[0])
    assert m[0, 0].status == m[0, 2].status == "match"


def test_many_repeated_values_finish_fast_and_stay_unassigned():
    import time
    words = [w("0.0", 40 * k, 0) for k in range(24)]
    t0 = time.perf_counter()
    cells, rest = match_cells(grid(["0.0"] * 12), words, set())
    assert time.perf_counter() - t0 < 1.0
    assert all(c.status == "unmatched" for c in cells) and len(rest) == 24


def test_dash_cells_match_source_dashes_of_another_kind():
    words = [w("Fund", 0, 0), w("–", 60, 0), w("–", 100, 0), w("$5.0", 140, 0)]
    cells, rest = match_cells(grid(["Fund", "-", "-", "5.0"]), words, set())
    m = by_pos(cells)
    assert [(m[0, c].status, texts(m[0, c].value_words)) for c in (1, 2)] == [("match", ["–"])] * 2 and rest == []
    assert [m[0, c].rule for c in range(4)] == ["exact", "dash", "dash", "exact"]


def test_row_of_dashes_is_still_paired_with_its_source_line():
    words = [w("AB", 0, 0)] + [w("–", 40 * k, 0) for k in range(1, 5)]
    m = by_pos(match_cells(grid(["AB", "-", "-", "-", "-"]), words, set())[0])
    assert [m[0, c].status for c in range(5)] == ["match"] * 5


def test_label_notation_differences_match():
    words = [w("㈜한국", 0, 0), w("Fund’s", 60, 0), w("$5.0", 140, 0)]
    m = by_pos(match_cells(grid(["(주)한국 Fund's", "5.0"]), words, set())[0])
    assert (m[0, 0].status, texts(m[0, 0].value_words)) == ("match", ["㈜한국", "Fund’s"])
    assert m[0, 0].rule == "label"


def test_leader_dots_are_not_glued_onto_values():
    dots = [w(".", 60 + 8 * k, 0, width=3) for k in range(6)]
    cells, rest = match_cells(grid(["Revenue", "1,234"]), [w("Revenue", 0, 0), *dots, w("1,234", 140, 0)], set())
    m = by_pos(cells)
    assert [(m[0, c].status, texts(m[0, c].value_words)) for c in (0, 1)] == [("match", ["Revenue"]), ("match", ["1,234"])]
    assert rest == dots                                         # 버리지 않고 미배정으로 남긴다


def test_separate_currency_sign_goes_with_the_number_after_it():
    words = [w("Net", 0, 0), w("income", 30, 0), w("$", 100, 0), w("565", 110, 0), w("$", 160, 0), w("70", 170, 0)]
    m = by_pos(match_cells(grid(["Net income", "565", "70"]), words, set())[0])
    assert [(m[0, c].status, texts(m[0, c].value_words)) for c in range(3)] == [
        ("match", ["Net", "income"]), ("match", ["$", "565"]), ("match", ["$", "70"])]


def test_three_dots_are_a_value_not_a_leader():
    words = [w("GDP", 0, 0), w("...", 60, 0), w("5.0", 120, 0)]
    m = by_pos(match_cells(grid(["GDP", "...", "5.0"]), words, set())[0])
    assert (m[0, 1].status, texts(m[0, 1].value_words)) == ("match", ["..."])


def test_superscript_marker_on_unmatched_header_is_left_unassigned():
    head = [w("Vintage", 0, 0), w("Year", 0, 11), w("IRR", 60, 5), w("1", 80, 5, width=3, height=5, sup=True)]
    data = [w("2000", 0, 40), w("9.9%", 60, 40)]
    cells, rest = match_cells(grid(["Vintage Year", "IRR  $ ^{{1}} $"], ["2000", "9.9%"]), head + data, {"1"})
    m = by_pos(cells)
    assert m[1, 0].status == m[1, 1].status == "match" and m[1, 1].marker_words == ()
    one = head[3]
    assert one in rest or one in m[0, 1].marker_words          # 머리글에 붙거나 남는다. 자료 셀에는 안 붙는다
