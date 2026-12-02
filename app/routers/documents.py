from datetime import date
from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Path, Response, UploadFile
from pydantic import BaseModel
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.errors import ApiError, ErrorBody
from app.repositories.documents import get_document, get_document_content, save_document

MAX_PDF_SIZE = 20 * 1024 * 1024
MAX_SERIES_KEY_LENGTH = 128
ERROR_RESPONSES = {code: {"model": ErrorBody} for code in (422, 500, 503)}
router = APIRouter(prefix="/api/v1/documents", tags=["documents"], responses=ERROR_RESPONSES)


class DocumentReceipt(BaseModel):
    file_id: str
    sha256: str


class DocumentMetadata(DocumentReceipt):
    series_key: str
    as_of_date: date | None


def parse_file_id(file_id: Annotated[str, Path(pattern=r"^[1-9][0-9]{0,18}$")]) -> int:
    value = int(file_id)
    if value >= 2**63:
        raise ApiError(422, "INVALID_REQUEST", "문서 판본 ID의 형식을 확인해 주세요.")
    return value


FileId = Annotated[int, Depends(parse_file_id)]


def is_readable_pdf(content: bytes) -> bool:
    if not content.startswith(b"%PDF-"):
        return False

    try:
        reader = PdfReader(BytesIO(content), strict=True)
        return not reader.is_encrypted and len(reader.pages) > 0
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        # Malformed object and page trees can raise Python errors during parsing.
        return False


@router.post(
    "",
    status_code=201,
    responses={
        200: {"model": DocumentReceipt},
        400: {"model": ErrorBody},
        413: {"model": ErrorBody},
    },
)
def upload_document(
    response: Response,
    series_key: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> DocumentReceipt:
    series_key = series_key.strip()
    if not (0 < len(series_key) <= MAX_SERIES_KEY_LENGTH) or "\x00" in series_key:
        raise ApiError(422, "INVALID_REQUEST", "계열 키는 공백을 제외하고 1~128자여야 합니다.")

    if file.size is not None and file.size > MAX_PDF_SIZE:
        raise ApiError(413, "FILE_TOO_LARGE", "PDF 파일 한도는 20 MiB입니다.")
    content = file.file.read(MAX_PDF_SIZE + 1)
    if len(content) > MAX_PDF_SIZE:
        raise ApiError(413, "FILE_TOO_LARGE", "PDF 파일 한도는 20 MiB입니다.")
    if not is_readable_pdf(content):
        raise ApiError(422, "INVALID_PDF", "읽을 수 있는 암호화되지 않은 PDF를 올려 주세요.")

    file_id, digest, created = save_document(series_key, content)
    response.status_code = 201 if created else 200
    return DocumentReceipt(file_id=str(file_id), sha256=digest)


@router.get("/{file_id}", responses={404: {"model": ErrorBody}})
def document_metadata(file_id: FileId) -> DocumentMetadata:
    document = get_document(file_id)
    if document is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "문서 판본을 찾을 수 없습니다.")

    return DocumentMetadata(
        file_id=str(document.file_id),
        series_key=document.series_key,
        sha256=document.sha256,
        as_of_date=document.as_of_date,
    )


class PdfResponse(Response):
    media_type = "application/pdf"


@router.get(
    "/{file_id}/content",
    response_class=PdfResponse,
    responses={
        200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}},
        404: {"model": ErrorBody},
    },
)
def document_content(file_id: FileId) -> PdfResponse:
    content = get_document_content(file_id)
    if content is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "문서 판본을 찾을 수 없습니다.")
    return PdfResponse(content=content)
