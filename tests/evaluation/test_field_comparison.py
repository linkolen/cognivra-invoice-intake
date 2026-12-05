import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from evaluation.field_comparison import SCORED_FIELDS, compare_invoice_fields
from evaluation.run_sample_evaluation import load_expected_results

SAMPLES_DIRECTORY = Path(__file__).resolve().parents[2] / "samples_v0.1"


def matches_by_field(expected: dict[str, Any], actual: dict[str, Any]) -> dict[str, bool]:
    return {c.field: c.matches for c in compare_invoice_fields(expected, actual)}


def field_matches(field: str, expected_value: Any, actual_value: Any) -> bool:
    return matches_by_field({field: expected_value}, {field: actual_value})[field]


def test_every_scored_field_is_compared() -> None:
    comparisons = compare_invoice_fields({}, {})

    assert [c.field for c in comparisons] == list(SCORED_FIELDS)
    assert "rejection_reason" not in SCORED_FIELDS


# Strings


@pytest.mark.parametrize(
    ("expected", "actual", "matches"),
    [
        ("Acme Ltd", "Acme Ltd", True),
        ("Acme Ltd", "  Acme Ltd \n", True),  # trimmed
        ("Acme Ltd", "acme ltd", False),  # exact after trimming
        ("Acme Ltd", "Acme  Ltd", False),  # inner whitespace is not collapsed
        (None, None, True),
        (None, "", False),  # null matches only null
        ("", None, False),
    ],
)
def test_strings_are_trimmed_then_exact(expected: Any, actual: Any, matches: bool) -> None:
    assert field_matches("supplier_name", expected, actual) is matches


def test_invoice_date_and_status_compare_as_strings() -> None:
    assert field_matches("invoice_date", "2026-10-05", "2026-10-05")
    assert not field_matches("invoice_date", "2026-10-05", "2026-05-10")
    assert field_matches("invoice_date", None, None)
    assert field_matches("status", "rejected", "rejected")
    assert not field_matches("status", "rejected", "accepted")


# Numbers


@pytest.mark.parametrize(
    ("expected", "actual", "matches"),
    [
        (Decimal("1842.3"), "1842.30", True),
        (Decimal("0.0"), "0.00", True),
        (Decimal("0.0"), "0", True),
        (320824, "320824.00", True),
        (Decimal("-50.0"), "-50.00", True),
        (Decimal("16.1"), "16.104", True),  # compared at 2 places
        (Decimal("1842.3"), "1842.31", False),
        (Decimal("1842.3"), "-1842.30", False),
        (Decimal("0.0"), None, False),  # null matches only null
        (None, "0.00", False),
        (None, None, True),
        (Decimal("1842.3"), "1,842.30", False),  # unparsable actual is a mismatch, not a crash
        (Decimal("1842.3"), "abc", False),
    ],
)
def test_numbers_compare_as_decimal_at_two_places(
    expected: Any, actual: Any, matches: bool
) -> None:
    assert field_matches("total", expected, actual) is matches


def test_a_float_expected_value_is_refused() -> None:
    with pytest.raises(TypeError, match="parse_float=Decimal"):
        field_matches("total", 1842.3, "1842.30")


def test_expected_json_is_loaded_without_floats() -> None:
    expected = load_expected_results(SAMPLES_DIRECTORY)

    first = expected[0]
    assert isinstance(first["total"], Decimal)
    assert isinstance(first["line_items"][0]["unit_price"], Decimal)
    # The raw file read with plain json.load would give floats; ours never does.
    assert isinstance(
        json.loads((SAMPLES_DIRECTORY / "expected.json").read_text())[0]["total"], float
    )


# Line items


EXPECTED_LINES = [
    {"description": "Widget", "quantity": 2,
     "unit_price": Decimal("50.0"), "amount": Decimal("100.0")},
    {"description": "Discount", "quantity": 1,
     "unit_price": Decimal("-5.0"), "amount": Decimal("-5.0")},
]  # fmt: skip
ACTUAL_LINES = [
    {"position": 1, "description": " Widget ", "quantity": "2",
     "unit_price": "50.00", "amount": "100.00"},
    {"position": 2, "description": "Discount", "quantity": "1",
     "unit_price": "-5.00", "amount": "-5.00"},
]  # fmt: skip


def test_line_items_match_when_every_line_matches_in_order() -> None:
    assert field_matches("line_items", EXPECTED_LINES, ACTUAL_LINES)


def test_line_items_in_another_order_do_not_match() -> None:
    assert not field_matches("line_items", EXPECTED_LINES, list(reversed(ACTUAL_LINES)))


def test_a_missing_or_extra_line_does_not_match() -> None:
    assert not field_matches("line_items", EXPECTED_LINES, ACTUAL_LINES[:1])
    assert not field_matches("line_items", EXPECTED_LINES, [*ACTUAL_LINES, ACTUAL_LINES[0]])


@pytest.mark.parametrize("key", ["description", "quantity", "unit_price", "amount"])
def test_one_wrong_value_in_one_line_fails_the_whole_field(key: str) -> None:
    wrong_lines = [dict(line) for line in ACTUAL_LINES]
    wrong_lines[1][key] = "999" if key != "description" else "Other"

    assert not field_matches("line_items", EXPECTED_LINES, wrong_lines)


def test_empty_line_lists_match() -> None:
    assert field_matches("line_items", [], [])
