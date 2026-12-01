from copy import deepcopy

import pytest

from app.rules import evaluate_invoice, load_data


EXPECTED_DECISIONS = {
    "INV-001": "FINANCE_APPROVAL",
    "INV-002": "HOLD_FOR_REVIEW",
    "INV-003": "FINANCE_APPROVAL",
    "INV-004": "HOLD_FOR_REVIEW",
    "INV-005": "AUTO_CLEAR",
    "INV-006": "FINANCE_APPROVAL",
    "INV-007": "FINANCE_APPROVAL",
    # Billed 8 but GR-08 received only 7 -> P2 hold. High-risk vendor V-06 (P7) does not bypass it.
    "INV-008": "HOLD_FOR_REVIEW",
    "INV-009": "HOLD_FOR_REVIEW",
    "INV-010": "AUTO_CLEAR",
    "INV-011": "HOLD_FOR_REVIEW",
    "INV-012": "AUTO_CLEAR",
    "INV-013": "POSSIBLE_DUPLICATE",
    "INV-014": "NEEDS_INFORMATION",
}


@pytest.fixture
def data():
    return load_data()


@pytest.mark.parametrize(
    "invoice_id,expected_decision",
    EXPECTED_DECISIONS.items(),
)
def test_all_expected_invoice_decisions(
    data,
    invoice_id,
    expected_decision,
):
    result = evaluate_invoice(invoice_id, data)

    assert (
        result["rule_result"]["decision"]
        == expected_decision
    )


def test_quantity_exceeds_received(data):
    result = evaluate_invoice("INV-002", data)

    assert (
        result["rule_result"]["decision"]
        == "HOLD_FOR_REVIEW"
    )

    assert (
        "QTY_EXCEEDS_RECEIVED"
        in result["rule_result"]["reasons"]
    )

    assert (
        "P2"
        in result["rule_result"]["policy_clauses"]
    )


def test_price_mismatch(data):
    result = evaluate_invoice("INV-004", data)

    assert (
        result["rule_result"]["decision"]
        == "HOLD_FOR_REVIEW"
    )

    assert (
        "UNIT_PRICE_MISMATCH"
        in result["rule_result"]["reasons"]
    )

    assert (
        "P3"
        in result["rule_result"]["policy_clauses"]
    )


def test_invalid_vendor(data):
    result = evaluate_invoice("INV-009", data)

    assert (
        result["rule_result"]["decision"]
        == "HOLD_FOR_REVIEW"
    )

    assert (
        "VENDOR_MISMATCH"
        in result["rule_result"]["reasons"]
    )

    assert (
        "P4"
        in result["rule_result"]["policy_clauses"]
    )


def test_possible_duplicate(data):
    result = evaluate_invoice("INV-013", data)

    assert (
        result["rule_result"]["decision"]
        == "POSSIBLE_DUPLICATE"
    )

    assert (
        "INV-001"
        in result["case_facts"]["duplicate_of"]
    )

    assert (
        "POSSIBLE_DUPLICATE"
        in result["rule_result"]["reasons"]
    )

    assert (
        "CUMULATIVE_OVERBILL"
        in result["rule_result"]["reasons"]
    )


def test_missing_po(data):
    result = evaluate_invoice("INV-014", data)

    assert (
        result["rule_result"]["decision"]
        == "NEEDS_INFORMATION"
    )

    assert (
        "MISSING_PO"
        in result["rule_result"]["reasons"]
    )


@pytest.mark.parametrize(
    "bad_quantity",
    [
        "0",
        "-1",
        "",
        "not-a-number",
    ],
)
def test_invalid_quantities_return_needs_information(
    data,
    bad_quantity,
):
    modified_data = deepcopy(data)

    modified_data["invoices"]["INV-010"][
        "billed_qty"
    ] = bad_quantity

    result = evaluate_invoice(
        "INV-010",
        modified_data,
    )

    assert (
        result["rule_result"]["decision"]
        == "NEEDS_INFORMATION"
    )

    assert (
        "INVALID_INPUT"
        in result["rule_result"]["reasons"]
    )


def test_null_quantity_returns_needs_information(data):
    modified_data = deepcopy(data)

    modified_data["invoices"]["INV-010"][
        "billed_qty"
    ] = None

    result = evaluate_invoice(
        "INV-010",
        modified_data,
    )

    assert (
        result["rule_result"]["decision"]
        == "NEEDS_INFORMATION"
    )

    assert (
        "INVALID_INPUT"
        in result["rule_result"]["reasons"]
    )


def test_inactive_vendor_is_held(data):
    modified_data = deepcopy(data)

    vendor_id = modified_data[
        "invoices"
    ]["INV-010"]["vendor_id"]

    modified_data["vendors"][vendor_id][
        "active"
    ] = "no"

    result = evaluate_invoice(
        "INV-010",
        modified_data,
    )

    assert (
        result["rule_result"]["decision"]
        == "HOLD_FOR_REVIEW"
    )

    assert (
        "VENDOR_INACTIVE"
        in result["rule_result"]["reasons"]
    )


def test_unknown_invoice_does_not_raise(data):
    result = evaluate_invoice(
        "INV-999",
        data,
    )

    assert (
        result["rule_result"]["decision"]
        == "NEEDS_INFORMATION"
    )

    assert (
        "INVALID_INPUT"
        in result["rule_result"]["reasons"]
    )


def test_auto_clear_does_not_require_approval(data):
    result = evaluate_invoice(
        "INV-010",
        data,
    )

    assert (
        result["rule_result"]["decision"]
        == "AUTO_CLEAR"
    )

    assert (
        result["rule_result"]["approval_required"]
        is False
    )


def test_hold_requires_approval(data):
    result = evaluate_invoice(
        "INV-004",
        data,
    )

    assert (
        result["rule_result"]["approval_required"]
        is True
    )


def test_no_action_is_executed(data):
    result = evaluate_invoice(
        "INV-010",
        data,
    )

    assert (
        result["rule_result"]["action_executed"]
        is False
    )


def test_evidence_contains_invoice_and_policy(data):
    result = evaluate_invoice(
        "INV-004",
        data,
    )

    evidence = result[
        "rule_result"
    ]["evidence"]

    assert "INV-004" in evidence
    assert "PO-104" in evidence
    assert "GR-04" in evidence
    assert "P3" in evidence
