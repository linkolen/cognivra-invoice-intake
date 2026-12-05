"""Per-field comparison rules between `expected.json` and an API response.

- Strings: trimmed, then exact.
- Numbers: as `Decimal`, rounded to 2 places. `expected.json` must be loaded with
  `parse_float=Decimal` so float artifacts never cause false mismatches.
- `null` matches only `null`.
- `line_items`: same number of lines, and every line equal, in order.
- `rejection_reason` is not scored (its wording may differ).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

SCORED_FIELDS = (
    "supplier_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "total",
    "tax_amount",
    "line_items",
    "status",
)
STRING_FIELDS = {"supplier_name", "invoice_number", "invoice_date", "currency", "status"}
NUMBER_FIELDS = {"total", "tax_amount"}
LINE_STRING_FIELDS = ("description",)
LINE_NUMBER_FIELDS = ("quantity", "unit_price", "amount")
TWO_PLACES = Decimal("0.01")


@dataclass(frozen=True)
class FieldComparison:
    field: str
    matches: bool
    expected: Any
    actual: Any


def compare_invoice_fields(
    expected: dict[str, Any], actual: dict[str, Any]
) -> list[FieldComparison]:
    """Compare every scored field. `actual` is an API response body (decimals as strings)."""
    return [
        FieldComparison(
            field=field,
            matches=_field_matches(field, expected.get(field), actual.get(field)),
            expected=expected.get(field),
            actual=actual.get(field),
        )
        for field in SCORED_FIELDS
    ]


def _field_matches(field: str, expected: Any, actual: Any) -> bool:
    if field in STRING_FIELDS:
        return _strings_match(expected, actual)
    if field in NUMBER_FIELDS:
        return _numbers_match(expected, actual)
    return _line_items_match(expected, actual)


def _strings_match(expected: Any, actual: Any) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    return str(expected).strip() == str(actual).strip()


def _numbers_match(expected: Any, actual: Any) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    expected_number = _to_two_places(expected)
    actual_number = _to_two_places(actual)
    return expected_number is not None and expected_number == actual_number


def _to_two_places(value: Any) -> Decimal | None:
    if isinstance(value, float):
        # Guard: a float here means expected.json was loaded without parse_float=Decimal.
        raise TypeError("Got a float: load expected.json with json.load(..., parse_float=Decimal).")
    try:
        return Decimal(str(value).strip()).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None  # an unparsable actual value is a mismatch, not a crash


def _line_items_match(expected: Any, actual: Any) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if len(expected) != len(actual):
        return False
    return all(
        all(
            _strings_match(expected_line.get(key), actual_line.get(key))
            for key in LINE_STRING_FIELDS
        )
        and all(
            _numbers_match(expected_line.get(key), actual_line.get(key))
            for key in LINE_NUMBER_FIELDS
        )
        for expected_line, actual_line in zip(expected, actual, strict=True)
    )
