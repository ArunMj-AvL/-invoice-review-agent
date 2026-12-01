"""Plain-Python helpers for the Streamlit front end (no Streamlit or LangGraph imports).

Everything that turns workflow results into friendly text or table rows lives here so it can be
unit-tested without a browser.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional

# decision -> (icon, short title, plain-English meaning, banner kind)
DECISION_INFO = {
    "AUTO_CLEAR": (
        "✅", "Safe to clear (simulation)",
        "All checks passed and the total is within the INR 100,000 limit. This tool never pays anything.",
        "success",
    ),
    "HOLD_FOR_REVIEW": (
        "⛔", "Hold for review",
        "Something does not match (quantity, price or vendor). A person must review it before anything else happens.",
        "warning",
    ),
    "NEEDS_INFORMATION": (
        "❓", "Needs information",
        "Required records are missing or invalid. Collect them, then run the check again.",
        "error",
    ),
    "POSSIBLE_DUPLICATE": (
        "🔁", "Possible duplicate",
        "It looks like an earlier invoice. This is a flag for a person to review, not proof of fraud.",
        "warning",
    ),
    "FINANCE_APPROVAL": (
        "🏦", "Needs Finance approval",
        "The checks pass, but the amount or the vendor's risk level needs Finance sign-off.",
        "info",
    ),
}

REASON_TEXT = {
    "MISSING_PO": "No matching purchase order was found.",
    "MISSING_RECEIPT": "No goods receipt was found for this purchase order.",
    "MISSING_VENDOR": "The vendor is not in the vendor list.",
    "INVALID_INPUT": "A required value (quantity, price or vendor) is missing or invalid.",
    "QTY_EXCEEDS_RECEIVED": "The billed quantity is more than the quantity actually received.",
    "UNIT_PRICE_MISMATCH": "The billed unit price is different from the purchase order price.",
    "VENDOR_MISMATCH": "The invoice vendor is not the vendor on the purchase order.",
    "VENDOR_INACTIVE": "The vendor is marked inactive.",
    "POSSIBLE_DUPLICATE": "Same PO, vendor, quantity and price as an earlier invoice (a flag, not a fraud finding).",
    "HIGH_RISK_VENDOR": "The vendor is in the high-risk tier.",
    "OVER_THRESHOLD": "The invoice total is above INR 100,000.",
    "CUMULATIVE_OVERBILL": "Everything billed so far on this PO is more than what was received.",
    "RULES_ENGINE_ERROR": "The rules engine failed, so the invoice was treated as needing information.",
}

CLAUSE_TEXT = {
    "P1": "P1: invoice, purchase order, goods receipt and vendor must match; no PO means more information is needed",
    "P2": "P2: billed quantity must not exceed the quantity received",
    "P3": "P3: unit price must equal the PO price (no tolerance)",
    "P4": "P4: vendor must be the PO vendor, exist in the vendor list and be active",
    "P5": "P5: same PO + vendor + quantity + price as another invoice is a possible duplicate",
    "P6": "P6: up to INR 100,000 can be cleared in simulation; above needs Finance approval",
    "P7": "P7: high-risk vendors always need Finance approval",
    "P8": "P8: no system makes a bank transfer; missing data always wins",
    "P9": "P9: every decision lists the rows and policy clauses behind it",
}

STATUS_TEXT = {
    "PENDING_APPROVAL": "Waiting for a human decision",
    "APPROVED_SIMULATION": "Approved (recorded locally, nothing paid)",
    "REJECTED": "Rejected by a reviewer",
    "AUTO_CLEARED_SIMULATION": "Cleared in simulation (nothing paid)",
    "NEEDS_INFORMATION": "Needs information",
    "STALE_APPROVAL_REJECTED": "Records changed during the review, so the approval was NOT recorded",
    "INVALID_REQUEST": "Invalid request",
}

SPECIALIST_TEXT = {
    "NOT_REQUIRED": "not needed",
    "OK": "done",
    "RETRYING": "retrying",
    "ESCALATED": "failed after retries (a person was told)",
}


def decision_info(decision: Optional[str]) -> tuple:
    return DECISION_INFO.get(
        decision or "", ("•", str(decision or "Unknown"), "No explanation available.", "info")
    )


def status_text(final_status: Optional[str]) -> str:
    return STATUS_TEXT.get(final_status or "", str(final_status or "-"))


def specialist_text(status: Optional[str]) -> str:
    return SPECIALIST_TEXT.get(status or "", str(status or "-"))


def reason_lines(reasons: Iterable[str]) -> List[str]:
    return [f"{r}: {REASON_TEXT.get(r, 'See the rules documentation.')}" for r in reasons]


def clause_lines(clauses: Iterable[str]) -> List[str]:
    return [CLAUSE_TEXT.get(c, c) for c in clauses]


def inr(value: Any) -> str:
    """'475000' -> 'INR 475,000'. Anything that is not a number becomes a dash."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return "-"
    if not amount.is_finite():
        return "-"
    text = f"{amount:,.2f}"
    return "INR " + (text[:-3] if text.endswith(".00") else text)


def sorted_invoice_ids(data: Dict[str, Any]) -> List[str]:
    return sorted(data.get("invoices", {}))


def _cell(value: Any) -> str:
    return "-" if value is None or value == "" else str(value)


def match_table(case_facts: Dict[str, Any]) -> List[Dict[str, str]]:
    """Side-by-side three-way match: what was billed, ordered and received."""
    invoice = case_facts.get("invoice") or {}
    po = case_facts.get("po") or {}
    receipt = case_facts.get("receipt") or {}
    return [
        {"Item": "Quantity", "Invoice": _cell(invoice.get("billed_qty")),
         "Purchase order": _cell(po.get("ordered_qty")), "Goods receipt": _cell(receipt.get("received_qty"))},
        {"Item": "Unit price (INR)", "Invoice": _cell(invoice.get("billed_unit_price_inr")),
         "Purchase order": _cell(po.get("unit_price_inr")), "Goods receipt": "-"},
        {"Item": "Vendor", "Invoice": _cell(invoice.get("vendor_id")),
         "Purchase order": _cell(po.get("vendor_id")), "Goods receipt": "-"},
    ]


def cases_table(summaries: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    rows = []
    for s in summaries:
        icon, title, _, _ = decision_info(s.get("decision"))
        facts = s.get("case_facts") or {}
        rows.append(
            {
                "Invoice": _cell(s.get("invoice_id")),
                "Decision": f"{icon} {title}",
                "Status": status_text(s.get("final_status")),
                "Total": inr(facts.get("invoice_total_inr")),
                "Needs a person?": "Yes" if s.get("approval_required") else "No",
                "Findings": ", ".join(s.get("reasons") or []) or "none",
            }
        )
    return rows


def audit_rows(entries: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Newest first."""
    ordered = sorted(entries, key=lambda e: str(e.get("timestamp", "")), reverse=True)
    return [
        {
            "Time (UTC)": _cell(e.get("timestamp"))[:19].replace("T", " "),
            "Invoice": _cell(e.get("invoice_id")),
            "Decision": _cell(e.get("decision")),
            "Final status": status_text(e.get("final_status")),
            "By": _cell(e.get("actor")),
            "Review ID": _cell(e.get("review_id")),
            "Comment": _cell(e.get("approval_comment")),
        }
        for e in ordered
    ]


def counts(summaries: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    summaries = list(summaries)
    pending = sum(1 for s in summaries if s.get("final_status") == "PENDING_APPROVAL")
    cleared = sum(1 for s in summaries if s.get("final_status") == "AUTO_CLEARED_SIMULATION")
    approved = sum(1 for s in summaries if s.get("final_status") == "APPROVED_SIMULATION")
    rejected = sum(1 for s in summaries if s.get("final_status") in ("REJECTED", "STALE_APPROVAL_REJECTED"))
    return {"reviewed": len(summaries), "waiting": pending, "cleared": cleared + approved, "rejected": rejected}
