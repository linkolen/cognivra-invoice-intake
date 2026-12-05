"""RFC 7807 error responses (`application/problem+json`) for every error the API returns.

Body: `type`, `title`, `status`, `detail`, `request_id` (+ `errors` for validation failures).
Bodies never echo the request input, so invoice text cannot leak into error responses.
"""

import logging
import math
import uuid
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from invoice_intake_service.api.request_context import REQUEST_ID_HEADER
from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.services.invoice_intake_service import InvoiceTextTooLargeError

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"
GENERIC_PROBLEM_TYPE = "about:blank"
EXTRACTION_UNAVAILABLE_TYPE = "urn:invoice-intake:problem:extraction-unavailable"
EXTRACTION_FAILED_TYPE = "urn:invoice-intake:problem:extraction-failed"
INVOICE_TEXT_TOO_LARGE_TYPE = "urn:invoice-intake:problem:invoice-text-too-large"


class ProblemDetails(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    request_id: uuid.UUID


def problem_response(
    request: Request,
    status_code: int,
    detail: str,
    problem_type: str = GENERIC_PROBLEM_TYPE,
    title: str | None = None,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id = _request_id_of(request)
    body = ProblemDetails(
        type=problem_type,
        title=title or HTTPStatus(status_code).phrase,
        status=status_code,
        detail=detail,
        request_id=request_id,
    ).model_dump(mode="json")
    body.update(extensions or {})
    # Set here too: a 500 is answered outside the middleware that normally adds it.
    all_headers = {REQUEST_ID_HEADER: str(request_id), **(headers or {})}
    return JSONResponse(
        status_code=status_code, content=body, headers=all_headers, media_type=PROBLEM_MEDIA_TYPE
    )


def _request_id_of(request: Request) -> uuid.UUID:
    request_id = getattr(request.state, "request_id", None)
    if request_id is None:
        request_id = request.state.request_id = uuid.uuid4()
    return request_id


async def _handle_http_exception(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, StarletteHTTPException)
    detail = error.detail if isinstance(error.detail, str) else HTTPStatus(error.status_code).phrase
    return problem_response(request, error.status_code, detail, headers=error.headers)


async def _handle_validation_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    # Location, message and type only: FastAPI's default also echoes the input value.
    errors = [
        {"loc": list(detail["loc"]), "msg": detail["msg"], "type": detail["type"]}
        for detail in error.errors()
    ]
    return problem_response(
        request, 422, "The request body is invalid.", extensions={"errors": errors}
    )


async def _handle_extraction_unavailable(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ExtractionUnavailableError)
    return problem_response(
        request,
        503,
        "Invoice extraction is temporarily unavailable. Nothing was stored. Retry later.",
        problem_type=EXTRACTION_UNAVAILABLE_TYPE,
        title="Extraction unavailable",
        headers={"Retry-After": str(math.ceil(error.retry_after_seconds))},
    )


async def _handle_extraction_failed(request: Request, error: Exception) -> JSONResponse:
    return problem_response(
        request,
        502,
        "Invoice extraction failed with a non-retryable error. Nothing was stored.",
        problem_type=EXTRACTION_FAILED_TYPE,
        title="Extraction failed",
    )


async def _handle_invoice_text_too_large(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, InvoiceTextTooLargeError)
    return problem_response(
        request,
        413,
        f"invoice_text is {error.actual_bytes} bytes (UTF-8); the limit is {error.max_bytes}.",
        problem_type=INVOICE_TEXT_TOO_LARGE_TYPE,
        title="Invoice text too large",
    )


async def _handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    # Details stay in the logs; the client gets the request_id to quote.
    response = problem_response(request, 500, "An unexpected error occurred.")
    logger.error(
        "unhandled_error",
        exc_info=error,
        extra={"request_id": request.state.request_id, "error_type": type(error).__name__},
    )
    return response


def register_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(ExtractionUnavailableError, _handle_extraction_unavailable)
    app.add_exception_handler(ExtractionFailedError, _handle_extraction_failed)
    app.add_exception_handler(InvoiceTextTooLargeError, _handle_invoice_text_too_large)
    app.add_exception_handler(Exception, _handle_unexpected_error)


def problem_openapi_response(description: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {PROBLEM_MEDIA_TYPE: {"schema": ProblemDetails.model_json_schema()}},
    }
