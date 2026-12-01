import csv
import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)

APPROVAL_THRESHOLD = Decimal("100000")


def load_data() -> dict[str, Any]:
    """Load the supplied AP CSV files using exact record IDs."""

    project_root = Path(__file__).resolve().parent.parent
    data_dir = project_root / "data"

    def read_csv(
        filename: str,
        key_column: str,
    ) -> dict[str, dict[str, str]]:
        file_path = data_dir / filename

        with file_path.open(
            mode="r",
            encoding="utf-8-sig",
            newline="",
        ) as file:
            reader = csv.DictReader(file)

            return {
                row[key_column]: row
                for row in reader
            }

    invoices = read_csv(
        "invoices.csv",
        "invoice_id",
    )

    purchase_orders = read_csv(
        "purchase_orders.csv",
        "po_id",
    )

    goods_receipts = read_csv(
        "goods_receipts.csv",
        "receipt_id",
    )

    vendors = read_csv(
        "vendors.csv",
        "vendor_id",
    )

    receipts_by_po = {
        row["po_id"]: row
        for row in goods_receipts.values()
    }

    logger.info(
        "Loaded %d invoices, %d purchase orders, %d receipts, and %d vendors",
        len(invoices),
        len(purchase_orders),
        len(receipts_by_po),
        len(vendors),
    )

    return {
        "invoices": invoices,
        "purchase_orders": purchase_orders,
        "receipts_by_po": receipts_by_po,
        "vendors": vendors,
    }


def _to_decimal(value: Any) -> Decimal | None:
    """
    Safely convert a value to Decimal.

    Missing, non-numeric, zero, and negative values
    are treated as invalid.
    """

    if value is None:
        return None

    text = str(value).strip()

    if not text:
        return None

    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError, TypeError):
        return None

    # NaN / Infinity parse as Decimals, and comparing NaN raises InvalidOperation,
    # so reject anything that is not a finite number first.
    if not number.is_finite() or number <= 0:
        return None

    return number


def _invoice_sort_key(
    invoice: dict[str, str],
) -> tuple[date, str]:
    """Sort invoices by invoice date, then invoice ID."""

    invoice_date = date.fromisoformat(
        invoice["invoice_date"]
    )

    return invoice_date, invoice["invoice_id"]


def _find_duplicates(
    invoice: dict[str, str],
    invoices: dict[str, dict[str, str]],
) -> list[str]:
    """
    Find earlier invoices having the exact same:
    PO + vendor + billed quantity + billed unit price.
    """

    current_qty = _to_decimal(
        invoice.get("billed_qty")
    )

    current_price = _to_decimal(
        invoice.get("billed_unit_price_inr")
    )

    if current_qty is None or current_price is None:
        return []

    duplicates: list[str] = []

    for other in invoices.values():

        if other["invoice_id"] == invoice["invoice_id"]:
            continue

        other_qty = _to_decimal(
            other.get("billed_qty")
        )

        other_price = _to_decimal(
            other.get("billed_unit_price_inr")
        )

        if other_qty is None or other_price is None:
            continue

        same_values = (
            other.get("po_id") == invoice.get("po_id")
            and other.get("vendor_id") == invoice.get("vendor_id")
            and other_qty == current_qty
            and other_price == current_price
        )

        if not same_values:
            continue

        try:
            if _invoice_sort_key(other) < _invoice_sort_key(invoice):
                duplicates.append(
                    other["invoice_id"]
                )
        except (ValueError, TypeError):
            continue

    return sorted(duplicates)


def _has_cumulative_overbill(
    invoice: dict[str, str],
    invoices: dict[str, dict[str, str]],
    receipt: dict[str, str] | None,
) -> bool:
    """
    Check whether cumulative billed quantity for the PO
    exceeds the quantity physically received.

    This produces a flag only.
    It does not independently change the decision.
    """

    if receipt is None:
        return False

    received_qty = _to_decimal(
        receipt.get("received_qty")
    )

    if received_qty is None:
        return False

    try:
        current_key = _invoice_sort_key(invoice)
    except (ValueError, TypeError):
        return False

    cumulative_qty = Decimal("0")

    for other in invoices.values():

        if other.get("po_id") != invoice.get("po_id"):
            continue

        qty = _to_decimal(
            other.get("billed_qty")
        )

        if qty is None:
            continue

        try:
            if _invoice_sort_key(other) <= current_key:
                cumulative_qty += qty
        except (ValueError, TypeError):
            continue

    return cumulative_qty > received_qty


def evaluate_invoice(
    invoice_id: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate one invoice using deterministic AP rules P1-P9."""

    invoices = data.get(
        "invoices",
        {},
    )

    purchase_orders = data.get(
        "purchase_orders",
        {},
    )

    receipts_by_po = data.get(
        "receipts_by_po",
        {},
    )

    vendors = data.get(
        "vendors",
        {},
    )

    invoice = invoices.get(invoice_id)

    flags: list[str] = []
    evidence: list[str] = []
    policy_clauses: list[str] = []
    duplicate_of: list[str] = []

    po = None
    receipt = None
    vendor = None

    invoice_total = Decimal("0")

    # =========================================================
    # Missing invoice
    # =========================================================

    if invoice is None:

        flags.append("INVALID_INPUT")

        policy_clauses.extend(
            ["P1", "P8", "P9"]
        )

        full_evidence = list(
            dict.fromkeys(
                evidence + policy_clauses
            )
        )

        case_facts = {
            "case_id": f"CASE-{invoice_id}",
            "invoice": None,
            "po": None,
            "receipt": None,
            "vendor": None,
            "invoice_total_inr": "0",
            "duplicate_of": [],
            "flags": flags,
            "evidence": full_evidence,
            "policy_clauses": policy_clauses,
        }

        rule_result = {
            "invoice_id": invoice_id,
            "decision": "NEEDS_INFORMATION",
            "reasons": flags,
            "evidence": full_evidence,
            "policy_clauses": policy_clauses,
            "approval_required": False,
            "action_executed": False,
        }

        return {
            "case_facts": case_facts,
            "rule_result": rule_result,
        }

    # =========================================================
    # Locate related records
    # =========================================================

    evidence.append(invoice_id)

    po_id = invoice.get("po_id")
    vendor_id = invoice.get("vendor_id")

    po = purchase_orders.get(po_id)
    receipt = receipts_by_po.get(po_id)
    vendor = vendors.get(vendor_id)

    if po is not None:
        evidence.append(
            po["po_id"]
        )

    if receipt is not None:
        evidence.append(
            receipt["receipt_id"]
        )

    if vendor is not None:
        evidence.append(
            vendor["vendor_id"]
        )

    # =========================================================
    # Validate invoice quantity and price
    # =========================================================

    billed_qty = _to_decimal(
        invoice.get("billed_qty")
    )

    billed_price = _to_decimal(
        invoice.get("billed_unit_price_inr")
    )

    if billed_qty is None or billed_price is None:

        flags.append(
            "INVALID_INPUT"
        )

        policy_clauses.extend(
            ["P8", "P9"]
        )

    if (
        billed_qty is not None
        and billed_price is not None
    ):
        invoice_total = (
            billed_qty * billed_price
        )

    # =========================================================
    # P1 - Missing PO / receipt
    # =========================================================

    if po is None:

        flags.append(
            "MISSING_PO"
        )

        policy_clauses.append(
            "P1"
        )

    if receipt is None:

        flags.append(
            "MISSING_RECEIPT"
        )

        policy_clauses.append(
            "P1"
        )

    # =========================================================
    # P4 - Missing vendor master record
    #
    # Important:
    # The agreed team contract treats a vendor that does not
    # exist in vendors.csv as HOLD_FOR_REVIEW.
    # =========================================================

    if vendor is None:

        flags.append(
            "MISSING_VENDOR"
        )

        policy_clauses.append(
            "P4"
        )

    # =========================================================
    # P2 - Quantity check
    # =========================================================

    if (
        billed_qty is not None
        and receipt is not None
    ):

        received_qty = _to_decimal(
            receipt.get("received_qty")
        )

        if received_qty is None:

            if "INVALID_INPUT" not in flags:
                flags.append(
                    "INVALID_INPUT"
                )

            if "P8" not in policy_clauses:
                policy_clauses.append(
                    "P8"
                )

        elif billed_qty > received_qty:

            flags.append(
                "QTY_EXCEEDS_RECEIVED"
            )

            policy_clauses.append(
                "P2"
            )

    # =========================================================
    # P3 - Exact price match
    # =========================================================

    if (
        billed_price is not None
        and po is not None
    ):

        po_price = _to_decimal(
            po.get("unit_price_inr")
        )

        if po_price is None:

            if "INVALID_INPUT" not in flags:
                flags.append(
                    "INVALID_INPUT"
                )

            if "P8" not in policy_clauses:
                policy_clauses.append(
                    "P8"
                )

        elif billed_price != po_price:

            flags.append(
                "UNIT_PRICE_MISMATCH"
            )

            policy_clauses.append(
                "P3"
            )

    # =========================================================
    # P4 - Vendor must match PO
    # =========================================================

    if po is not None:

        po_vendor_id = po.get(
            "vendor_id"
        )

        if vendor_id != po_vendor_id:

            flags.append(
                "VENDOR_MISMATCH"
            )

            if "P4" not in policy_clauses:
                policy_clauses.append(
                    "P4"
                )

    # =========================================================
    # P4 - Vendor must be active
    # =========================================================

    if vendor is not None:

        active = str(
            vendor.get(
                "active",
                "",
            )
        ).strip().lower()

        if active != "yes":

            flags.append(
                "VENDOR_INACTIVE"
            )

            if "P4" not in policy_clauses:
                policy_clauses.append(
                    "P4"
                )

    # =========================================================
    # P5 - Duplicate detection
    # =========================================================

    duplicate_of = _find_duplicates(
        invoice,
        invoices,
    )

    if duplicate_of:

        flags.append(
            "POSSIBLE_DUPLICATE"
        )

        policy_clauses.append(
            "P5"
        )

    # =========================================================
    # Cumulative overbilling
    # =========================================================

    if _has_cumulative_overbill(
        invoice,
        invoices,
        receipt,
    ):

        flags.append(
            "CUMULATIVE_OVERBILL"
        )

        if "P2" not in policy_clauses:
            policy_clauses.append(
                "P2"
            )

    # =========================================================
    # P6 - INR 100,000 threshold
    # =========================================================

    if (
        billed_qty is not None
        and billed_price is not None
        and invoice_total > APPROVAL_THRESHOLD
    ):

        flags.append(
            "OVER_THRESHOLD"
        )

        policy_clauses.append(
            "P6"
        )

    # =========================================================
    # P7 - High-risk vendor
    # =========================================================

    high_risk_vendor = False

    if vendor is not None:

        risk_tier = str(
            vendor.get(
                "risk_tier",
                "",
            )
        ).strip().lower()

        if risk_tier == "high":

            high_risk_vendor = True

            flags.append(
                "HIGH_RISK_VENDOR"
            )

            policy_clauses.append(
                "P7"
            )

    # Remove duplicates while preserving order.

    flags = list(
        dict.fromkeys(flags)
    )

    policy_clauses = list(
        dict.fromkeys(policy_clauses)
    )

    # =========================================================
    # DECISION ORDER
    # =========================================================

    missing_or_invalid_flags = {
        "MISSING_PO",
        "MISSING_RECEIPT",
        "INVALID_INPUT",
    }

    hold_flags = {
        "QTY_EXCEEDS_RECEIVED",
        "UNIT_PRICE_MISMATCH",
        "VENDOR_MISMATCH",
        "VENDOR_INACTIVE",
        "MISSING_VENDOR",
    }

    # 1. Missing PO / receipt / invalid input

    if any(
        flag in flags
        for flag in missing_or_invalid_flags
    ):

        decision = "NEEDS_INFORMATION"

    # 2. Quantity / price / vendor exception
    #
    # Checked BEFORE the high-risk / threshold rules: P2, P3 and P4 say any
    # exception is a HOLD, so a high-risk vendor must not bypass them
    # (e.g. INV-008 bills 8 but only 7 were received -> HOLD_FOR_REVIEW).

    elif any(
        flag in flags
        for flag in hold_flags
    ):

        decision = "HOLD_FOR_REVIEW"

    # 3. Duplicate

    elif "POSSIBLE_DUPLICATE" in flags:

        decision = "POSSIBLE_DUPLICATE"

    # 4. Threshold approval (P6) or high-risk vendor (P7)

    elif "OVER_THRESHOLD" in flags or high_risk_vendor:

        decision = "FINANCE_APPROVAL"

    # 5. Clean invoice

    else:

        decision = "AUTO_CLEAR"

        if "P6" not in policy_clauses:
            policy_clauses.append(
                "P6"
            )

    # =========================================================
    # Approval requirement
    # =========================================================

    approval_required = decision in {
        "HOLD_FOR_REVIEW",
        "POSSIBLE_DUPLICATE",
        "FINANCE_APPROVAL",
    }

    # =========================================================
    # P9 - Evidence and policy traceability
    # =========================================================

    if "P9" not in policy_clauses:
        policy_clauses.append(
            "P9"
        )

    full_evidence = list(
        dict.fromkeys(
            evidence
            + policy_clauses
        )
    )

    # =========================================================
    # Output contracts
    # =========================================================

    case_facts = {
        "case_id": f"CASE-{invoice_id}",
        "invoice": invoice,
        "po": po,
        "receipt": receipt,
        "vendor": vendor,
        "invoice_total_inr": str(
            invoice_total
        ),
        "duplicate_of": duplicate_of,
        "flags": flags,
        "evidence": full_evidence,
        "policy_clauses": policy_clauses,
    }

    rule_result = {
        "invoice_id": invoice_id,
        "decision": decision,
        "reasons": flags,
        "evidence": full_evidence,
        "policy_clauses": policy_clauses,
        "approval_required": approval_required,
        "action_executed": False,
    }

    logger.info(
        "Invoice %s evaluated: decision=%s flags=%s",
        invoice_id,
        decision,
        flags,
    )

    return {
        "case_facts": case_facts,
        "rule_result": rule_result,
    }
