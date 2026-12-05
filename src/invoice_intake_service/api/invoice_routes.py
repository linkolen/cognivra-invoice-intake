"""HTTP endpoints only. No business logic: they translate between HTTP and the service."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from invoice_intake_service.api.api_schemas import (
    InvoiceIntakeRequest,
    InvoiceResponse,
)
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService

router = APIRouter(prefix="/v1", tags=["invoices"])


def get_invoice_intake_service(request: Request) -> InvoiceIntakeService:
    return request.app.state.invoice_intake_service


IntakeService = Annotated[InvoiceIntakeService, Depends(get_invoice_intake_service)]


@router.post(
    "/invoices",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": InvoiceResponse,
            "description": "Duplicate: the existing invoice, nothing new stored.",
        },
    },
)
def submit_invoice(
    body: InvoiceIntakeRequest, response: Response, intake_service: IntakeService
) -> InvoiceResponse:
    """Extract, validate, deduplicate and store one invoice.

    201 for a new invoice (accepted or rejected), 200 for a duplicate.
    """
    outcome = intake_service.process_invoice_text(
        uuid.uuid4(), body.invoice_text, body.source_filename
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
