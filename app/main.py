from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app.errors import (
    ApiError,
    api_error_handler,
    api_http_error_handler,
    database_operation_handler,
    database_unavailable_handler,
    request_validation_handler,
)
from app.routers.documents import router as document_router
from app.routers.health import router as health_router
from db.connection import DatabaseOperationFailed, DatabaseUnavailable

app = FastAPI(title="KIC 대체자산 사후관리 에이전트")
app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(HTTPException, api_http_error_handler)
app.add_exception_handler(RequestValidationError, request_validation_handler)
app.add_exception_handler(DatabaseUnavailable, database_unavailable_handler)
app.add_exception_handler(DatabaseOperationFailed, database_operation_handler)
app.include_router(health_router)
app.include_router(document_router)
