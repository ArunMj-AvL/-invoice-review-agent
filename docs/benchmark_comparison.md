# Benchmark: all-LangGraph vs CrewAI vs AutoGen vs integrated

Mode: **MOCK models (0 real model calls)**. Latency is the mean of 5 runs, in milliseconds. Integrated runs stop at the approval interrupt when a human is needed.

| Case | Decision | A: LangGraph only (ms / calls) | B: CrewAI only | C: AutoGen only | D: Integrated (ms / live-equivalent calls) |
|---|---|---|---|---|---|
| INV-010 | AUTO_CLEAR | 31.69 / 0 | 0.01 / 0 | 0.01 / 0 | 71.72 / 1 |
| INV-002 | HOLD_FOR_REVIEW | 20.30 / 0 | 0.01 / 0 | 0.01 / 0 | 25.84 / 7 |
| INV-004 | HOLD_FOR_REVIEW | 21.49 / 0 | 0.02 / 0 | 0.01 / 0 | 24.68 / 3 |
| INV-008 | HOLD_FOR_REVIEW | 23.56 / 0 | 0.01 / 0 | 0.01 / 0 | 31.30 / 7 |
| INV-013 | POSSIBLE_DUPLICATE | 23.26 / 0 | 0.01 / 0 | 0.01 / 0 | 27.84 / 7 |

Calls: A is deterministic (0 model calls). B and C show what the adapter reports (0 in mock mode). D shows live-equivalent calls: 2 (crew) + up to 4 (AutoGen) + 1 (LangChain explanation), only for the steps the router actually ran.

Reading the table: the deterministic graph decides every case on its own, in milliseconds. CrewAI and AutoGen add advice for exceptions only, so a clean invoice (INV-010) makes just the one explanation call and never calls the crew or AutoGen.
