"""Freeze two verified OPERF table excerpts locally. Only the pinned pages are supported."""

import json
import re
from hashlib import sha256
from html import unescape
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

from pypdf import PdfReader

DATA = Path(__file__).with_name("data")
PDF_URL = (
    "https://www.oregon.gov/treasury/invested-for-oregon/Documents/"
    "Invested-for-OR-Performance-and-Holdings/2026/OPERF-Private-Equity-Portfolio-Quarter-{}-2026.pdf"
)
OCR_URL = (
    "https://raw.githubusercontent.com/projectX-Loop/kic-backend/"
    "a30db8ab6e7d2df8d0d77d9fe0561750958acdb9/extraction/tests/fixtures/"
    "operf_2026q1_p1_table_ocr.json"
)
OCR_SHA = "2e46061ee26e42d7d6b04892e609417ced64ffc379ccffa6d2be735fd4da41b4"
PDF_SHA = {
    1: "0124f325fd117f99bb5bdfb29a140169ae33222254b970125877adc9042491fb",
    2: "70aab5af34065de8055f918a4b215061de5fcba2d7ddf2cc497b8d6383ffa763",
}
COLUMNS = [
    "Vintage Year", "Partnership", "Capital Commitment", "Total Capital Contributed",
    "Total Capital Distributed", "Fair Market Value", "Total Value Multiple", "IRR",
]


def source(url: str, digest: str) -> bytes:
    path = DATA / "sources" / url.rsplit("/", 1)[1]
    if path.exists():
        content = path.read_bytes()
    else:
        with urlopen(url, timeout=30) as response:
            content = response.read()
    if sha256(content).hexdigest() != digest:
        raise ValueError(f"원본 SHA-256 불일치 {path.name}")
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
    return content


def excerpt(quarter: int, numbers: list[int], ocr: list[str] | None = None) -> dict:
    url = PDF_URL.format(quarter)
    pdf = source(url, PDF_SHA[quarter])
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    lines = re.findall(r"^\d{4} .+$", text, re.MULTILINE)
    rows = []
    for number in numbers:
        # The selected rows all contain four amounts, a multiple and an IRR.
        vintage, rest = lines[number - 1].split(maxsplit=1)
        fund, *values = rest.rsplit(maxsplit=6)
        cells = [vintage, fund, *values]
        if ocr is not None:
            extracted = [unescape(cell) for cell in re.findall(r"<td>(.*?)</td>", ocr[number])]
            # The existing OCR omits the printed dollar signs in columns 3–6.
            extracted[2:6] = ["$" + amount for amount in extracted[2:6]]
            if extracted != cells:
                raise ValueError(f"1분기 OCR과 원문 불일치 r{number:02}")
            cells = extracted
        rows.append({"row_id": f"r{number:02}", "row": number, "cells": cells})
    return {
        "file_id": f"operf-pe-2026q{quarter}",
        "as_of": "2026-03-31" if quarter == 1 else "2026-06-30",
        "url": url,
        "sha256": PDF_SHA[quarter],
        "page": 1,
        "table": "Private Equity Portfolio",
        "columns": COLUMNS,
        "unit": "($ in millions)",
        "origin": "ocr_verified_against_pdf" if ocr else "pdf_text",
        "rows": rows,
    }


def main():
    html = json.loads(source(OCR_URL, OCR_SHA))[0]["block_content"]
    primary = excerpt(1, list(range(1, 10)), re.findall(r"<tr>(.*?)</tr>", html))
    primary["ocr"] = {"url": OCR_URL, "sha256": OCR_SHA, "restored_dollar_columns": [3, 4, 5, 6]}
    control = excerpt(2, [8])
    for name, data in [("rows.json", primary), ("isolation_rows.json", control)]:
        content = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
        (DATA / name).write_bytes(content)
        print(name, sha256(content).hexdigest())


if __name__ == "__main__":
    main()
