"""2단: OCR 격자 행·셀과 원문 단어 맞추기(설계서 7.1~7.3). 의심스러우면 배정하지 않는다."""
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import groupby

from extraction.footnote_finder import is_marker
from extraction.records import Bbox, GridCell, Word, group_lines, union
from extraction.text_normalizer import LEADER, fold, match_rule, normalize

# 같지 않은 행·줄을 짝짓는 최소 유사도. 근거: 값 한 칸이 틀린 짧은 행(0.70)은 짝,
# 세 높이로 엇갈린 머리글의 첫 줄(0.64)은 짝이 아니게. 긴 자료 행은 오독 하나에 0.9 이상.
ROW_SIMILARITY_MIN = 0.65
# 한 줄 안 정확 일치의 최적해가 이보다 많으면(같은 값이 반복되는 행) 그 줄은 정확 일치 배정을 하지 않는다.
MAX_EXACT_SOLUTIONS = 64


@dataclass(frozen=True)
class MatchedCell:
    row: int
    col: int
    ocr_text: str
    status: str                          # "match" | "mismatch" | "unmatched"
    value_words: tuple[Word, ...]        # 값이 된 원문 단어(왼→오, 위→아래). unmatched면 빈 튜플
    marker_words: tuple[Word, ...]       # 이 셀에 붙은, 정의된 각주 기호 단어
    rule: str | None = None              # match일 때 같다고 본 근거(7.4): "exact" | "dash" | "label"


def _hdist(a: Bbox, b: Bbox) -> float:
    return max(0.0, a[0] - b[2], b[0] - a[2])


def numeric_conflict(words: Sequence[Word]) -> bool:
    """숫자 조각 사이가 글자 높이 절반보다 멀거나 서로 다른 줄이면 결합을 보류한다."""
    previous = None
    for word in words:
        if not any(ch.isdigit() for ch in word.text):
            if any(ch.isalpha() for ch in word.text):
                previous = None
            continue
        a, b = previous, word.bbox
        previous = b
        if a is None:
            continue
        limit = min(a[3] - a[1], b[3] - b[1]) / 2
        if _hdist(a, b) > limit or abs(a[1] + a[3] - b[1] - b[3]) >= 2 * limit:
            return True
    return False


def _key(texts):
    """셀·단어마다 표기를 접어 이은 행 문자열. 빈 문자열은 무엇과도 같지 않게 고유 객체로."""
    return "".join(fold(t) for t in texts) or object()


def _values(line: list[Word], is_defined_marker) -> list[Word]:
    """값 후보 단어: 정의된 각주 기호와 채움선(점만 있는 단어가 이어져 점 4개 이상)을 뺀다."""
    out: list[Word] = []
    for _, run in groupby((x for x in line if not is_defined_marker(x)), key=lambda x: set(normalize(x.text)) == {"."}):
        run = list(run)
        if not LEADER.fullmatch("".join(normalize(x.text) for x in run)):
            out += run
    return out


def _pair_rows(row_keys: list, line_keys: list) -> dict[int, int]:
    """순서를 지키는 정렬: 같은 것 먼저, 그 사이 구간에서 유사도 임계값 이상을 순서대로. {행 순번: 줄 순번}."""
    pairs: dict[int, int] = {}
    pi = pj = 0
    for blk in SequenceMatcher(None, row_keys, line_keys, autojunk=False).get_matching_blocks():
        cursor = pj
        for i in range(pi, blk.a):
            scored = [(SequenceMatcher(None, row_keys[i], line_keys[j]).ratio(), j)
                      for j in range(cursor, blk.b)
                      if isinstance(row_keys[i], str) and isinstance(line_keys[j], str)]
            if scored:
                ratio, j = max(scored, key=lambda t: (t[0], -t[1]))
                if ratio >= ROW_SIMILARITY_MIN:
                    pairs[i], cursor = j, j + 1
        pairs.update({blk.a + k: blk.b + k for k in range(blk.size)})
        pi, pj = blk.a + blk.size, blk.b + blk.size
    return pairs


Spans = frozenset[tuple[int, int, int]]  # (셀 순번, 시작, 끝)


def _exact_solutions(targets: list[str], norms: list[str]) -> list[Spans]:
    """표기를 접은(fold) 뒤 완전히 같은 연속 단어 묶음을, 순서를 지키며 가장 많은 셀에 맞추는 해 전부.
    targets는 접은 셀 글자, norms는 정규화한 단어(묶음을 이은 뒤에 접는다).
    최적해가 MAX_EXACT_SOLUTIONS보다 많으면 가를 근거가 없다고 보고 빈 해 하나(아무것도 배정 안 함)."""
    n = len(norms)
    cands: dict[tuple[int, int], list[int]] = {}  # (셀, 시작) → 끝들
    for i, t in enumerate(targets):
        for s in range(n):
            acc = ""
            for e in range(s + 1, n + 1):
                acc += norms[e - 1]
                got = fold(acc)
                if len(got) > len(t):
                    break
                if t and got == t and norms[e - 1]:  # 비교에서 빠지는 단어($)로 끝나는 묶음은 후보가 아니다 — 뒤 값의 것
                    cands.setdefault((i, s), []).append(e)

    @lru_cache(maxsize=None)
    def best(i: int, k: int) -> tuple[int, int]:
        """(최대 일치 수, 최적해 개수 — MAX_EXACT_SOLUTIONS + 1에서 멈춤)."""
        if i == len(targets):
            return 0, 1
        top, ways = best(i + 1, k)
        for s in range(k, n):
            for e in cands.get((i, s), ()):
                c, w_ = best(i + 1, e)
                if c + 1 > top:
                    top, ways = c + 1, w_
                elif c + 1 == top:
                    ways = min(ways + w_, MAX_EXACT_SOLUTIONS + 1)
        return top, ways

    if best(0, 0)[1] > MAX_EXACT_SOLUTIONS:
        return [frozenset()]

    def walk(i: int, k: int):
        """최적 전이만 따라 해를 낸다(개수가 상한 이하라 유한하고 작다)."""
        if i == len(targets):
            yield frozenset()
            return
        top = best(i, k)[0]
        if best(i + 1, k)[0] == top:
            yield from walk(i + 1, k)
        for s in range(k, n):
            for e in cands.get((i, s), ()):
                if best(i + 1, e)[0] + 1 == top:
                    yield from (r | {(i, s, e)} for r in walk(i + 1, e))

    return list(walk(0, 0))


def _nearest(box: Bbox, placed: dict[int, Bbox]) -> int | None:
    """가로로 가장 가까운 셀 순번. 동점이면 앞 열."""
    return min(placed, key=lambda i: _hdist(box, placed[i])) if placed else None


def _layout(spans: Spans, n_cells: int, line: list[Word]) -> tuple[dict[int, list[Word]], list[Word]]:
    """정확히 맞은 셀 사이 구간마다: 빈 셀이 하나면 남은 단어를 그 셀에(mismatch), 둘 이상이면
    나눌 근거가 없어 남긴다. 빈 셀이 없는 구간의 단어는 (배정, 고아 단어)의 고아로 돌려준다."""
    got = {i: line[s:e] for i, s, e in spans}
    ordered = sorted(spans)
    bounds = [(-1, 0, 0)] + ordered + [(n_cells, len(line), len(line))]
    orphans: list[Word] = []
    for (a, _, lo), (b, hi, _) in zip(bounds, bounds[1:]):
        gap_words, gap_cells = line[lo:hi], range(a + 1, b)
        if len(gap_cells) == 1 and gap_words:
            got[gap_cells[0]] = gap_words
        elif not gap_cells:
            orphans += gap_words
    return got, orphans


def _assign_main(cells: list[GridCell], line: list[Word]) -> dict[int, list[Word]]:
    """짝지어진 줄의 값 단어를 셀에 배정(7.2). {셀 순번: 단어들}."""
    sols = _exact_solutions([fold(c.text) for c in cells], [normalize(x.text) for x in line])
    # 보조 기준: 빈 셀 없는 구간에 남는 단어가 가장 적은 해. 그래도 둘 이상이면 해들이 다르게 둔 셀은 배정하지 않는다.
    scored = [(len(_layout(s, len(cells), line)[1]), s) for s in sols]
    fewest = min(o for o, _ in scored)
    kept = [s for o, s in scored if o == fewest]
    spans = frozenset.intersection(*kept)
    got, orphans = _layout(spans, len(cells), line)
    placed = {i: union(x.bbox for x in ws) for i, ws in got.items()}
    for word in orphans:
        i = _nearest(word.bbox, placed)
        if i is not None:
            got[i] = sorted(got[i] + [word], key=lambda x: x.bbox[0])
    return got


def _rule(cell: GridCell, words: Sequence[Word]) -> str | None:
    """이 단어들이 셀의 OCR 글자와 같다고 볼 근거. 단어가 없거나 다르면 None."""
    if not words or numeric_conflict(words):
        return None
    return match_rule(cell.text, " ".join(x.text for x in words))


def match_cells(grid: Sequence[GridCell], words: Sequence[Word], defined: Collection[str]
                ) -> tuple[list[MatchedCell], list[Word]]:
    """(빈 셀을 뺀 셀들, 배정되지 않은 단어). 단어는 정확히 한 곳에 든다."""
    def defined_marker(x: Word) -> bool:
        return is_marker(x) and x.text in defined

    rows: dict[int, list[GridCell]] = {}
    for c in grid:
        rows.setdefault(c.row, []).append(c)
    row_ids = sorted(rows)
    lines = group_lines(words)
    plains = [_values(ln, defined_marker) for ln in lines]
    pairs = _pair_rows(
        [_key(c.text for c in sorted(rows[r], key=lambda c: c.col)) for r in row_ids],
        [_key(x.text for x in ln) for ln in plains])
    line_owner = {j: i for i, j in pairs.items()}

    values: dict[tuple[int, int], list[Word]] = {}
    markers: dict[tuple[int, int], list[Word]] = {}

    def attach_markers(cells: list[GridCell], line: list[Word], plain: list[Word], got: dict[int, list[Word]]) -> None:
        """기호는 같은 줄에서 가로로 가장 가까운 값 단어가 든 셀에(7.3). 그 단어가 미배정이면 기호도 미배정."""
        cell_of = {id(x): i for i, ws in got.items() for x in ws}
        for m in (x for x in line if defined_marker(x)):
            if plain:
                i = cell_of.get(id(min(plain, key=lambda x: _hdist(m.bbox, x.bbox))))
                if i is not None:
                    markers.setdefault((cells[i].row, cells[i].col), []).append(m)

    owner = None
    for j, line in enumerate(lines):
        if j in line_owner:
            owner = line_owner[j]
            cells = [c for c in sorted(rows[row_ids[owner]], key=lambda c: c.col) if c.text.strip()]
            got = _assign_main(cells, plains[j])
            for i, ws in got.items():
                values[cells[i].row, cells[i].col] = list(ws)
            attach_markers(cells, line, plains[j], got)
        elif owner is not None:
            # 짝 없는 줄은 위 행에. 붙여서 그 셀이 match가 될 때만 붙이고, 그 밖에는 미배정.
            cells = [c for c in sorted(rows[row_ids[owner]], key=lambda c: c.col) if c.text.strip()]
            placed = {i: union(x.bbox for x in values[c.row, c.col])
                      for i, c in enumerate(cells) if values.get((c.row, c.col))}
            got: dict[int, list[Word]] = {}
            for x in plains[j]:
                i = _nearest(x.bbox, placed)
                if i is not None:
                    got.setdefault(i, []).append(x)
            got = {i: ws for i, ws in got.items() if _rule(cells[i], values[cells[i].row, cells[i].col] + ws)}
            for i, ws in got.items():
                values[cells[i].row, cells[i].col] += ws
            attach_markers(cells, line, plains[j], got)

    out = []
    for c in grid:
        if not c.text.strip():
            continue
        vw = tuple(values.get((c.row, c.col), ()))
        rule = _rule(c, vw)
        out.append(MatchedCell(c.row, c.col, c.text, "match" if rule else "mismatch" if vw else "unmatched", vw,
                               tuple(markers.get((c.row, c.col), ())), rule))
    used = {id(x) for c in out for x in c.value_words + c.marker_words}
    return out, [x for x in words if id(x) not in used]
