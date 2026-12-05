import importlib
import json
import logging
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.main import create_app
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from invoice_intake_service.structured_logging import JsonLogFormatter
from tests.fakes.fake_invoice_extractor import FakeInvoiceExtractor
from tests.services.test_invoice_intake_service import build_extracted

LOGGING_CONFIG = Path(__file__).resolve().parents[1] / "logging_config.json"


def format_record(**extra: object) -> dict[str, object]:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "an_event", None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(JsonLogFormatter().format(record))


def test_log_line_is_json_with_allowed_fields() -> None:
    entry = format_record(request_id="r-1", cost_usd=Decimal("0.008000"), attempt_number=2)

    assert entry["message"] == "an_event"
    assert entry["level"] == "INFO"
    assert entry["request_id"] == "r-1"
    assert entry["cost_usd"] == "0.008000"  # Decimal as an exact string
    assert entry["attempt_number"] == 2
    assert "timestamp" in entry


def test_fields_outside_the_allow_list_are_never_written() -> None:
    entry = format_record(invoice_text="RAW INVOICE", supplier_name="Acme", request_id="r-1")

    assert "invoice_text" not in entry
    assert "supplier_name" not in entry
    assert "RAW INVOICE" not in json.dumps(entry)


def test_exceptions_are_logged_without_their_message() -> None:
    try:
        raise ValueError("message quoting RAW INVOICE content")
    except ValueError:
        record = logging.LogRecord(
            "test", logging.ERROR, __file__, 1, "unhandled_error", None, sys.exc_info()
        )
    entry = json.loads(JsonLogFormatter().format(record))

    assert entry["exception_type"] == "ValueError"
    assert any("in test_exceptions_are_logged_without_their_message" in f for f in entry["stack"])
    assert "RAW INVOICE" not in json.dumps(entry)


def test_uvicorn_log_config_uses_the_json_formatter() -> None:
    config = json.loads(LOGGING_CONFIG.read_text())
    module_name, class_name = config["formatters"]["json"]["()"].rsplit(".", 1)

    assert getattr(importlib.import_module(module_name), class_name) is JsonLogFormatter
    assert config["root"]["handlers"] == ["stdout"]
    assert config["loggers"]["uvicorn.access"]["propagate"] is False


def test_a_request_logs_json_events_and_never_the_invoice_text(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw_text = "UNIQUE-RAW-INVOICE-TEXT-7f3a Acme Supplies Ltd total 165.00"
    service = InvoiceIntakeService(FakeInvoiceExtractor(build_extracted()), session_factory)
    client = TestClient(create_app(database_engine, service))
    caplog.set_level(logging.DEBUG)

    response = client.post("/v1/invoices", json={"invoice_text": raw_text})

    lines = [JsonLogFormatter().format(record) for record in caplog.records]
    entries = [json.loads(line) for line in lines]
    by_message = {entry["message"]: entry for entry in entries}
    request_id = response.headers["x-request-id"]
    assert by_message["extraction_attempt"]["request_id"] == request_id
    assert by_message["extraction_attempt"]["attempt_number"] == 1
    processed = by_message["invoice_processed"]
    assert processed["invoice_id"] == response.json()["invoice_id"]
    assert {"llm_model", "prompt_version", "input_tokens", "output_tokens", "cost_usd"} <= set(
        processed
    )
    completed = by_message["request_completed"]
    assert (completed["status_code"], completed["path"]) == (201, "/v1/invoices")
    assert "duration_ms" in completed
    all_output = "\n".join(lines)
    assert "UNIQUE-RAW-INVOICE-TEXT-7f3a" not in all_output
    assert "Acme Supplies" not in all_output
