"""OCR 표 HTML → 행·열 격자."""
from html.parser import HTMLParser

from extraction.records import GridCell
from extraction.text_normalizer import header_text


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells: list[GridCell] = []
        self.taken: set[tuple[int, int]] = set()  # 병합이 덮은 칸 포함
        self.row = -1
        self.col = 0
        self.in_head = False
        self.in_table = False
        self.in_row = False
        self.cell = None  # 읽는 중인 셀: [rowspan, colspan, 글 조각들]

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.in_table = True
        elif tag == "thead":
            self.in_head = True
        elif tag == "tr":
            if self.in_row:
                raise ValueError("닫히지 않은 행")
            self.in_row = True
            self.row += 1
            self.col = 0
        elif tag in ("td", "th"):
            if not self.in_row or self.cell is not None:
                raise ValueError("잘못된 셀 시작")
            a = dict(attrs)
            rs, cs = int(a.get("rowspan") or 1), int(a.get("colspan") or 1)
            if rs < 1 or cs < 1 or rs * cs > 100000:
                raise ValueError("잘못된 병합 범위")
            self.cell = [rs, cs, [], tag]

    def handle_data(self, data):
        if self.cell is not None:
            self.cell[2].append(data)

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_table = False
        elif tag == "thead":
            self.in_head = False
        elif tag == "tr":
            if self.cell is not None:
                raise ValueError("닫히지 않은 셀")
            self.in_row = False
        elif tag in ("td", "th"):
            if self.cell is None or self.cell[3] != tag:
                raise ValueError("잘못된 셀 종료")
            rs, cs, parts, _ = self.cell
            while (self.row, self.col) in self.taken:
                self.col += 1
            if any((self.row, self.col + c) in self.taken for c in range(cs)):
                raise ValueError("겹치는 병합 범위")
            self.cells.append(GridCell(self.row, self.col, "".join(parts), rs, cs, self.in_head or tag == "th"))
            self.taken.update((self.row + r, self.col + c) for r in range(rs) for c in range(cs))
            self.col += cs
            self.cell = None


def parse_table_html(html: str) -> list[GridCell]:
    """빈 셀 포함, 행·열 순. <tr>이 없으면 ValueError."""
    p = _TableParser()
    p.feed(html)
    p.close()
    if p.row < 0:
        raise ValueError("표 HTML에 <tr>이 없다")
    if p.in_row or p.cell is not None or p.in_head or p.in_table:
        raise ValueError("표 HTML이 도중에 끊겼다")
    if not any(c.text.strip() for c in p.cells):
        raise ValueError("표에 값이 있는 셀이 없다")
    if any(c.row + c.rowspan > p.row + 1 for c in p.cells):
        raise ValueError("병합 범위가 행 수를 넘는다")
    return p.cells


def column_headers(grid: list[GridCell]) -> tuple[int, dict[tuple[int, int], list[str]]]:
    """명시된 머리글과 병합 구조로 깊이를 정한다. 숫자 본문은 하위 제목으로 추정하지 않는다."""
    rows: dict[int, list[GridCell]] = {}
    for c in grid:
        rows.setdefault(c.row, []).append(c)
    depth = 1
    paths: dict[int, list[str]] = {}
    by_cell = {}
    for r in sorted(rows):
        row = rows[r]
        if r == depth:
            labels = [c for c in row if c.text.strip()]
            explicit = labels and all(c.header for c in labels)
            subdivided = any(
                sum(parent.col <= c.col < parent.col + parent.colspan for c in labels) >= 2
                for parent in rows.get(r - 1, []) if parent.colspan > 1
            )
            if explicit or (subdivided and all(any(ch.isalpha() for ch in c.text) for c in labels)):
                depth += 1
        for c in row:
            if r < depth:
                depth = max(depth, c.row + c.rowspan)
                title = header_text(c.text)
                if title:
                    for col in range(c.col, c.col + c.colspan):
                        paths.setdefault(col, []).append(title)
            by_cell[r, c.col] = paths.get(c.col, []).copy()
    return depth, by_cell


def grid_shape(cells: list[GridCell]) -> tuple[int, int]:
    """(행 수, 열 수) — 병합이 덮는 칸까지 센다."""
    return (max((c.row + c.rowspan for c in cells), default=0),
            max((c.col + c.colspan for c in cells), default=0))
