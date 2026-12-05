"""The evaluation runner and report, against a fake API built from `expected.json`, and the
real HTTP POST code against a local stdlib server. No LLM and no external network."""

import json
import threading
from collections.abc import Iterator
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from evaluation.accuracy_report import build_accuracy_report
from evaluation.run_sample_evaluation import (
    ApiReply,
    load_expected_results,
    main,
    post_invoice_over_http,
    run_sample_evaluation,
)

SAMPLES_DIRECTORY = Path(__file__).resolve().parents[2] / "samples_v0.1"
REJECTION_CODES = {
    "Line items plus tax do not add up to the stated total.": "TOTALS_MISMATCH",
    "Invoice date is not a valid date.": "INVALID_INVOICE_DATE",
    "Required field missing: invoice number.": "MISSING_INVOICE_NUMBER",
}


def _as_api_string(value: Any) -> str | None:
    return None if value is None else f"{Decimal(value):.2f}"


def perfect_api_body(expected: dict[str, Any]) -> dict[str, Any]:
    """What a perfectly accurate API would answer for this sample."""
    reason = expected["rejection_reason"]
    return {
        "invoice_id": "00000000-0000-0000-0000-000000000000",
        "status": expected["status"],
        "rejection_reasons": [{"code": REJECTION_CODES[reason], "message": reason, "detail": {}}]
        if reason
        else [],
        "supplier_name": expected["supplier_name"],
        "invoice_number": expected["invoice_number"],
        "invoice_date": expected["invoice_date"],
        "currency": expected["currency"],
        "total": _as_api_string(expected["total"]),
        "tax_amount": _as_api_string(expected["tax_amount"]),
        "line_items": [
            {
                "position": position,
                "description": line["description"],
                "quantity": str(line["quantity"]),
                "unit_price": _as_api_string(line["unit_price"]),
                "amount": _as_api_string(line["amount"]),
            }
            for position, line in enumerate(expected["line_items"], start=1)
        ],
        "cost_usd": "0.008000",
    }


def accuracy_rows(report: str) -> dict[str, list[str]]:
    """Field -> [correct, accuracy, target, check] from the ACCURACY PER FIELD table."""
    table = report.split("ACCURACY PER FIELD\n")[1].split("\n\n")[0].splitlines()[2:]
    return {cells[0]: cells[1:] for cells in ([c.strip() for c in row.split("|")] for row in table)}


class FakeApi:
    """Answers from expected.json, optionally with injected faults per file."""

    def __init__(self, overrides: dict[str, dict[str, Any]] | None = None,
                 failures: dict[str, int] | None = None) -> None:  # fmt: skip
        self._expected = {e["file"]: e for e in load_expected_results(SAMPLES_DIRECTORY)}
        self._overrides = overrides or {}
        self._failures = failures or {}
        self.posted: list[tuple[str, str]] = []

    def __call__(self, invoice_text: str, source_filename: str) -> ApiReply:
        self.posted.append((source_filename, invoice_text))
        if source_filename in self._failures:
            return ApiReply(self._failures[source_filename], None, 0.5, error="fake failure")
        body = perfect_api_body(self._expected[source_filename])
        body.update(self._overrides.get(source_filename, {}))
        return ApiReply(201, body, 2.0)


def test_all_ten_samples_are_posted_with_their_text_and_file_name() -> None:
    fake_api = FakeApi()

    run_sample_evaluation(SAMPLES_DIRECTORY, fake_api)

    posted_files = [file_name for file_name, _ in fake_api.posted]
    assert posted_files == [f"invoice_{number:02d}.txt" for number in range(1, 11)]
    first_text = (SAMPLES_DIRECTORY / "invoices" / "invoice_01.txt").read_text()
    assert fake_api.posted[0][1] == first_text


def test_a_perfect_api_scores_100_percent_on_every_field() -> None:
    results = run_sample_evaluation(SAMPLES_DIRECTORY, FakeApi())

    assert all(c.matches for result in results for c in result.comparisons)
    report = build_accuracy_report(results)
    rows = accuracy_rows(report)
    assert list(rows) == ["supplier_name", "invoice_number", "invoice_date", "currency", "total",
                          "tax_amount", "line_items", "status"]  # fmt: skip
    assert all(cells[:2] == ["10/10", "100.0%"] for cells in rows.values())
    assert "MISMATCH DETAILS\nnone" in report
    assert "BELOW TARGET" not in report


def test_report_shows_mismatches_failures_cost_and_latency() -> None:
    fake_api = FakeApi(
        overrides={"invoice_04.txt": {"status": "accepted", "rejection_reasons": []},
                   "invoice_01.txt": {"total": "1842.40"}},
        failures={"invoice_09.txt": 503},
    )  # fmt: skip

    results = run_sample_evaluation(SAMPLES_DIRECTORY, fake_api)
    report = build_accuracy_report(results)

    by_file = {result.file: result for result in results}
    # A failed request scores zero, even on invoice_number whose expected value is null.
    assert not any(c.matches for c in by_file["invoice_09.txt"].comparisons)
    rows = accuracy_rows(report)
    assert rows["status"] == ["8/10", "80.0%", ">= 100%", "BELOW TARGET"]
    assert rows["total"] == ["8/10", "80.0%", ">= 90%", "BELOW TARGET"]
    assert rows["supplier_name"] == ["9/10", "90.0%", ">= 90%", "ok"]
    assert "invoice_01.txt total: expected 1842.3 | actual '1842.40'" in report
    assert "invoice_09.txt: request failed: fake failure" in report
    assert "Documents with a result: 9/10" in report
    assert "Average cost/document: $0.008000" in report
    assert "Total cost:            $0.072000" in report
    assert "Average latency:" in report and "p95 latency:" in report


def test_report_prints_rejection_codes_next_to_expected_reasons() -> None:
    report = build_accuracy_report(run_sample_evaluation(SAMPLES_DIRECTORY, FakeApi()))

    invoice_07_row = next(line for line in report.splitlines() if line.startswith("invoice_07"))
    assert "INVALID_INVOICE_DATE" in invoice_07_row
    assert "Invoice date is not a valid date." in invoice_07_row


# Real HTTP code path against a local server


class _LocalApiHandler(BaseHTTPRequestHandler):
    reply_status = 201

    def do_POST(self) -> None:
        request_body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        payload = {"echo_filename": request_body["source_filename"], "cost_usd": "0.001000"}
        self.send_response(self.reply_status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def local_api_url() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _LocalApiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_http_post_returns_status_body_and_latency(local_api_url: str) -> None:
    _LocalApiHandler.reply_status = 201

    reply = post_invoice_over_http(local_api_url + "/")("text", "invoice_01.txt")

    assert reply.status_code == 201
    assert reply.body == {"echo_filename": "invoice_01.txt", "cost_usd": "0.001000"}
    assert reply.latency_seconds > 0
    assert reply.succeeded


def test_http_error_status_is_reported_not_raised(local_api_url: str) -> None:
    _LocalApiHandler.reply_status = 503

    reply = post_invoice_over_http(local_api_url)("text", "invoice_01.txt")

    assert reply.status_code == 503
    assert not reply.succeeded
    assert reply.error


def test_unreachable_api_is_status_zero() -> None:
    reply = post_invoice_over_http("http://127.0.0.1:1")("text", "invoice_01.txt")

    assert reply.status_code == 0
    assert not reply.succeeded


def test_main_requires_the_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INTAKE_API_BASE_URL", raising=False)

    assert main() == 2
