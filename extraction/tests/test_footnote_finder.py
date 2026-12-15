from conftest import w

from extraction.footnote_finder import find_definitions, table_markers


def line(y, *texts, first_size=6.4):      # 한 줄의 단어들, 첫 단어만 크기를 바꿀 수 있다
    return [w(t, 34 + 40 * i, y, size=first_size if i == 0 else 6.4) for i, t in enumerate(texts)]


def test_symbol_and_small_digit_definitions():
    found = find_definitions([(9, line(477, "*", "Fund", "sold")), (9, line(488, "1", "Investments", "held", first_size=4.2))])
    assert [(f.marker, f.text, f.page) for f in found] == [("*", "Fund sold", 9), ("1", "Investments held", 9)]


def test_plain_paragraph_and_body_sized_digit_are_not_definitions():
    assert find_definitions([(9, line(503, "Warning:", "Due", "to")), (9, line(520, "1", "Investments"))]) == []


def test_marker_alone_is_not_a_definition():
    assert find_definitions([(1, line(10, "*"))]) == []


def test_multi_line_block_is_one_definition():
    found = find_definitions([(2, line(10, "†", "first") + line(20, "second", "line"))])
    assert found[0].text == "first second line"


def test_conflicting_definitions_are_dropped_and_same_text_kept_once():      # 검토 중점 3
    assert find_definitions([(1, line(10, "*", "one")), (5, line(10, "*", "two"))]) == []
    assert len(find_definitions([(1, line(10, "*", "same")), (5, line(10, "*", "same"))])) == 1


def test_table_markers():
    words = [w("*", 0, 0), w("2006", 10, 0), w("1", 50, 0, sup=True), w("†", 60, 0), w("*", 0, 20), w("1", 70, 0)]
    assert table_markers(words, {"*", "1"}) == (["*", "1"], ["†"])     # 본문 크기의 "1"은 후보가 아니다
