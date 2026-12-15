"""OCR 표 HTML → 행·열 격자."""
from html.parser import HTMLParser

from extraction.records import GridCell


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells: list[GridCell] = []
        self.taken: set[tuple[int, int]] = set()  # 병합이 덮은 칸 포함
        self.row = -1
        self.col = 0
        self.cell = None  # 읽는 중인 셀: [rowspan, colspan, 글 조각들]

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row += 1
            self.col = 0
        elif tag in ("td", "th") and self.row >= 0:
            a = dict(attrs)
            self.cell = [int(a.get("rowspan") or 1), int(a.get("colspan") or 1), []]

    def handle_data(self, data):
        if self.cell is not None:
            self.cell[2].append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            rs, cs, parts = self.cell
            while (self.row, self.col) in self.taken:
                self.col += 1
            self.cells.append(GridCell(self.row, self.col, "".join(parts), rs, cs))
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
    return p.cells


def grid_shape(cells: list[GridCell]) -> tuple[int, int]:
    """(행 수, 열 수) — 병합이 덮는 칸까지 센다."""
    return (max((c.row + c.rowspan for c in cells), default=0),
            max((c.col + c.colspan for c in cells), default=0))
