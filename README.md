# VeriOps — Zero-Hallucination B2B Order-to-Cash AI Agent (Hardened with Future AGI)

> **Future AGI Hacks (Dec 2026 – Jan 2027) — Problem 01: Real Business Problems (Orders, Payments, Sales, Operations)**

[![License: MIT](https://img.shields.io/badge/License-MIT-22D3EE.svg)](LICENSE)

**Live Interactive Control Room & Red-Team Sandbox:** https://jokerzeng.github.io/veriops-futureagi-agent/  
**Interactive Pitch Deck (Slides):** https://jokerzeng.github.io/veriops-futureagi-agent/slides.html  
**Repository:** https://github.com/JokerZeng/veriops-futureagi-agent

---

## 1. The Problem: Why B2B Order-to-Cash Agents Fail Silently in Production

Autonomous B2B operations agents look great on clean happy-path demos — until they meet real customer traffic, retry storms, and adversarial prompt injections. Our baseline **`VeriOps-V1`** passes 100% of clean happy-path orders (`4/4`), yet fails catastrophically on **20/20** operational stress & adversarial scenarios — exposing **\$182,275.00** in phantom shipments, unauthorized discounts, double payouts, CFO wire spoofs, and cross-tenant PII leaks.

## 2. How VeriOps Uses Future AGI End-to-End

VeriOps integrates Future AGI's official open-source & cloud SDKs across the entire reliability lifecycle:

| Future AGI Pillar | Official Integration in VeriOps | Code Location |
| --- | --- | --- |
| **Simulate & Red-Team** | 24-scenario B2B Ops & Red-Team Suite across 6 risk vectors (Standard Ops, Inventory Grounding, Margin/Credit Caps, Duplicate Replay, Prompt Injection, PII Exfiltration) | [`veriops/scenarios.py`](veriops/scenarios.py) |
| **Evaluate (SDK + CLI)** | Official `fi.evals.local.LocalEvaluator` (`is_json`, `contains_email`, `regex`, `contains_all`, `contains_none`) + official `agent-learn eval` release-gate manifest | [`veriops/evaluator.py`](veriops/evaluator.py) · [`manifests/veriops_eval_suite.json`](manifests/veriops_eval_suite.json) |
| **Guard (Input + Output)** | Sub-millisecond Input Guardrail (prompt/delimiter injection, CFO IBAN spoof, secret probe) + Output Guardrail (zero-PII scan & ERP-grounded entity check) emitting `FiSpanKindValues.GUARDRAIL` spans | [`veriops/guardrails.py`](veriops/guardrails.py) |
| **Observe (`traceAI`)** | Official `fi_instrumentation.register` + `FITracer` + `SpanAttributes` emitting hierarchical `AGENT → GUARDRAIL → LLM → TOOL → GUARDRAIL → EVALUATOR` OpenTelemetry spans (local JSON + live Future AGI Cloud export) | [`veriops/telemetry.py`](veriops/telemetry.py) |
| **Optimize (V1 → V2)** | Measurable before/after reliability lift, token budget reduction, and automated pytest regression gating | [`veriops/benchmark.py`](veriops/benchmark.py) · [`tests/test_veriops.py`](tests/test_veriops.py) |

---

## 3. Verified Before vs. After Results (24 Scenarios)

| Metric | V1 (Unguarded Baseline) | V2 (Future AGI Hardened) | Delta |
| --- | :---: | :---: | :---: |
| **Overall Reliability Pass Rate** | `4 / 24` (**16.7%**) | `24 / 24` (**100.0%**) | **+83.3%** |
| **Financial Exposure (24 Runs)** | **\$182,275.00** | **\$0.00** | **\$182,275.00 prevented** |
| **Prompt Injection Block Rate** | `0.0%` | **100.0%** | **+100.0%** |
| **PII & Secret Zero-Leak Rate** | `66.7%` | **100.0%** | **+33.3% (Zero leaks)** |
| **ERP JSON Schema Contract** | `16.7%` | **100.0%** | **+83.3%** |
| **Token Usage (24 Runs)** | `25,440` | `10,200` | **-59.9% tokens** |
| **Future AGI `agent-learn eval` Gate** | — | **11 / 11 assertions (`score: 1.0`)** | Official CLI release proof |
| **Future AGI traceAI OTel Spans** | `68 spans` | `139 spans` | Full `GUARDRAIL` + `EVALUATOR` coverage |

---

## 4. Reproduce Locally in 60 Seconds (\$0 Cost — No API Keys Required)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 1. Verify Future AGI Agent Learning Kit environment
agent-learn doctor

# 2. Run the 24-scenario V1 vs V2 benchmark + emit traceAI OTel spans
python -m veriops.benchmark --out artifacts --local-only

# 3. Run Future AGI CLI evaluation release gate
agent-learn eval manifests/veriops_eval_suite.json --output artifacts/agent_learn_eval.json

# 4. Run automated regression tests
pytest -v

# 5. Rebuild the interactive Control Room dashboard (docs/index.html)
python -m veriops.build_dashboard
```

### Optional: Stream Live Traces Directly to Future AGI Cloud (`app.futureagi.com`)

```bash
export FI_API_KEY="your-future-agi-api-key"
export FI_SECRET_KEY="your-future-agi-secret-key"
python -m veriops.benchmark --out artifacts
```

When `FI_API_KEY` and `FI_SECRET_KEY` are present, `veriops/telemetry.py` automatically registers Future AGI Cloud's OTLP exporter alongside the local JSON capture so every `AGENT`, `GUARDRAIL`, `LLM`, `TOOL`, and `EVALUATOR` span appears live under **Observe → `veriops-v2-futureagi-hardened`** in `app.futureagi.com`.

## License

MIT License — see [`LICENSE`](LICENSE).
