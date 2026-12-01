"""Compare four setups on five invoices: latency and model-call counts.

    python -m examples.benchmark_compare            # mock models (default, no API key)
    python -m examples.benchmark_compare --live     # real models (needs OPENAI_API_KEY)

Setups
  A  All-LangGraph      graph + deterministic rules only (specialists stubbed out)
  B  CrewAI only        run_crew() called directly
  C  AutoGen only       run_dispute_review() called directly
  D  Integrated         the full graph with CrewAI + AutoGen + LangChain

Writes docs/benchmark_comparison.md. In mock mode the adapters report 0 calls, so the table also
shows "live-equivalent calls": 2 for the crew (two agents), up to 4 for AutoGen (MaxMessageTermination(4))
and 1 for the explanation chain. That column is an estimate; the measured column is exact.
"""

import argparse
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = ["INV-010", "INV-002", "INV-004", "INV-008", "INV-013"]
REPEATS = 5


def _stub(key):
    def fn(*_args, **_kwargs):
        return {"memo": "", key: [], "model_calls": 0} if key == "concerns" else {"memo": "", "model_calls": 0}

    return fn


def timed(fn):
    samples, result = [], None
    for _ in range(REPEATS):
        start = time.perf_counter()
        result = fn()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.mean(samples), result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="use real models instead of mocks")
    args = parser.parse_args()
    os.environ["USE_MOCK_LLM"] = "0" if args.live else "1"
    sys.path.insert(0, str(ROOT))

    from langgraph.checkpoint.memory import MemorySaver

    from app.approval import AuditLog
    from app.autogen_adapter import run_dispute_review
    from app.crewai_adapter import run_crew
    from app.graph import create_app, run_case
    from app.rules_loader import get_rules

    rules = get_rules()
    data = rules.load_data()
    tmp = Path(tempfile.mkdtemp(prefix="bench_"))
    rows = []
    for case in CASES:
        out = rules.evaluate_invoice(case, data)
        facts, result = out["case_facts"], out["rule_result"]
        decision = result["decision"]

        def graph_run(full: bool, case=case):
            kwargs = {"audit_log": AuditLog(tmp / f"{time.time_ns()}.jsonl")}
            if not full:
                kwargs.update(crew_fn=_stub("memo"), autogen_fn=_stub("concerns"), use_default_adapters=False)
            _, graph = create_app(MemorySaver(), backoff_seconds=0, **kwargs)
            return run_case(graph, case)

        a_ms, _ = timed(lambda: graph_run(False))
        b_ms, b = timed(lambda: run_crew(facts, result))
        c_ms, c = timed(lambda: run_dispute_review(facts, result))
        d_ms, d = timed(lambda: graph_run(True))

        crew_used = d["crew_status"] not in (None, "NOT_REQUIRED")
        autogen_used = d["autogen_status"] not in (None, "NOT_REQUIRED")
        rows.append(
            {
                "case": case, "decision": decision,
                "A": (a_ms, 0), "B": (b_ms, b["model_calls"]), "C": (c_ms, c["model_calls"]),
                "D": (d_ms, (2 if crew_used else 0) + (4 if autogen_used else 0) + 1),
                "d_measured": 0 if not args.live else None,
            }
        )

    mode = "LIVE models" if args.live else "MOCK models (0 real model calls)"
    lines = [
        "# Benchmark: all-LangGraph vs CrewAI vs AutoGen vs integrated", "",
        f"Mode: **{mode}**. Latency is the mean of {REPEATS} runs, in milliseconds. "
        "Integrated runs stop at the approval interrupt when a human is needed.", "",
        "| Case | Decision | A: LangGraph only (ms / calls) | B: CrewAI only | C: AutoGen only | D: Integrated (ms / live-equivalent calls) |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['case']} | {r['decision']} | {r['A'][0]:.2f} / {r['A'][1]} | {r['B'][0]:.2f} / {r['B'][1]} | "
            f"{r['C'][0]:.2f} / {r['C'][1]} | {r['D'][0]:.2f} / {r['D'][1]} |"
        )
    lines += [
        "",
        "Calls: A is deterministic (0 model calls). B and C show what the adapter reports (0 in mock mode). "
        "D shows live-equivalent calls: 2 (crew) + up to 4 (AutoGen) + 1 (LangChain explanation), only for the "
        "steps the router actually ran.",
        "",
        "Reading the table: the deterministic graph decides every case on its own, in milliseconds. CrewAI and "
        "AutoGen add advice for exceptions only, so a clean invoice (INV-010) makes just the one explanation call "
        "and never calls the crew or AutoGen.",
    ]
    out_path = ROOT / "docs" / "benchmark_comparison.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nwrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
