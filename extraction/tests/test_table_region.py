import dataclasses

from conftest import w

from extraction.table_region import assign_words, merge_region, unmatched_line_tables

T = (100.0, 100.0, 300.0, 300.0)


def test_merge_takes_union_when_overlap_is_half_of_smaller():
    assert merge_region(T, [(110, 105, 320, 290)]) == ((100, 100, 320, 300), (110, 105, 320, 290))


def test_merge_ignores_small_overlap_and_no_tables():
    assert merge_region(T, [(290, 290, 500, 500)]) == (T, None)
    assert merge_region(T, []) == (T, None)


def test_unmatched_line_tables():
    assert unmatched_line_tables([T], [(110, 105, 320, 290), (400, 400, 500, 500)]) == [(400, 400, 500, 500)]


def test_line_table_split_inside_layout_table_is_not_unmatched():
    assert unmatched_line_tables([(0, 0, 100, 200)], [(0, 0, 100, 90), (0, 110, 100, 200)]) == []


def test_every_word_lands_in_exactly_one_place():
    inside   = w("2006", 150, 150)
    edge     = w("*", 97, 150, width=4)          # 중심 99 — 여유 2pt 안
    near     = w("*", 92, 200, width=4)          # 중심 94, 간격 4pt ≤ 7.2 → 붙임
    far      = w("*3", 60, 200, width=10)        # 간격 30pt → beside
    note     = w("Note", 110, 320)               # 각주 블록 안
    title    = w("Title", 110, 60)
    leftover = w("9", 110, 500)
    a = assign_words([inside, edge, near, far, note, title, leftover], [T], [(100, 310, 300, 340)])
    assert a.table_words == ((inside, edge, dataclasses.replace(near, outside_region=True)),)
    assert a.block_words == ((note,),)
    assert a.uncovered == ((far, 0), (title, None), (leftover, None))     # 표 위 단어는 이제 남는 단어다


def test_word_in_another_block_is_not_attached_even_if_close():
    body = w("x", 92, 200, width=4)
    a = assign_words([body], [T], [(80, 190, 99, 215)])
    assert a.table_words == ((),) and a.block_words == ((body,),)


def test_two_tables_on_one_page():                      # 검토 중점 2
    upper, lower = (100.0, 100.0, 300.0, 200.0), (100.0, 260.0, 300.0, 400.0)
    u, between, l = w("a", 150, 150), w("Second", 110, 230), w("b", 150, 300)
    a = assign_words([l, between, u], [upper, lower], [])
    assert a.table_words == ((u,), (l,)) and a.uncovered == ((between, None),)


def test_close_word_goes_to_nearer_of_two_side_by_side_tables():
    left, right = (100.0, 100.0, 200.0, 300.0), (212.0, 100.0, 300.0, 300.0)
    x = w("*", 203, 150, width=4)        # 왼쪽 간격 3, 오른쪽 간격 5
    a = assign_words([x], [left, right], [])
    assert a.table_words[0] == (dataclasses.replace(x, outside_region=True),) and a.table_words[1] == ()
