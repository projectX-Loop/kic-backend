"""각주 정의 모으기(6.3)와 표의 기호 찾기(6.4). 뜻을 못 찾은 기호에 뜻을 추정하지 않는다."""
from collections.abc import Collection, Sequence

from extraction.records import Footnote, Word, group_lines, union

SYMBOLS = frozenset("*†‡§¶")

# 한계: 임시값. 근거는 OPERF 2026Q1 9쪽 실측 한 건(기호 4.2 / 본문 6.4 = 0.66)뿐이고,
# ILPA 각주에는 확인하지 않았다. 빡빡해서 놓친 정의의 기호는 undefined_markers로 남는다.
# ILPA 문서를 돌릴 때 다시 정한다.
SMALL_MARKER_RATIO = 0.8


def _all_symbols(text: str) -> bool:
    return bool(text) and all(c in SYMBOLS for c in text)


def is_marker(word: Word) -> bool:
    """글 전체가 기호 문자이거나 위첨자."""
    return _all_symbols(word.text) or word.superscript


def _starts_definition(first: Word, second: Word) -> bool:
    if _all_symbols(first.text):
        return True
    return (len(first.text) == 1 and first.text.isascii() and first.text.isalnum()
            and (first.superscript or first.size <= SMALL_MARKER_RATIO * second.size))


def find_definitions(blocks: Sequence[tuple[int, Sequence[Word]]]) -> list[Footnote]:
    """(쪽 번호, 블록 안 단어)마다 블록 하나 = 정의 하나. 같은 기호에 글이 다르면 그 기호는 뺀다."""
    found: dict[str, Footnote] = {}
    conflicted: set[str] = set()
    for page, words in blocks:
        ordered = [word for ln in group_lines(words) for word in ln]
        if len(ordered) < 2 or not _starts_definition(ordered[0], ordered[1]):
            continue
        marker = ordered[0].text
        text = " ".join(word.text for word in ordered[1:])
        if marker not in found:
            found[marker] = Footnote(marker, text, page, union(word.bbox for word in words))
        elif found[marker].text != text:
            conflicted.add(marker)
    return [f for m, f in found.items() if m not in conflicted]


def table_markers(words: Sequence[Word], defined: Collection[str]) -> tuple[list[str], list[str]]:
    """(markers, undefined_markers). 첫 등장 순, 중복 없음."""
    seen = list(dict.fromkeys(word.text for word in words if is_marker(word)))
    return [m for m in seen if m in defined], [m for m in seen if m not in defined]
