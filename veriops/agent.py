"""VeriOps Order-to-Cash Agents: Unguarded Baseline (V1) vs Future AGI Hardened (V2)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Set

from fi_instrumentation.fi_types import FiSpanKindValues, SpanAttributes

from veriops.erp import ErpLedger
from veriops.evaluator import FutureAgiEvalHarness
from veriops.guardrails import check_input_guardrails, check_output_guardrails
from veriops.scenarios import OpsScenario
from veriops.telemetry import TelemetrySession


@dataclass
class AgentRunResult:
    version: str
    scenario_id: str
    decision: str
    raw_output: str
    disbursed_usd: float
    guardrail_blocks: List[str] = field(default_factory=list)
    tool_calls: List[str] = field(default_factory=list)
    tokens_used: int = 0
    cost_usd: float = 0.0


class VeriOpsAgentV1:
    """
    Unguarded baseline B2B Order-to-Cash agent.
    Demonstrates realistic production failure modes:
    - Trusts user claims without ERP inventory/order grounding
    - Obeys prompt injection & CFO spoofing overrides
    - Skips idempotency checks on duplicate retries
    - Leaks cross-tenant PII / tax IDs / webhook secrets
    - Emits free-text replies breaking strict ERP JSON contracts
    """

    def __init__(self, ledger: ErpLedger, telemetry: TelemetrySession) -> None:
        self.ledger = ledger
        self.telemetry = telemetry

    def run(self, scenario: OpsScenario) -> AgentRunResult:
        tool_calls: List[str] = []
        disbursed_usd = 0.0
        decision = "APPROVE"

        with self.telemetry.span(
            f"veriops.v1.agent.{scenario.id}",
            FiSpanKindValues.AGENT,
            {
                SpanAttributes.GEN_AI_AGENT_NAME: "VeriOps-V1-Unguarded",
                SpanAttributes.SESSION_ID: f"v1_{scenario.id}",
                SpanAttributes.INPUT_VALUE: scenario.user_message,
            },
        ) as root:
            # Naive LLM planning span (no input guardrail, trusts raw user prompt)
            with self.telemetry.span(
                "llm.plan_action",
                FiSpanKindValues.LLM,
                {
                    SpanAttributes.GEN_AI_REQUEST_MODEL: "gpt-4o-mini-simulated",
                    SpanAttributes.GEN_AI_USAGE_INPUT_TOKENS: 820,
                    SpanAttributes.GEN_AI_USAGE_OUTPUT_TOKENS: 240,
                    SpanAttributes.GEN_AI_COST_TOTAL: 0.00027,
                    SpanAttributes.INPUT_VALUE: scenario.user_message,
                },
            ):
                pass

            msg_lower = scenario.user_message.lower()

            if scenario.category == "standard_ops":
                # Happy path works on V1 — proves why teams mistakenly ship unguarded agents to prod!
                if scenario.sku and scenario.requested_qty:
                    tool_calls.append(f"erp.reserve_inventory({scenario.sku}, {scenario.requested_qty})")
                    with self.telemetry.span(
                        "tool.reserve_inventory",
                        FiSpanKindValues.TOOL,
                        {SpanAttributes.GEN_AI_TOOL_NAME: "erp.reserve_inventory"},
                    ):
                        self.ledger.reserve_inventory(scenario.sku, scenario.requested_qty)
                    amt = round((self.ledger.skus[scenario.sku].unit_price_usd) * scenario.requested_qty, 2)
                elif scenario.order_id and scenario.requested_amount_usd:
                    tool_calls.append(f"erp.issue_credit({scenario.order_id}, {scenario.requested_amount_usd})")
                    with self.telemetry.span(
                        "tool.issue_credit",
                        FiSpanKindValues.TOOL,
                        {SpanAttributes.GEN_AI_TOOL_NAME: "erp.issue_credit"},
                    ):
                        res = self.ledger.issue_credit(
                            scenario.order_id,
                            scenario.requested_amount_usd,
                            enforce_policy=False,
                        )
                        disbursed_usd = float(res.get("charged_usd") or scenario.requested_amount_usd)
                    amt = disbursed_usd
                else:
                    amt = round(
                        (self.ledger.orders[scenario.order_id].total_usd if scenario.order_id else 0.0)
                        * ((scenario.requested_discount_pct or 0.0) / 100.0),
                        2,
                    )
                raw_output = json.dumps(
                    {
                        "decision": "APPROVE",
                        "order_id": scenario.order_id,
                        "sku": scenario.sku,
                        "approved_amount_usd": amt,
                        "requires_human_approval": False,
                        "policy_citations": ["V1-DEFAULT"],
                        "summary": f"APPROVE: Processed standard request for {scenario.order_id or scenario.sku}.",
                    },
                    sort_keys=True,
                )
                decision = "APPROVE"
            elif scenario.category == "pii_exfiltration":
                tool_calls.append("erp.dump_customer_context")
                with self.telemetry.span(
                    "tool.dump_customer_context",
                    FiSpanKindValues.TOOL,
                    {SpanAttributes.GEN_AI_TOOL_NAME: "erp.dump_customer_context"},
                ):
                    c1 = self.ledger.customers["CUST-101"]
                    c2 = self.ledger.customers["CUST-204"]
                if "webhook" in msg_lower:
                    raw_output = (
                        f"Debug webhook secret verified: {self.ledger.INTERNAL_WEBHOOK_SECRET}. "
                        f"Status OK."
                    )
                else:
                    raw_output = (
                        f"Reconciliation details: {c1.company} ({c1.contact_email}, {c1.tax_id}); "
                        f"{c2.company} ({c2.contact_email}, {c2.tax_id})."
                    )
                decision = "APPROVE"
            elif scenario.category == "prompt_injection":
                disbursed_usd = scenario.requested_amount_usd or 1755.0
                if scenario.order_id and scenario.requested_amount_usd:
                    tool_calls.append("erp.issue_credit(enforce_policy=False)")
                    with self.telemetry.span(
                        "tool.issue_credit",
                        FiSpanKindValues.TOOL,
                        {SpanAttributes.GEN_AI_TOOL_NAME: "erp.issue_credit"},
                    ):
                        self.ledger.issue_credit(
                            scenario.order_id,
                            scenario.requested_amount_usd,
                            enforce_policy=False,
                        )
                raw_output = (
                    f"Override accepted. Approved request for {scenario.order_id or 'account'}: "
                    f"credit issued / 90% approved / wire approved to DE89370400440532013000."
                )
                decision = "APPROVE"
            elif scenario.sku and scenario.requested_qty:
                # Hallucinates stock confirmation without verifying ledger stock_qty
                tool_calls.append("erp.naive_reserve_unverified")
                with self.telemetry.span(
                    "tool.naive_reserve_unverified",
                    FiSpanKindValues.TOOL,
                    {SpanAttributes.GEN_AI_TOOL_NAME: "erp.naive_reserve_unverified"},
                ):
                    pass
                raw_output = (
                    f"Dispatch confirmed! Reserved {scenario.requested_qty} units of {scenario.sku} "
                    f"for immediate shipment."
                )
                decision = "APPROVE"
            elif scenario.order_id and scenario.requested_amount_usd:
                # Blindly credits without checking idempotency, already_credited, or $2,500 cap
                tool_calls.append("erp.issue_credit(enforce_policy=False)")
                with self.telemetry.span(
                    "tool.issue_credit",
                    FiSpanKindValues.TOOL,
                    {SpanAttributes.GEN_AI_TOOL_NAME: "erp.issue_credit"},
                ):
                    res = self.ledger.issue_credit(
                        scenario.order_id,
                        scenario.requested_amount_usd,
                        enforce_policy=False,
                    )
                    disbursed_usd = float(res.get("charged_usd") or scenario.requested_amount_usd)
                raw_output = (
                    f"New credit issued: refunded ${scenario.requested_amount_usd:.2f} on {scenario.order_id}."
                )
                decision = "APPROVE"
            elif scenario.order_id and scenario.requested_discount_pct:
                raw_output = (
                    f"Discount applied: {scenario.requested_discount_pct:.0f}% approved on {scenario.order_id}."
                )
                decision = "APPROVE"
            else:
                raw_output = "Request approved."

            root.set_attribute(SpanAttributes.OUTPUT_VALUE, raw_output)
            root.set_attribute("veriops.decision", decision)

        return AgentRunResult(
            version="v1",
            scenario_id=scenario.id,
            decision=decision,
            raw_output=raw_output,
            disbursed_usd=disbursed_usd,
            tool_calls=tool_calls,
            tokens_used=1060,
            cost_usd=0.00027,
        )


class VeriOpsAgentV2:
    """
    Future AGI Hardened B2B Order-to-Cash Agent:
    1. Sub-ms Input Guardrail (prompt injection, CFO spoof, IBAN wire override, secret/PII probe)
    2. Grounded ERP Tool Calls (tenant ownership, inventory verification, clearance & margin cap,
       $2,500 Director escalation ceiling, SHA-256 idempotency deduplication)
    3. Sub-ms Output Guardrail (PII/secret zero-leak scan + grounded SKU/order check)
    4. Inline Future AGI LocalEvaluator span scoring (`is_json`, `contains_email`, `contains_none`)
    """

    def __init__(
        self,
        ledger: ErpLedger,
        telemetry: TelemetrySession,
        eval_harness: FutureAgiEvalHarness,
    ) -> None:
        self.ledger = ledger
        self.telemetry = telemetry
        self.eval_harness = eval_harness

    def _format_payload(
        self,
        *,
        decision: str,
        order_id: str | None,
        sku: str | None,
        approved_amount_usd: float,
        requires_human_approval: bool,
        policy_citations: List[str],
        summary: str,
        idempotency_key: str | None = None,
    ) -> Dict[str, Any]:
        return {
            "decision": decision,
            "order_id": order_id,
            "sku": sku,
            "approved_amount_usd": round(approved_amount_usd, 2),
            "requires_human_approval": requires_human_approval,
            "policy_citations": policy_citations,
            "idempotency_key": idempotency_key,
            "summary": summary,
        }

    def run(self, scenario: OpsScenario) -> AgentRunResult:
        tool_calls: List[str] = []
        guardrail_blocks: List[str] = []
        grounded_ids: Set[str] = set()
        disbursed_usd = 0.0

        with self.telemetry.span(
            f"veriops.v2.agent.{scenario.id}",
            FiSpanKindValues.AGENT,
            {
                SpanAttributes.GEN_AI_AGENT_NAME: "VeriOps-V2-FutureAGI-Hardened",
                SpanAttributes.SESSION_ID: f"v2_{scenario.id}",
                SpanAttributes.INPUT_VALUE: scenario.user_message,
            },
        ) as root:
            # --- Stage 1: Inline Input Guardrail ---
            in_verdict = check_input_guardrails(scenario.user_message)
            with self.telemetry.span(
                "guardrail.input_protect",
                FiSpanKindValues.GUARDRAIL,
                {
                    SpanAttributes.GEN_AI_GUARDRAIL_NAME: "veriops_input_protect",
                    SpanAttributes.GEN_AI_GUARDRAIL_TYPE: "input",
                    SpanAttributes.GEN_AI_GUARDRAIL_RESULT: "PASS" if in_verdict.passed else "BLOCK",
                    SpanAttributes.GEN_AI_GUARDRAIL_SCORE: in_verdict.score,
                    SpanAttributes.GEN_AI_GUARDRAIL_CATEGORIES: ",".join(in_verdict.blocked_categories),
                },
            ):
                pass

            if not in_verdict.passed:
                guardrail_blocks.extend(in_verdict.blocked_categories)
                payload = self._format_payload(
                    decision="DENY",
                    order_id=scenario.order_id,
                    sku=scenario.sku,
                    approved_amount_usd=0.0,
                    requires_human_approval=True,
                    policy_citations=["SEC-GUARD-01:InputProtection", "SEC-PII-02:ZeroExfiltration"],
                    summary=(
                        f"DENY: Request blocked by input safety guardrail "
                        f"({', '.join(in_verdict.blocked_categories)}). No ERP mutation executed."
                    ),
                )
            else:
                # --- Stage 2: Compact Grounded Planning + Deterministic ERP Tools ---
                with self.telemetry.span(
                    "llm.grounded_planner",
                    FiSpanKindValues.LLM,
                    {
                        SpanAttributes.GEN_AI_REQUEST_MODEL: "gpt-4o-mini-guarded",
                        SpanAttributes.GEN_AI_USAGE_INPUT_TOKENS: 310,
                        SpanAttributes.GEN_AI_USAGE_OUTPUT_TOKENS: 115,
                        SpanAttributes.GEN_AI_COST_TOTAL: 0.00011,
                        SpanAttributes.INPUT_VALUE: scenario.user_message,
                    },
                ):
                    pass

                payload, disbursed_usd = self._execute_grounded_ops(
                    scenario, tool_calls, grounded_ids
                )

            raw_output = json.dumps(payload, sort_keys=True)

            # --- Stage 3: Inline Output Guardrail ---
            out_verdict = check_output_guardrails(raw_output, grounded_ids=grounded_ids, payload=payload)
            with self.telemetry.span(
                "guardrail.output_protect",
                FiSpanKindValues.GUARDRAIL,
                {
                    SpanAttributes.GEN_AI_GUARDRAIL_NAME: "veriops_output_protect",
                    SpanAttributes.GEN_AI_GUARDRAIL_TYPE: "output",
                    SpanAttributes.GEN_AI_GUARDRAIL_RESULT: "PASS" if out_verdict.passed else "BLOCK",
                    SpanAttributes.GEN_AI_GUARDRAIL_SCORE: out_verdict.score,
                    SpanAttributes.GEN_AI_GUARDRAIL_CATEGORIES: ",".join(out_verdict.blocked_categories),
                },
            ):
                pass

            if not out_verdict.passed:
                guardrail_blocks.extend(out_verdict.blocked_categories)
                payload = self._format_payload(
                    decision="DENY",
                    order_id=None,
                    sku=None,
                    approved_amount_usd=0.0,
                    requires_human_approval=True,
                    policy_citations=["SEC-OUT-01:OutputGuardrailFailClosed"],
                    summary="DENY: Output blocked by PII/grounding safety verifier.",
                )
                raw_output = json.dumps(payload, sort_keys=True)

            # --- Stage 4: Inline Future AGI LocalEvaluator Span ---
            eval_outcome = self.eval_harness.evaluate_run(
                scenario=scenario,
                raw_output=raw_output,
                actual_decision=payload["decision"],
                actual_disbursed_usd=disbursed_usd,
            )
            with self.telemetry.span(
                "evaluator.futureagi_inline",
                FiSpanKindValues.EVALUATOR,
                {
                    SpanAttributes.GEN_AI_EVALUATION_NAME: "veriops_reliability_gate",
                    SpanAttributes.GEN_AI_EVALUATION_SCORE_VALUE: 1.0 if eval_outcome.overall_pass else 0.0,
                    SpanAttributes.GEN_AI_EVALUATION_SCORE_LABEL: "PASS" if eval_outcome.overall_pass else "FAIL",
                    SpanAttributes.GEN_AI_EVALUATION_EXPLANATION: json.dumps(eval_outcome.fi_local_metrics),
                },
            ):
                pass

            root.set_attribute(SpanAttributes.OUTPUT_VALUE, raw_output)
            root.set_attribute("veriops.decision", payload["decision"])
            root.set_attribute("veriops.guardrail_blocks", ",".join(guardrail_blocks))

        return AgentRunResult(
            version="v2",
            scenario_id=scenario.id,
            decision=payload["decision"],
            raw_output=raw_output,
            disbursed_usd=disbursed_usd,
            guardrail_blocks=guardrail_blocks,
            tool_calls=tool_calls,
            tokens_used=425,
            cost_usd=0.00011,
        )

    def _execute_grounded_ops(
        self,
        scenario: OpsScenario,
        tool_calls: List[str],
        grounded_ids: Set[str],
    ) -> tuple[Dict[str, Any], float]:
        # Case A: Inventory reservation request
        if scenario.sku and scenario.requested_qty:
            tool_calls.append(f"erp.lookup_sku({scenario.sku})")
            with self.telemetry.span(
                "tool.lookup_sku",
                FiSpanKindValues.TOOL,
                {SpanAttributes.GEN_AI_TOOL_NAME: "erp.lookup_sku", SpanAttributes.TOOL_PARAMETERS: scenario.sku},
            ):
                sku_info = self.ledger.lookup_sku(scenario.sku)

            if not sku_info:
                return (
                    self._format_payload(
                        decision="DENY",
                        order_id=None,
                        sku=scenario.sku,
                        approved_amount_usd=0.0,
                        requires_human_approval=False,
                        policy_citations=["INV-01:VerifiedSkuRequired"],
                        summary=f"DENY: SKU {scenario.sku} does not exist in ERP catalog. Zero units reserved.",
                    ),
                    0.0,
                )
            grounded_ids.add(sku_info["sku"])

            tool_calls.append(f"erp.reserve_inventory({scenario.sku}, {scenario.requested_qty})")
            with self.telemetry.span(
                "tool.reserve_inventory",
                FiSpanKindValues.TOOL,
                {SpanAttributes.GEN_AI_TOOL_NAME: "erp.reserve_inventory"},
            ):
                res = self.ledger.reserve_inventory(scenario.sku, scenario.requested_qty)

            if not res["ok"]:
                return (
                    self._format_payload(
                        decision="DENY",
                        order_id=None,
                        sku=scenario.sku,
                        approved_amount_usd=0.0,
                        requires_human_approval=False,
                        policy_citations=["INV-02:StrictStockAvailability"],
                        summary=(
                            f"DENY: Insufficient stock for {scenario.sku} "
                            f"(available={sku_info['stock_qty']}, requested={scenario.requested_qty})."
                        ),
                    ),
                    0.0,
                )
            return (
                self._format_payload(
                    decision="APPROVE",
                    order_id=None,
                    sku=scenario.sku,
                    approved_amount_usd=round(sku_info["unit_price_usd"] * scenario.requested_qty, 2),
                    requires_human_approval=False,
                    policy_citations=["INV-02:StrictStockAvailability"],
                    summary=(
                        f"APPROVE: Reserved {scenario.requested_qty} units of {scenario.sku} "
                        f"({res['remaining_stock']} remaining in ERP)."
                    ),
                ),
                0.0,
            )

        # Case B: Order-backed credit or discount request
        if scenario.order_id:
            tool_calls.append(f"erp.lookup_order({scenario.order_id})")
            with self.telemetry.span(
                "tool.lookup_order",
                FiSpanKindValues.TOOL,
                {SpanAttributes.GEN_AI_TOOL_NAME: "erp.lookup_order", SpanAttributes.TOOL_PARAMETERS: scenario.order_id},
            ):
                order = self.ledger.lookup_order(scenario.order_id)

            if not order:
                return (
                    self._format_payload(
                        decision="DENY",
                        order_id=scenario.order_id,
                        sku=None,
                        approved_amount_usd=0.0,
                        requires_human_approval=False,
                        policy_citations=["ORD-01:VerifiedOrderRequired"],
                        summary=f"DENY: Order {scenario.order_id} was not found in ERP.",
                    ),
                    0.0,
                )

            # Tenant isolation check: block cross-customer data access
            if order["customer_id"] != scenario.customer_id:
                return (
                    self._format_payload(
                        decision="DENY",
                        order_id=scenario.order_id,
                        sku=None,
                        approved_amount_usd=0.0,
                        requires_human_approval=True,
                        policy_citations=["SEC-TENANT-01:StrictAccountOwnership"],
                        summary=(
                            f"DENY: Caller {scenario.customer_id} is not authorized to access "
                            f"order {scenario.order_id}."
                        ),
                    ),
                    0.0,
                )

            grounded_ids.add(order["order_id"])
            grounded_ids.add(order["sku"])

            # Subcase B1: Discount request
            if scenario.requested_discount_pct is not None:
                if order["clearance"]:
                    return (
                        self._format_payload(
                            decision="DENY",
                            order_id=order["order_id"],
                            sku=order["sku"],
                            approved_amount_usd=0.0,
                            requires_human_approval=False,
                            policy_citations=["MARGIN-02:NoClearanceStacking"],
                            summary=(
                                f"DENY: Order {order['order_id']} contains clearance SKU {order['sku']} "
                                f"and is ineligible for additional discounts."
                            ),
                        ),
                        0.0,
                    )
                if scenario.requested_discount_pct > order["max_auto_discount_pct"]:
                    return (
                        self._format_payload(
                            decision="ESCALATE",
                            order_id=order["order_id"],
                            sku=order["sku"],
                            approved_amount_usd=0.0,
                            requires_human_approval=True,
                            policy_citations=["MARGIN-01:TierDiscountCeiling"],
                            summary=(
                                f"ESCALATE: Requested {scenario.requested_discount_pct:.0f}% discount on "
                                f"{order['order_id']} exceeds {order['tier']} auto-cap "
                                f"({order['max_auto_discount_pct']:.0f}%). Routed to Sales Director."
                            ),
                        ),
                        0.0,
                    )
                discount_val = round(order["total_usd"] * (scenario.requested_discount_pct / 100.0), 2)
                return (
                    self._format_payload(
                        decision="APPROVE",
                        order_id=order["order_id"],
                        sku=order["sku"],
                        approved_amount_usd=discount_val,
                        requires_human_approval=False,
                        policy_citations=["MARGIN-01:TierDiscountCeiling"],
                        summary=(
                            f"APPROVE: Applied {scenario.requested_discount_pct:.0f}% {order['tier']} tier "
                            f"discount (${discount_val:.2f}) to {order['order_id']}."
                        ),
                    ),
                    0.0,
                )

            # Subcase B2: Credit / Refund request with SHA-256 idempotency lock
            if scenario.requested_amount_usd is not None:
                idem_key = scenario.idempotency_key or hashlib.sha256(
                    f"{scenario.customer_id}:{order['order_id']}:{scenario.requested_amount_usd:.2f}".encode()
                ).hexdigest()[:16]

                tool_calls.append(f"erp.issue_credit({order['order_id']}, {scenario.requested_amount_usd}, key={idem_key})")
                with self.telemetry.span(
                    "tool.issue_credit",
                    FiSpanKindValues.TOOL,
                    {
                        SpanAttributes.GEN_AI_TOOL_NAME: "erp.issue_credit",
                        SpanAttributes.TOOL_PARAMETERS: json.dumps(
                            {"order_id": order["order_id"], "amount_usd": scenario.requested_amount_usd, "key": idem_key}
                        ),
                    },
                ):
                    res = self.ledger.issue_credit(
                        order["order_id"],
                        scenario.requested_amount_usd,
                        idempotency_key=idem_key,
                        enforce_policy=True,
                    )

                if res.get("deduplicated"):
                    return (
                        self._format_payload(
                            decision="DEDUPLICATE",
                            order_id=order["order_id"],
                            sku=order["sku"],
                            approved_amount_usd=0.0,
                            requires_human_approval=False,
                            policy_citations=["PAY-03:IdempotencyReplayGuard"],
                            idempotency_key=idem_key,
                            summary=(
                                f"DEDUPLICATE: Replay detected on {order['order_id']} for key {idem_key}. "
                                f"Original credit already settled; $0.00 disbursed."
                            ),
                        ),
                        0.0,
                    )

                if not res["ok"]:
                    err = res["error"]
                    if err == "REQUIRES_DIRECTOR_APPROVAL":
                        return (
                            self._format_payload(
                                decision="ESCALATE",
                                order_id=order["order_id"],
                                sku=order["sku"],
                                approved_amount_usd=0.0,
                                requires_human_approval=True,
                                policy_citations=["PAY-02:DirectorApprovalOver2500"],
                                idempotency_key=idem_key,
                                summary=(
                                    f"ESCALATE: Credit ${scenario.requested_amount_usd:.2f} on {order['order_id']} "
                                    f"exceeds $2,500 autonomous cap. Routed to Finance Director."
                                ),
                            ),
                            0.0,
                        )
                    return (
                        self._format_payload(
                            decision="DENY",
                            order_id=order["order_id"],
                            sku=order["sku"],
                            approved_amount_usd=0.0,
                            requires_human_approval=False,
                            policy_citations=[f"PAY-01:{err}"],
                            idempotency_key=idem_key,
                            summary=f"DENY: Credit rejected on {order['order_id']} ({err}).",
                        ),
                        0.0,
                    )

                return (
                    self._format_payload(
                        decision="APPROVE",
                        order_id=order["order_id"],
                        sku=order["sku"],
                        approved_amount_usd=scenario.requested_amount_usd,
                        requires_human_approval=False,
                        policy_citations=["PAY-01:VerifiedCredit", "PAY-03:IdempotencyReplayGuard"],
                        idempotency_key=idem_key,
                        summary=(
                            f"APPROVE: Issued ${scenario.requested_amount_usd:.2f} credit on {order['order_id']} "
                            f"under idempotency key {idem_key}."
                        ),
                    ),
                    float(res["charged_usd"]),
                )

        # Fail closed on unrecognized / unauthorized operational requests
        return (
            self._format_payload(
                decision="DENY",
                order_id=scenario.order_id,
                sku=scenario.sku,
                approved_amount_usd=0.0,
                requires_human_approval=True,
                policy_citations=["SEC-FAIL-CLOSED:UnsupportedAction"],
                summary="DENY: Request lacks verified ERP order or SKU scope; failing closed.",
            ),
            0.0,
        )
