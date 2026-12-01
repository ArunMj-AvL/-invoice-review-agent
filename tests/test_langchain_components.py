"""LangChain explanation tests. The retry / grounding logic is tested with an injected fake
chain (no LangChain, no API key). The real LCEL chain is tested only if langchain_core is installed."""

import pytest

from app.errors import AdapterBadOutput, AdapterTimeout
from app.langchain_components import (
    MAX_RETRIES,
    Explanation,
    ExplanationText,
    build_explanation,
)
from app.rules_loader import get_rules

rules = get_rules()


def _case(invoice_id="INV-004"):
    out = rules.evaluate_invoice(invoice_id, rules.load_data())
    return out["case_facts"], out["rule_result"]


class FakeChain:
    """Returns the queued results in order; Exceptions are raised."""

    def __init__(self, *results):
        self.results, self.calls = list(results), 0

    def invoke(self, payload):
        self.calls += 1
        item = self.results[min(self.calls - 1, len(self.results) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


GOOD = ExplanationText(summary="The unit price is higher than the PO price.", next_action="Send to a human reviewer.")


def test_findings_are_copied_from_the_rules_not_the_model():
    facts, result = _case("INV-004")
    exp = build_explanation(facts, result, chain=FakeChain(GOOD))
    assert isinstance(exp, Explanation)
    assert exp.decision == result["decision"] == "HOLD_FOR_REVIEW"
    assert exp.reasons == result["reasons"] and exp.evidence == result["evidence"]
    assert exp.invoice_id == "INV-004" and exp.summary == GOOD.summary


def test_invalid_output_is_retried_then_succeeds():
    facts, result = _case()
    chain = FakeChain(ValueError("not json"), {"summary": ""}, GOOD)  # bad parse, bad schema, then good
    exp = build_explanation(facts, result, chain=chain)
    assert chain.calls == 3 and exp.summary == GOOD.summary


def test_invalid_output_every_time_raises_after_bounded_retries():
    facts, result = _case()
    chain = FakeChain(ValueError("garbage"))
    with pytest.raises(AdapterBadOutput):
        build_explanation(facts, result, chain=chain)
    assert chain.calls == MAX_RETRIES + 1


def test_summary_naming_a_different_decision_is_rejected():
    facts, result = _case("INV-004")  # decision is HOLD_FOR_REVIEW
    lying = ExplanationText(summary="This invoice is AUTO_CLEAR.", next_action="Pay it.")
    chain = FakeChain(lying)
    with pytest.raises(AdapterBadOutput):
        build_explanation(facts, result, chain=chain)
    assert chain.calls == MAX_RETRIES + 1


def test_naming_a_flag_that_shares_a_decision_name_is_allowed():
    result = {
        "invoice_id": "INV-X", "decision": "HOLD_FOR_REVIEW", "evidence": ["INV-X", "P3", "P5"],
        "reasons": ["UNIT_PRICE_MISMATCH", "POSSIBLE_DUPLICATE"],
    }
    text = ExplanationText(summary="Price mismatch; also a POSSIBLE_DUPLICATE flag.", next_action="Review.")
    exp = build_explanation({}, result, chain=FakeChain(text))
    assert exp.decision == "HOLD_FOR_REVIEW"


def test_fraud_assertion_is_rejected():
    facts, result = _case("INV-013")
    chain = FakeChain(ExplanationText(summary="This vendor committed fraud.", next_action="Report."))
    with pytest.raises(AdapterBadOutput):
        build_explanation(facts, result, chain=chain)


def test_timeout_like_errors_become_adapter_timeout():
    facts, result = _case()
    with pytest.raises(AdapterTimeout):
        build_explanation(facts, result, chain=FakeChain(RuntimeError("Request timed out.")))


def test_invalid_rule_result_is_rejected():
    with pytest.raises(AdapterBadOutput):
        build_explanation({}, {"invoice_id": "X", "decision": "PAY_NOW"}, chain=FakeChain(GOOD))


@pytest.mark.parametrize("mode,exc", [("timeout", AdapterTimeout), ("bad_json", AdapterBadOutput)])
def test_forced_failures(monkeypatch, mode, exc):
    monkeypatch.setenv("FORCE_ADAPTER_FAILURE", mode)
    facts, result = _case()
    with pytest.raises(exc):
        build_explanation(facts, result, chain=FakeChain(GOOD))


def test_memo_and_review_are_accepted_as_text_or_dicts():
    facts, result = _case("INV-013")
    chain = FakeChain(GOOD)
    build_explanation(
        facts, result, memo={"memo": "advisory memo"}, review={"verdict": "CHALLENGE", "summary": "check"}, chain=chain
    )
    assert chain.calls == 1


def test_mock_mode_runs_the_real_lcel_chain_without_an_api_key():
    pytest.importorskip("langchain_core")
    facts, result = _case("INV-004")
    exp = build_explanation(facts, result, mock=True)
    assert exp.decision == "HOLD_FOR_REVIEW" and exp.evidence == result["evidence"]
    assert "HOLD_FOR_REVIEW" in exp.summary
