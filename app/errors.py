from fastapi import Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from db.connection import DatabaseOperationFailed, DatabaseUnavailable


class ErrorBody(BaseModel):
    code: str
    message: str


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = ErrorBody(code=code, message=message)


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.body.model_dump())


async def request_validation_handler(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    body = ErrorBody(code="INVALID_REQUEST", message="요청 필드와 형식을 확인해 주세요.")
    return JSONResponse(status_code=422, content=body.model_dump())


async def api_http_error_handler(request: Request, exc: HTTPException) -> Response:
    if exc.status_code == 400:
        body = ErrorBody(code="INVALID_REQUEST", message="요청 본문의 형식을 확인해 주세요.")
        return JSONResponse(status_code=400, content=body.model_dump())
    return await http_exception_handler(request, exc)


async def database_unavailable_handler(_request: Request, _exc: DatabaseUnavailable) -> JSONResponse:
    body = ErrorBody(code="DATABASE_UNAVAILABLE", message="문서 저장소에 연결할 수 없습니다.")
    return JSONResponse(status_code=503, content=body.model_dump())


async def database_operation_handler(_request: Request, _exc: DatabaseOperationFailed) -> JSONResponse:
    body = ErrorBody(code="INTERNAL_ERROR", message="문서 저장소에서 요청을 처리하지 못했습니다.")
    return JSONResponse(status_code=500, content=body.model_dump())
