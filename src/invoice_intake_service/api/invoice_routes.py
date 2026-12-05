"""HTTP endpoints only. No business logic: they translate between HTTP and the service.
Errors are raised and turned into RFC 7807 responses by `problem_details`."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from invoice_intake_service.api.api_schemas import InvoiceIntakeRequest, InvoiceResponse
from invoice_intake_service.api.problem_details import problem_openapi_response
from invoice_intake_service.api.request_context import read_request_id
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService

router = APIRouter(prefix="/v1", tags=["invoices"])


def get_invoice_intake_service(request: Request) -> InvoiceIntakeService:
    return request.app.state.invoice_intake_service


IntakeService = Annotated[InvoiceIntakeService, Depends(get_invoice_intake_service)]
RequestId = Annotated[uuid.UUID, Depends(read_request_id)]


@router.post(
    "/invoices",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": InvoiceResponse,
            "description": "Duplicate: the existing invoice, nothing new stored.",
        },
        status.HTTP_413_CONTENT_TOO_LARGE: problem_openapi_response(
            "invoice_text exceeds MAX_INVOICE_TEXT_BYTES (UTF-8). No LLM call made."
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: problem_openapi_response("Invalid request body."),
        status.HTTP_502_BAD_GATEWAY: problem_openapi_response(
            "The LLM call failed with a non-retryable error. Nothing stored."
        ),
        status.HTTP_503_SERVICE_UNAVAILABLE: problem_openapi_response(
            "LLM retries exhausted. Nothing stored. See the Retry-After header."
        ),
    },
)
def submit_invoice(
    body: InvoiceIntakeRequest,
    response: Response,
    intake_service: IntakeService,
    request_id: RequestId,
) -> InvoiceResponse:
    """Extract, validate, deduplicate and store one invoice.

    201 for a new invoice (accepted or rejected), 200 for a duplicate, 413 over the size cap,
    503 when LLM retries are exhausted, 502 on a non-retryable LLM error.
    """
    outcome = intake_service.process_invoice_text(
        request_id, body.invoice_text, body.source_filename
    )
    if not outcome.is_new:
        response.status_code = status.HTTP_200_OK
    return InvoiceResponse.from_invoice(outcome.invoice)


@router.get(
    "/invoices/{invoice_id}",
    responses={status.HTTP_404_NOT_FOUND: problem_openapi_response("No invoice with this id.")},
)
def get_invoice(invoice_id: uuid.UUID, intake_service: IntakeService) -> InvoiceResponse:
    invoice = intake_service.find_invoice(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    return InvoiceResponse.from_invoice(invoice)
