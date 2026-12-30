"""모든 오류를 같은 모양의 한국어 안내로 바꾼다.

{"error": {"code": "empty_posting", "message": "채용공고 내용을 넣어 주세요."}}

FastAPI의 기본 오류는 영어이고 입력한 값을 그대로 돌려준다.
공고나 계약서가 오류나 로그에 섞이지 않게 여기서 정한 문구만 보낸다.
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

log = logging.getLogger("app")

# 값이 빠졌거나 형식이 틀렸을 때, 어느 칸이 문제인지에 따라 보낼 안내
FIELD_ERRORS = {
    "posting": ("invalid_posting", "채용공고 내용을 넣어 주세요."),
    "contract": ("invalid_contract", "근로계약서 내용을 넣어 주세요."),
    "resume": ("invalid_resume", "자기소개서 내용을 넣어 주세요."),
    "company_size": ("invalid_company_size", "회사 규모를 다시 골라 주세요."),
    "history": ("invalid_history", "앞 대화를 읽지 못했어요. 새로 비교한 뒤 다시 물어봐 주세요."),
    "question": ("invalid_question", "질문을 적어 주세요."),
}
INVALID_REQUEST = ("invalid_request", "보낸 내용의 형식이 맞지 않아요.")
HTTP_ERRORS = {
    404: ("not_found", "없는 주소예요."),
    405: ("method_not_allowed", "이 주소에서 쓸 수 없는 요청 방식이에요."),
}
SERVER_ERROR = ("server_error", "서버에 문제가 생겼어요. 잠시 뒤 다시 시도해 주세요.")


class ApiError(Exception):
    """화면에 안내할 오류. message에는 사용자가 넣은 글을 쓰지 않는다."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code, self.code, self.message = status_code, code, message


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status_code)


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message)


async def _invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    for error in exc.errors():
        for part in error["loc"]:
            if part in FIELD_ERRORS:
                return error_response(400, *FIELD_ERRORS[part])
    return error_response(400, *INVALID_REQUEST)


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    fallback = INVALID_REQUEST if exc.status_code < 500 else SERVER_ERROR
    return error_response(exc.status_code, *HTTP_ERRORS.get(exc.status_code, fallback))


async def _hide_unexpected_error(request: Request, call_next):
    # 처리하지 못한 오류를 그냥 두면 오류 문구가 로그에 통째로 남는다.
    # 그 안에 문서 내용이 있을 수 있어 오류의 종류만 남긴다.
    try:
        return await call_next(request)
    except Exception as exc:
        log.error("예상하지 못한 오류: %s", type(exc).__name__)
        return error_response(500, *SERVER_ERROR)


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _invalid_input)
    app.add_exception_handler(HTTPException, _http_error)
    app.middleware("http")(_hide_unexpected_error)
