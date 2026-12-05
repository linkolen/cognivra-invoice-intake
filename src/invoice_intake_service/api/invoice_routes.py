"""HTTP endpoints only. No business logic: they translate between HTTP and the service."""

import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from invoice_intake_service.api.api_schemas import (
    ErrorResponse,
    InvoiceIntakeRequest,
    InvoiceResponse,
)
from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService

router = APIRouter(prefix="/v1", tags=["invoices"])


def get_invoice_intake_service(request: Request) -> InvoiceIntakeService:
    return request.app.state.invoice_intake_service


IntakeService = Annotated[InvoiceIntakeService, Depends(get_invoice_intake_service)]


@router.post(
    "/invoices",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": InvoiceResponse,
            "description": "Duplicate: the existing invoice, nothing new stored.",
        },
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "The LLM call failed with a non-retryable error. Nothing stored.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "LLM retries exhausted. Nothing stored. See the Retry-After header.",
        },
    },
)
def submit_invoice(
    body: InvoiceIntakeRequest, response: Response, intake_service: IntakeService
) -> InvoiceResponse | JSONResponse:
    """Extract, validate, deduplicate and store one invoice.

    201 for a new invoice (accepted or rejected), 200 for a duplicate,
    503 when LLM retries are exhausted, 502 on a non-retryable LLM error.
    """
    request_id = uuid.uuid4()
    try:
        outcome = intake_service.process_invoice_text(
            request_id, body.invoice_text, body.source_filename
        )
    except ExtractionUnavailableError as error:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Invoice extraction is temporarily unavailable. Retry later.",
            request_id,
            headers={"Retry-After": str(math.ceil(error.retry_after_seconds))},
        )
    except ExtractionFailedError:
        return _error_response(
            status.HTTP_502_BAD_GATEWAY,
            "Invoice extraction failed with a non-retryable error.",
            request_id,
        )
    if not outcome.is_new:
        response.status_code = status.HTTP_200_OK
    return InvoiceResponse.from_invoice(outcome.invoice)


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: uuid.UUID, intake_service: IntakeService) -> InvoiceResponse:
    invoice = intake_service.find_invoice(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    return InvoiceResponse.from_invoice(invoice)


def _error_response(
    status_code: int,
    detail: str,
    request_id: uuid.UUID,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(detail=detail, request_id=request_id)
    return JSONResponse(
        status_code=status_code, content=body.model_dump(mode="json"), headers=headers
    )
