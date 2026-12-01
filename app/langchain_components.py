"""LangChain explanation chain: validated facts in, Pydantic-validated explanation out.

The chain is ``ChatPromptTemplate | chat model | PydanticOutputParser`` (LCEL). The model may
only write two things: ``summary`` and ``next_action``. The decision, reasons and evidence are
copied from the deterministic ``rule_result`` after parsing, so the model cannot change them.

This module never loads datasets, never imports LangGraph and never decides an invoice outcome.
"""

import json
import logging
import os
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.errors import AdapterBadOutput, AdapterError, AdapterTimeout
from app.state import DECISIONS

logger = logging.getLogger(__name__)

MAX_RETRIES = 2  # so at most 3 attempts in total

NEXT_ACTIONS = {
    "AUTO_CLEAR": "Record the simulated clearance in the audit log. No payment is made.",
    "HOLD_FOR_REVIEW": "Hold the invoice and send the evidence to a human reviewer.",
    "NEEDS_INFORMATION": "Request the missing or corrected source records, then re-run the checks.",
    "POSSIBLE_DUPLICATE": "Have a human compare it with the earlier matching invoice (not a fraud finding).",
    "FINANCE_APPROVAL": "Route to Finance for approval. No payment is made by this system.",
}

SYSTEM_PROMPT = (
    "You are an accounts-payable assistant. Explain an invoice review result to a busy human "
    "reviewer in plain business language. The deterministic rule result is final and "
    "authoritative: never change it, never recommend a different outcome, never invent records, "
    "amounts or identifiers, and never accuse anyone of fraud. A duplicate is only a possible "
    "duplicate for human review. Use only the supplied data. {format_instructions}"
)
HUMAN_PROMPT = (
    "Case facts (JSON):\n{facts_json}\n\nDeterministic rule result (JSON):\n{rule_json}\n\n"
    "Investigation memo (may be empty): {memo}\n\nDispute review (may be empty): {review}\n\n"
    "Write the summary (at most two sentences) and the next action."
)


class ExplanationText(BaseModel):
    """The ONLY fields the model is allowed to write."""

    summary: str = Field(min_length=1, max_length=600)
    next_action: str = Field(min_length=1, max_length=300)


class Explanation(BaseModel):
    """Final structured explanation. Findings are copied from the rules, never from the model."""

    invoice_id: str
    decision: str
    summary: str
    reasons: List[str]
    evidence: List[str]
    next_action: str

    @classmethod
    def from_rule_result(cls, rule_result: Dict[str, Any], text: ExplanationText) -> "Explanation":
        return cls(
            invoice_id=rule_result["invoice_id"],
            decision=rule_result["decision"],
            summary=text.summary.strip(),
            reasons=list(rule_result.get("reasons", [])),
            evidence=list(rule_result.get("evidence", [])),
            next_action=text.next_action.strip(),
        )


# ---------------------------------------------------------------------------
# Helpers (pure Python, no LangChain needed)
# ---------------------------------------------------------------------------
def _forced_failure() -> None:
    mode = os.getenv("FORCE_ADAPTER_FAILURE", "").strip().lower()
    if mode == "timeout":
        raise AdapterTimeout("Forced LangChain adapter timeout")
    if mode == "bad_json":
        raise AdapterBadOutput("Forced invalid LangChain output")


def _canned_text(rule_result: Dict[str, Any], facts: Dict[str, Any]) -> ExplanationText:
    """Deterministic stand-in for the model (mock mode and tests)."""
    reasons = rule_result.get("reasons", [])
    total = facts.get("invoice_total_inr")
    summary = f"{rule_result['invoice_id']} -> {rule_result['decision']}."
    if reasons:
        summary += " Findings: " + ", ".join(str(r) for r in reasons) + "."
    if total is not None:
        summary += f" Invoice total INR {total}."
    return ExplanationText(
        summary=summary[:600],
        next_action=NEXT_ACTIONS.get(rule_result["decision"], "Escalate to a human reviewer."),
    )


def _check_text(text: ExplanationText, rule_result: Dict[str, Any]) -> None:
    """Grounding check: the summary must not name a DIFFERENT decision than the rules made."""
    shout = text.summary.upper()
    # A flag may share a decision's name (POSSIBLE_DUPLICATE), so naming a flag is always fine.
    allowed = {rule_result["decision"], *rule_result.get("reasons", [])}
    for other in DECISIONS:
        if other not in allowed and other in shout:
            raise AdapterBadOutput(f"summary names a different decision ({other})")
    if "FRAUD" in shout and "NOT" not in shout and "NO " not in shout:
        raise AdapterBadOutput("summary makes a fraud assertion")


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("memo", "summary"):
            if isinstance(value.get(key), str):
                text = value[key]
                if key == "summary" and value.get("verdict"):
                    text = f"{value['verdict']}: {text}"
                return text
    return json.dumps(value, default=str)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


# ---------------------------------------------------------------------------
# LCEL chain (LangChain is imported lazily so the rest of the app never needs it)
# ---------------------------------------------------------------------------
def _make_llm(mock: bool, canned_json: str) -> Any:
    if mock:
        from langchain_core.language_models.fake_chat_models import FakeListChatModel

        return FakeListChatModel(responses=[canned_json])  # same chain, no network
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise AdapterError("OPENAI_API_KEY is required unless mock=True or USE_MOCK_LLM=1")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=os.getenv("MODEL_NAME", "gpt-4o-mini"),
        api_key=api_key,
        temperature=0,
        timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "30")),
        max_retries=0,  # retries are bounded and counted here, not hidden in the client
    )


def build_chain(llm: Any) -> Any:
    """prompt | model | Pydantic parser: the structured-output chain."""
    from langchain_core.output_parsers import PydanticOutputParser
    from langchain_core.prompts import ChatPromptTemplate

    parser = PydanticOutputParser(pydantic_object=ExplanationText)
    prompt = ChatPromptTemplate.from_messages([("system", SYSTEM_PROMPT), ("human", HUMAN_PROMPT)]).partial(
        format_instructions=parser.get_format_instructions()
    )
    return prompt | llm | parser


def build_explanation(
    case_facts: Dict[str, Any],
    rule_result: Dict[str, Any],
    memo: Any = None,
    review: Any = None,
    correlation_id: str = "",
    mock: Optional[bool] = None,
    chain: Any = None,
) -> Explanation:
    """Return a validated Explanation. Retries invalid model output up to MAX_RETRIES times,
    then raises AdapterBadOutput. ``chain`` can be injected for tests."""
    _forced_failure()
    if not isinstance(case_facts, dict) or not isinstance(rule_result, dict):
        raise AdapterError("case_facts and rule_result must be dictionaries")
    if rule_result.get("decision") not in DECISIONS or not rule_result.get("invoice_id"):
        raise AdapterBadOutput("rule_result must contain invoice_id and a valid decision")

    use_mock = mock if mock is not None else os.getenv("USE_MOCK_LLM", "0") == "1"
    if chain is None:
        canned = _canned_text(rule_result, case_facts).model_dump_json()
        chain = build_chain(_make_llm(use_mock, canned))

    payload = {
        "facts_json": _json(case_facts),
        "rule_json": _json(rule_result),
        "memo": _as_text(memo),
        "review": _as_text(review),
    }
    last_error = "no attempt made"
    for attempt in range(1, MAX_RETRIES + 2):
        try:
            text = chain.invoke(payload)
            if not isinstance(text, ExplanationText):
                text = ExplanationText.model_validate(text)
            _check_text(text, rule_result)
            return Explanation.from_rule_result(rule_result, text)
        except AdapterTimeout:
            raise
        except (ValueError, AdapterBadOutput) as exc:  # OutputParserException and pydantic errors are ValueErrors
            last_error = f"{type(exc).__name__}: {exc}"
            logger.warning("explanation attempt %s/%s invalid (%s); correlation_id=%s", attempt, MAX_RETRIES + 1, last_error, correlation_id)
        except AdapterError:
            raise
        except Exception as exc:
            name, message = type(exc).__name__.lower(), str(exc).lower()
            if "timeout" in name or "timed out" in message or "timeout" in message:
                raise AdapterTimeout("LangChain explanation timed out") from exc
            logger.exception("LangChain explanation failed; correlation_id=%s", correlation_id)
            raise AdapterError(f"LangChain explanation failed: {exc}") from exc
    raise AdapterBadOutput(f"LangChain returned invalid output {MAX_RETRIES + 1} times ({last_error})")
