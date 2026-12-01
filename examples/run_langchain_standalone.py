"""Run the LangChain explanation chain on its own: one input, one output, no LangGraph.

    python -m examples.run_langchain_standalone
"""

import json
import os

os.environ.setdefault("USE_MOCK_LLM", "1")  # no API key needed

from app.langchain_components import build_explanation  # noqa: E402
from app.rules_loader import get_rules  # noqa: E402


def main() -> None:
    rules = get_rules()
    out = rules.evaluate_invoice("INV-004", rules.load_data())
    print("INPUT  rule_result:")
    print(json.dumps(out["rule_result"], indent=2))
    explanation = build_explanation(out["case_facts"], out["rule_result"], correlation_id="demo-CASE-INV-004")
    print("\nOUTPUT validated Explanation:")
    print(explanation.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
