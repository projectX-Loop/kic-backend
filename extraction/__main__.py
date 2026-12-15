"""명령줄: python -m extraction catalog|cells."""
import argparse
import json
import logging
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from extraction.catalog_builder import build_catalog
from extraction.cell_extractor import extract_cells
from extraction.document_loader import open_pdf
from extraction.records import InputError

# 모델은 extraction/models/ 아래에 둔다(.gitignore — 저장소에 올리지 않는다)
MODEL_DIRS = {v: Path(__file__).resolve().parent / "models" / f"PaddleOCR-VL-{v}" for v in ("1.8", "1.6")}


def parse_pages(spec: str, page_count: int) -> set[int]:
    """"1-3,5" → {1,2,3,5}. 0·역순·범위 밖·숫자 아님은 InputError."""
    pages = set()
    for part in spec.split(","):
        a, dash, b = part.partition("-")
        try:
            lo = int(a)
            hi = int(b) if dash else lo
        except ValueError:
            raise InputError(f"쪽 범위 형식 오류: {spec!r}") from None
        if not 1 <= lo <= hi <= page_count:
            raise InputError(f"쪽 범위 오류: {part!r} (쪽 수 {page_count})")
        pages.update(range(lo, hi + 1))
    return pages


class _Lazy:
    """처음 쓸 때 모델을 만든다. 입력 검증에서 걸리면 모델을 올리지 않는다."""

    def __init__(self, make):
        self._make, self._obj = make, None

    def __getattr__(self, name):
        if self._obj is None:
            self._obj = self._make()
        return getattr(self._obj, name)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m extraction", description="PDF 표 추출 (1단 catalog, 2단 cells)")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("catalog", help="1단: 표 목록·이미지·원문 단어")
    c.add_argument("pdf", type=Path, help="PDF 경로")
    c.add_argument("--out", type=Path, required=True, help="출력 폴더")
    c.add_argument("--version", type=int, default=1, help="문서 버전 (기본 1)")
    c.add_argument("--as-of", help="기준일 YYYY-MM-DD")
    c.add_argument("--pages", help="표를 저장할 쪽, 예: 1-3,5")
    s = sub.add_parser("cells", help="2단: 표 셀 읽기(통째로 읽고, 본문이 원문과 어긋나면 세 조각으로, 남은 불일치 칸은 잘라서 다시 읽는다)")
    s.add_argument("doc_dir", type=Path, help="문서 출력 폴더")
    s.add_argument("--tables", help="표 id 목록, 예: p001_t0,p002_t0 (없으면 전부)")
    s.add_argument("--vl", choices=tuple(MODEL_DIRS), default="1.8", help="PaddleOCR-VL 판 (기본 1.8)")
    s.add_argument("--model-dir", type=Path, help="표 인식 모델 폴더 (없으면 --vl에 맞는 기본 폴더)")
    s.add_argument("--grid-lines", action="store_true",
                   help="처음부터 표 이미지에 행·열 격자를 그려서 읽힌다(열 밀림 방지. 열 경계는 원문 단어에서 구한다)")
    s.add_argument("--force", action="store_true", help="이미 있는 셀 결과를 다시 만든다")
    return p


def _catalog(args, detector) -> int:
    as_of = None
    if args.as_of is not None:
        try:
            as_of = date.fromisoformat(args.as_of).isoformat()
        except ValueError:
            raise InputError(f"기준일 형식 오류: {args.as_of!r} (YYYY-MM-DD)") from None
    pages = None
    if args.pages is not None:
        with open_pdf(args.pdf) as doc:
            pages = parse_pages(args.pages, doc.page_count)
    if detector is None:
        from extraction.layout_detector import LayoutDetector
        detector = _Lazy(LayoutDetector)
    out = build_catalog(args.pdf, args.out, detector, version=args.version, as_of=as_of, pages=pages)
    cat = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    print(f"{out}: 표 {len(cat['tables'])}개, 각주 {len(cat['footnotes'])}개")
    return 0


def _cells(args, reader) -> int:
    tables = args.tables.split(",") if args.tables else None
    if reader is None:
        from extraction.table_reader import TableReader
        reader = _Lazy(lambda: TableReader(args.model_dir or MODEL_DIRS[args.vl], args.vl))
    results = extract_cells(args.doc_dir, reader, tables=tables, force=args.force, grid_lines=args.grid_lines)
    print("; ".join(f"{t}: {r}" for t, r in results.items()))
    return 1 if any(r.startswith("error:") for r in results.values()) else 0


def main(argv: Sequence[str] | None = None, *, detector=None, reader=None) -> int:
    """종료 코드: 정상 0, 입력 오류 2, 2단에서 읽지 못한 표가 있으면 1."""
    args = _parser().parse_args(argv)
    try:
        return _catalog(args, detector) if args.command == "catalog" else _cells(args, reader)
    except InputError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
