"""Entry point of the evaluation command: `python -m evaluation.run_sample_evaluation`.

POSTs every sample invoice to the running API (the real path, database included), compares each
response with `expected.json`, and prints the report. On a re-run, duplicates return the stored
result (200); reset the database with `docker compose down -v` for a fresh extraction.

Environment: `INTAKE_API_BASE_URL` (required), `SAMPLES_DIRECTORY` (default `/samples`).
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from evaluation.field_comparison import SCORED_FIELDS, FieldComparison, compare_invoice_fields

# Worst case per invoice: 3 attempts x 60 s timeout plus backoff. Above that, something is stuck.
REQUEST_TIMEOUT_SECONDS = 300
DEFAULT_SAMPLES_DIRECTORY = "/samples"


@dataclass(frozen=True)
class ApiReply:
    status_code: int  # 0 when the API could not be reached
    body: dict[str, Any] | None
    latency_seconds: float
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status_code in (200, 201) and self.body is not None


@dataclass(frozen=True)
class SampleResult:
    file: str
    expected: dict[str, Any]
    reply: ApiReply
    comparisons: list[FieldComparison]


PostInvoice = Callable[[str, str], ApiReply]


def load_expected_results(samples_directory: Path) -> list[dict[str, Any]]:
    with (samples_directory / "expected.json").open(encoding="utf-8") as expected_file:
        return json.load(expected_file, parse_float=Decimal)


def run_sample_evaluation(samples_directory: Path, post_invoice: PostInvoice) -> list[SampleResult]:
    results = []
    for expected in load_expected_results(samples_directory):
        file_name = expected["file"]
        invoice_text = (samples_directory / "invoices" / file_name).read_text(encoding="utf-8")
        reply = post_invoice(invoice_text, file_name)
        results.append(
            SampleResult(
                file=file_name,
                expected=expected,
                reply=reply,
                comparisons=_compare(expected, reply),
            )
        )
    return results


def _compare(expected: dict[str, Any], reply: ApiReply) -> list[FieldComparison]:
    if reply.succeeded and reply.body is not None:
        return compare_invoice_fields(expected, reply.body)
    # A failed request scores zero on every field, even where the expected value is null.
    return [
        FieldComparison(field=field, matches=False, expected=expected.get(field), actual=None)
        for field in SCORED_FIELDS
    ]


def post_invoice_over_http(base_url: str) -> PostInvoice:
    invoices_url = base_url.rstrip("/") + "/v1/invoices"

    def post_invoice(invoice_text: str, source_filename: str) -> ApiReply:
        payload = json.dumps({"invoice_text": invoice_text, "source_filename": source_filename})
        request = urllib.request.Request(
            invoices_url,
            data=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started_at = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                body = json.loads(response.read())
                return ApiReply(response.status, body, time.perf_counter() - started_at)
        except urllib.error.HTTPError as error:
            return ApiReply(
                error.code,
                None,
                time.perf_counter() - started_at,
                error=error.read().decode("utf-8", errors="replace")[:300],
            )
        except (urllib.error.URLError, TimeoutError) as error:
            return ApiReply(0, None, time.perf_counter() - started_at, error=str(error))

    return post_invoice


def main() -> int:
    # Read directly from the environment: the evaluator needs no API key or database URL,
    # which the service's Settings class requires.
    base_url = os.environ.get("INTAKE_API_BASE_URL")
    if not base_url:
        print("INTAKE_API_BASE_URL is not set.", file=sys.stderr)
        return 2
    samples_directory = Path(os.environ.get("SAMPLES_DIRECTORY", DEFAULT_SAMPLES_DIRECTORY))
    results = run_sample_evaluation(samples_directory, post_invoice_over_http(base_url))
    for result in results:
        matched = sum(comparison.matches for comparison in result.comparisons)
        print(f"{result.file}: HTTP {result.reply.status_code}, {matched}/{len(SCORED_FIELDS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
