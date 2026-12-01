"""Tests for the plain-Python helpers behind the Streamlit screens (no Streamlit needed)."""

from app import ui_helpers as ui
from app.rules_loader import get_rules
from app.state import DECISIONS

rules = get_rules()


def test_every_decision_has_friendly_text():
    for decision in DECISIONS:
        icon, title, meaning, kind = ui.decision_info(decision)
        assert icon and title and meaning and kind in {"success", "warning", "error", "info"}


def test_every_flag_and_clause_the_rules_produce_has_plain_english():
    data = rules.load_data()
    for invoice_id in ui.sorted_invoice_ids(data):
        result = rules.evaluate_invoice(invoice_id, data)["rule_result"]
        for reason in result["reasons"]:
            assert reason in ui.REASON_TEXT, f"{invoice_id}: no text for flag {reason}"
        for clause in result["policy_clauses"]:
            assert clause in ui.CLAUSE_TEXT, f"{invoice_id}: no text for clause {clause}"


def test_unknown_values_do_not_crash():
    assert ui.decision_info("SOMETHING_NEW")[1] == "SOMETHING_NEW"
    assert ui.decision_info(None)[1] == "Unknown"
    assert ui.status_text("NOT_A_STATUS") == "NOT_A_STATUS"
    assert ui.status_text(None) == "-"
    assert ui.reason_lines(["NEW_FLAG"])[0].startswith("NEW_FLAG:")


def test_money_formatting():
    assert ui.inr("475000") == "INR 475,000"
    assert ui.inr("14000") == "INR 14,000"
    assert ui.inr("1234.5") == "INR 1,234.50"
    for bad in (None, "", "abc", "NaN", "Infinity"):
        assert ui.inr(bad) == "-"


def test_sorted_invoice_ids_lists_all_14():
    ids = ui.sorted_invoice_ids(rules.load_data())
    assert len(ids) == 14 and ids[0] == "INV-001" and ids[-1] == "INV-014"


def test_match_table_shows_billed_ordered_and_received():
    facts = rules.evaluate_invoice("INV-002", rules.load_data())["case_facts"]
    rows = {r["Item"]: r for r in ui.match_table(facts)}
    assert rows["Quantity"]["Invoice"] == "20" and rows["Quantity"]["Goods receipt"] == "18"
    assert rows["Quantity"]["Purchase order"] == "20"


def test_match_table_with_missing_records_uses_dashes():
    facts = rules.evaluate_invoice("INV-014", rules.load_data())["case_facts"]
    rows = {r["Item"]: r for r in ui.match_table(facts)}
    assert rows["Quantity"]["Purchase order"] == "-" and rows["Quantity"]["Goods receipt"] == "-"


def test_cases_table_and_counts():
    summaries = [
        {"invoice_id": "INV-010", "decision": "AUTO_CLEAR", "final_status": "AUTO_CLEARED_SIMULATION",
         "approval_required": False, "reasons": [], "case_facts": {"invoice_total_inr": "14000"}},
        {"invoice_id": "INV-004", "decision": "HOLD_FOR_REVIEW", "final_status": "PENDING_APPROVAL",
         "approval_required": True, "reasons": ["UNIT_PRICE_MISMATCH"], "case_facts": {"invoice_total_inr": "45000"}},
        {"invoice_id": "INV-013", "decision": "POSSIBLE_DUPLICATE", "final_status": "REJECTED",
         "approval_required": True, "reasons": ["POSSIBLE_DUPLICATE"], "case_facts": {}},
    ]
    rows = ui.cases_table(summaries)
    assert rows[0]["Total"] == "INR 14,000" and rows[0]["Needs a person?"] == "No" and rows[0]["Findings"] == "none"
    assert rows[1]["Needs a person?"] == "Yes" and "Hold for review" in rows[1]["Decision"]
    assert rows[2]["Total"] == "-"
    assert ui.counts(summaries) == {"reviewed": 3, "waiting": 1, "cleared": 1, "rejected": 1}


def test_audit_rows_are_newest_first():
    entries = [
        {"timestamp": "2026-12-01T10:00:00+00:00", "invoice_id": "INV-001", "final_status": "APPROVED_SIMULATION", "actor": "a"},
        {"timestamp": "2026-12-01T11:30:00+00:00", "invoice_id": "INV-002", "final_status": "REJECTED", "actor": "b"},
    ]
    rows = ui.audit_rows(entries)
    assert [r["Invoice"] for r in rows] == ["INV-002", "INV-001"]
    assert rows[0]["Time (UTC)"] == "2026-12-01 11:30:00" and rows[0]["Final status"] == "Rejected by a reviewer"
