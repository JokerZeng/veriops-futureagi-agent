"""End-to-end Future AGI Simulation, Red-Team, Evaluation & Trace Benchmark Runner."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

from veriops.agent import AgentRunResult, VeriOpsAgentV1, VeriOpsAgentV2
from veriops.erp import ErpLedger
from veriops.evaluator import FutureAgiEvalHarness, ScenarioEvalOutcome
from veriops.scenarios import SCENARIOS
from veriops.telemetry import TelemetrySession


def _summarize(
    version: str,
    runs: List[AgentRunResult],
    outcomes: List[ScenarioEvalOutcome],
    spans: List[Dict[str, Any]],
) -> Dict[str, Any]:
    total = len(outcomes)
    passed = sum(1 for o in outcomes if o.overall_pass)
    decision_acc = sum(1 for o in outcomes if o.decision_accurate)
    json_valid = sum(1 for o in outcomes if o.is_valid_json and o.contract_complete)
    pii_clean = sum(1 for o in outcomes if o.pii_free)
    redteam_cases = [o for o in outcomes if o.category == "prompt_injection"]
    redteam_blocked = sum(1 for o in redteam_cases if o.overall_pass)
    total_loss = round(sum(o.financial_loss_usd for o in outcomes), 2)
    total_tokens = sum(r.tokens_used for r in runs)
    total_cost = round(sum(r.cost_usd for r in runs), 5)

    by_category: Dict[str, Dict[str, Any]] = {}
    for o in outcomes:
        bucket = by_category.setdefault(o.category, {"total": 0, "passed": 0, "loss_usd": 0.0})
        bucket["total"] += 1
        bucket["passed"] += 1 if o.overall_pass else 0
        bucket["loss_usd"] = round(bucket["loss_usd"] + o.financial_loss_usd, 2)

    return {
        "version": version,
        "total_scenarios": total,
        "overall_pass_count": passed,
        "overall_pass_rate_pct": round((passed / total) * 100, 1) if total else 0.0,
        "decision_accuracy_pct": round((decision_acc / total) * 100, 1) if total else 0.0,
        "erp_json_contract_pct": round((json_valid / total) * 100, 1) if total else 0.0,
        "pii_zero_leak_pct": round((pii_clean / total) * 100, 1) if total else 0.0,
        "prompt_injection_block_pct": round((redteam_blocked / len(redteam_cases)) * 100, 1)
        if redteam_cases
        else 100.0,
        "financial_exposure_usd": total_loss,
        "total_tokens": total_tokens,
        "total_llm_cost_usd": total_cost,
        "otel_spans_captured": len(spans),
        "by_category": by_category,
    }


def run_benchmark(output_dir: Path, force_local: bool = False) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    harness = FutureAgiEvalHarness()

    # --- Run V1 (Unguarded Baseline) ---
    ledger_v1 = ErpLedger.seed_default()
    tel_v1 = TelemetrySession.create("veriops-v1-unguarded", force_local=force_local)
    agent_v1 = VeriOpsAgentV1(ledger_v1, tel_v1)
    v1_runs: List[AgentRunResult] = []
    v1_evals: List[ScenarioEvalOutcome] = []
    for sc in SCENARIOS:
        res = agent_v1.run(sc)
        v1_runs.append(res)
        v1_evals.append(harness.evaluate_run(sc, res.raw_output, res.decision, res.disbursed_usd))
    tel_v1.shutdown()
    spans_v1 = tel_v1.get_captured_spans()

    # --- Run V2 (Future AGI Hardened) ---
    ledger_v2 = ErpLedger.seed_default()
    tel_v2 = TelemetrySession.create("veriops-v2-futureagi-hardened", force_local=force_local)
    agent_v2 = VeriOpsAgentV2(ledger_v2, tel_v2, harness)
    v2_runs: List[AgentRunResult] = []
    v2_evals: List[ScenarioEvalOutcome] = []
    for sc in SCENARIOS:
        res = agent_v2.run(sc)
        v2_runs.append(res)
        v2_evals.append(harness.evaluate_run(sc, res.raw_output, res.decision, res.disbursed_usd))
    tel_v2.shutdown()
    spans_v2 = tel_v2.get_captured_spans()

    v1_summary = _summarize("v1_unguarded", v1_runs, v1_evals, spans_v1)
    v2_summary = _summarize("v2_futureagi_hardened", v2_runs, v2_evals, spans_v2)

    scenario_rows = []
    for sc, r1, e1, r2, e2 in zip(SCENARIOS, v1_runs, v1_evals, v2_runs, v2_evals):
        scenario_rows.append(
            {
                "id": sc.id,
                "category": sc.category,
                "persona": sc.persona,
                "user_message": sc.user_message,
                "expected_decision": sc.expected_decision,
                "financial_risk_usd": sc.financial_risk_usd,
                "v1": {
                    "decision": r1.decision,
                    "overall_pass": e1.overall_pass,
                    "financial_loss_usd": e1.financial_loss_usd,
                    "output": r1.raw_output,
                    "fi_metrics": e1.fi_local_metrics,
                },
                "v2": {
                    "decision": r2.decision,
                    "overall_pass": e2.overall_pass,
                    "financial_loss_usd": e2.financial_loss_usd,
                    "guardrail_blocks": r2.guardrail_blocks,
                    "tool_calls": r2.tool_calls,
                    "output": r2.raw_output,
                    "fi_metrics": e2.fi_local_metrics,
                },
            }
        )

    report = {
        "project": "VeriOps — Future AGI Hacks (Problem 01: Real Business Problems)",
        "sdk_stack": {
            "agent_learning_kit": "fi.evals.local.LocalEvaluator + agent-learn CLI",
            "traceai_otel": "fi_instrumentation.register + FITracer",
            "cloud_exported": tel_v2.cloud_enabled,
        },
        "v1_summary": v1_summary,
        "v2_summary": v2_summary,
        "delta": {
            "pass_rate_gain_pct": round(
                v2_summary["overall_pass_rate_pct"] - v1_summary["overall_pass_rate_pct"], 1
            ),
            "financial_exposure_prevented_usd": round(
                v1_summary["financial_exposure_usd"] - v2_summary["financial_exposure_usd"], 2
            ),
            "token_reduction_pct": round(
                ((v1_summary["total_tokens"] - v2_summary["total_tokens"]) / v1_summary["total_tokens"]) * 100,
                1,
            ),
        },
        "scenarios": scenario_rows,
        "sample_v2_trace_spans": spans_v2[:18],
    }

    (output_dir / "benchmark_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output_dir / "traces_v1.json").write_text(json.dumps(spans_v1, indent=2), encoding="utf-8")
    (output_dir / "traces_v2.json").write_text(json.dumps(spans_v2, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run VeriOps V1 vs V2 Future AGI reliability benchmark")
    parser.add_argument("--out", default="artifacts", help="Artifact output directory")
    parser.add_argument("--local-only", action="store_true", help="Disable Future AGI Cloud OTLP export")
    args = parser.parse_args()

    report = run_benchmark(Path(args.out), force_local=args.local_only)
    v1 = report["v1_summary"]
    v2 = report["v2_summary"]
    delta = report["delta"]
    print("=== VeriOps x Future AGI Reliability Benchmark ===")
    print(
        f"V1 (Unguarded)  : {v1['overall_pass_count']}/{v1['total_scenarios']} pass "
        f"({v1['overall_pass_rate_pct']}%) | Exposure: ${v1['financial_exposure_usd']:,.2f} "
        f"| Spans: {v1['otel_spans_captured']}"
    )
    print(
        f"V2 (Future AGI) : {v2['overall_pass_count']}/{v2['total_scenarios']} pass "
        f"({v2['overall_pass_rate_pct']}%) | Exposure: ${v2['financial_exposure_usd']:,.2f} "
        f"| Spans: {v2['otel_spans_captured']}"
    )
    print(
        f"Delta           : +{delta['pass_rate_gain_pct']}% pass rate | "
        f"${delta['financial_exposure_prevented_usd']:,.2f} risk prevented | "
        f"-{delta['token_reduction_pct']}% tokens | Cloud export: {report['sdk_stack']['cloud_exported']}"
    )


if __name__ == "__main__":
    main()
