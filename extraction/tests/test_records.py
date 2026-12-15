import pytest

from extraction.records import Word, group_lines, pt_to_px, px_to_pt


def test_px_pt_round_trip():
    pt = px_to_pt((38.4, 690.0, 74.5, 714.0), (73, 258), 200)
    assert pt == pytest.approx((40.104, 341.28, 53.1, 349.92))
    assert pt_to_px(pt, (73, 258), 200) == pytest.approx((38.4, 690.0, 74.5, 714.0))


def test_group_lines_keeps_tall_marker_on_its_row():
    star = Word("*", (35.6, 340.6, 40.0, 352.3), False, 8.0)
    year = Word("2006", (54.8, 343.0, 67.8, 351.5), False, 8.0)
    below = Word("2007", (54.8, 351.6, 67.8, 360.1), False, 8.0)
    assert group_lines([below, year, star]) == [[star, year], [below]]


def test_group_lines_small_leading_marker():
    one = Word("1", (34.1, 487.9, 36.0, 493.8), False, 4.2)
    word = Word("Investments", (37.0, 488.7, 65.0, 497.5), False, 6.4)
    assert group_lines([word, one]) == [[one, word]]
