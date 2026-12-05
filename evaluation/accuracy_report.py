"""Formats evaluation results as plain-text tables for the terminal."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from evaluation.field_comparison import SCORED_FIELDS

if TYPE_CHECKING:  # type-only import: the runner imports this module at runtime
    from evaluation.run_sample_evaluation import SampleResult

MAX_CELL_WIDTH = 70
# Targets from the spec's non-functional requirements, shown next to the measured values.
STATUS_ACCURACY_TARGET = Decimal(100)
OTHER_FIELD_ACCURACY_TARGET = Decimal(90)
COST_PER_DOCUMENT_TARGET_USD = Decimal("0.02")
P95_LATENCY_TARGET_SECONDS = 10.0


def build_accuracy_report(results: list[SampleResult]) -> str:
    sections = [
        _per_invoice_table(results),
        _mismatch_details(results),
        _field_accuracy_table(results),
        _cost_and_latency(results),
    ]
    return "\n\n".join(section for section in sections if section)


def _per_invoice_table(results: list[SampleResult]) -> str:
    rows = [
        [
            result.file,
            str(result.reply.status_code or "error"),
            f"{result.expected.get('status')} -> {_body_value(result, 'status')}",
            f"{sum(c.matches for c in result.comparisons)}/{len(result.comparisons)}",
            ", ".join(c.field for c in result.comparisons if not c.matches) or "-",
            ", ".join(_rejection_codes(result)) or "-",
            result.expected.get("rejection_reason") or "-",
        ]
        for result in results
    ]
    headers = [
        "File",
        "HTTP",
        "Status (expected -> actual)",
        "Fields",
        "Mismatched fields",
        "Rejection codes",
        "Expected reason",
    ]
    return "PER-INVOICE RESULTS\n" + _format_table(headers, rows)


def _mismatch_details(results: list[SampleResult]) -> str:
    lines = []
    for result in results:
        if not result.reply.succeeded:
            lines.append(f"{result.file}: request failed: {result.reply.error or 'no body'}")
            continue
        for comparison in result.comparisons:
            if not comparison.matches:
                lines.append(
                    f"{result.file} {comparison.field}: expected {_display(comparison.expected)}"
                    f" | actual {_display(comparison.actual)}"
                )
    return "MISMATCH DETAILS\n" + "\n".join(lines) if lines else "MISMATCH DETAILS\nnone"


def _field_accuracy_table(results: list[SampleResult]) -> str:
    total = len(results)
    rows = []
    for field in SCORED_FIELDS:
        correct = sum(
            comparison.matches
            for result in results
            for comparison in result.comparisons
            if comparison.field == field
        )
        percent = _percent(correct, total)
        target = STATUS_ACCURACY_TARGET if field == "status" else OTHER_FIELD_ACCURACY_TARGET
        rows.append(
            [
                field,
                f"{correct}/{total}",
                f"{percent}%",
                f">= {target}%",
                "ok" if percent >= target else "BELOW TARGET",
            ]
        )
    headers = ["Field", "Correct", "Accuracy", "Target", "Check"]
    return "ACCURACY PER FIELD\n" + _format_table(headers, rows)


def _cost_and_latency(results: list[SampleResult]) -> str:
    costs = [
        Decimal(str(result.reply.body["cost_usd"]))
        for result in results
        if result.reply.succeeded and result.reply.body is not None
    ]
    latencies = sorted(result.reply.latency_seconds for result in results)
    lines = ["COST AND LATENCY"]
    if costs:
        average_cost = sum(costs, Decimal(0)) / len(costs)
        lines.append(f"Documents with a result: {len(costs)}/{len(results)}")
        lines.append(f"Total cost:            ${sum(costs, Decimal(0)):.6f}")
        lines.append(
            f"Average cost/document: ${average_cost:.6f}"
            f"  (target <= ${COST_PER_DOCUMENT_TARGET_USD})"
            + ("" if average_cost <= COST_PER_DOCUMENT_TARGET_USD else "  ABOVE TARGET")
        )
        lines.append(
            "Note: a duplicate (HTTP 200) reports the cost stored at its first extraction."
        )
    else:
        lines.append("No successful responses: cost unknown.")
    if latencies:
        p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]
        lines.append(f"Average latency:       {sum(latencies) / len(latencies):.2f} s")
        lines.append(
            f"p95 latency:           {p95:.2f} s  (target <= {P95_LATENCY_TARGET_SECONDS:.0f} s)"
            + ("" if p95 <= P95_LATENCY_TARGET_SECONDS else "  ABOVE TARGET")
        )
        lines.append(f"Max latency:           {latencies[-1]:.2f} s")
    return "\n".join(lines)


def _rejection_codes(result: SampleResult) -> list[str]:
    body = result.reply.body or {}
    return [reason.get("code", "?") for reason in body.get("rejection_reasons") or []]


def _body_value(result: SampleResult, field: str) -> Any:
    return (result.reply.body or {}).get(field) if result.reply.succeeded else "n/a"


def _percent(correct: int, total: int) -> Decimal:
    if total == 0:
        return Decimal(0)
    return (Decimal(correct) * 100 / total).quantize(Decimal("0.1"))


def _display(value: Any) -> str:
    if isinstance(value, list):
        text = "; ".join(
            " | ".join(
                str(line.get(key)) for key in ("description", "quantity", "unit_price", "amount")
            )
            for line in value
        )
        text = f"[{len(value)} lines] {text}"
    else:
        text = repr(value) if value is None or isinstance(value, str) else str(value)
    return text if len(text) <= MAX_CELL_WIDTH * 2 else text[: MAX_CELL_WIDTH * 2 - 3] + "..."


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    cells = [headers] + [[_truncate(cell) for cell in row] for row in rows]
    widths = [max(len(row[column]) for row in cells) for column in range(len(headers))]
    separator = "-+-".join("-" * width for width in widths)
    formatted = [
        " | ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        for row in cells
    ]
    return "\n".join([formatted[0], separator, *formatted[1:]])


def _truncate(text: str) -> str:
    return text if len(text) <= MAX_CELL_WIDTH else text[: MAX_CELL_WIDTH - 3] + "..."
