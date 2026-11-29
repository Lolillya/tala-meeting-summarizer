"""The one error shape (contract section 2): {"error": {"code", "message", "details"}}."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    """The one error body every non-2xx response carries (contract section 2)."""

    error: ErrorBody


class ApiError(Exception):
    """Raise this from any route or dependency. `message` is shown to the user as-is."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


def error_response(
    code: str, message: str, status: int, details: dict[str, Any] | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return JSONResponse(body, status_code=status)


def unauthorized() -> ApiError:
    return ApiError(
        "UNAUTHORIZED",
        "Tala couldn't confirm this request came from the app. Restart Tala and try again.",
        401,
    )


def not_found(what: str = "that") -> ApiError:
    return ApiError("NOT_FOUND", f"Tala couldn't find {what}.", 404)


def internal_error(request_id: str) -> JSONResponse:
    return error_response(
        "INTERNAL_ERROR",
        "Something went wrong inside Tala. Your recordings and notes are safe. Try again.",
        500,
        {"request_id": request_id},
    )


_FIELD_REASONS = {
    "missing": "This is required.",
    "extra_forbidden": "This field isn't allowed.",
}


def _validation_fields(exc: RequestValidationError) -> dict[str, str]:
    # Reasons are fixed strings: the submitted value is never echoed back.
    fields: dict[str, str] = {}
    for err in exc.errors():
        loc = [str(p) for p in err["loc"]]
        key = ".".join(loc[1:] if len(loc) > 1 else loc) or "request"
        reason = _FIELD_REASONS.get(err["type"], "This value isn't valid.")
        if err["type"] == "value_error":  # raised by options.check: fixed strings only
            reason = str(err["ctx"]["error"])
        fields.setdefault(key, reason)
    return fields


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc.code, exc.message, exc.status, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(
            "VALIDATION_ERROR",
            "Some details in this request aren't valid. Check them and try again.",
            422,
            {"fields": _validation_fields(exc)},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        status = exc.status_code
        if status == 404:
            code, message = "NOT_FOUND", not_found().message
        elif status == 405:
            code, message = "METHOD_NOT_ALLOWED", "Tala doesn't support that action here."
        else:
            code, message = "BAD_REQUEST", "Tala couldn't read that request."
        resp = error_response(code, message, status)
        if exc.headers:  # 405 keeps Allow
            resp.headers.update(exc.headers)
        return resp
