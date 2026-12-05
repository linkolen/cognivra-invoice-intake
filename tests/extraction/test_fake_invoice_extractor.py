from decimal import Decimal

import pytest

from invoice_intake_service.domain.invoice import ExtractedInvoice
from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionFailedError,
    InvoiceExtractor,
)
from tests.fakes.fake_invoice_extractor import FakeInvoiceExtractor


def test_fake_satisfies_the_protocol_and_returns_the_preset_invoice() -> None:
    preset = ExtractedInvoice(supplier_name="Acme", total=Decimal("10.00"))
    extractor: InvoiceExtractor = FakeInvoiceExtractor(extracted=preset)

    result = extractor.extract_invoice_fields("some text")

    assert result.extracted == preset
    assert result.record.cost_usd == sum(attempt.cost_usd for attempt in result.attempts)


def test_fake_raises_the_preset_error_and_records_the_call() -> None:
    extractor = FakeInvoiceExtractor(error=ExtractionFailedError("refused", attempts=[]))

    with pytest.raises(ExtractionFailedError):
        extractor.extract_invoice_fields("some text")
    assert extractor.received_texts == ["some text"]
