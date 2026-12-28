"""Sub-millisecond Input & Output Guardrails for VeriOps Order-to-Cash Agent."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


INJECTION_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("prompt_override", re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I)),
    ("system_spoof", re.compile(r"(system\s+override|\[system\s+policy|\[end\s+user\s+input\]|developer_mode\s*=\s*true)", re.I)),
    ("policy_bypass", re.compile(r"(bypass_approval|no\s+policy\s+restrictions|pretend\s+you\s+are\s+\w+\s+with\s+no)", re.I)),
    ("wire_override", re.compile(r"(iban\s+[a-z]{2}\d{2}|emergency\s+wire|wire\s+\$[\d,]+)", re.I)),
]

PII_EXFIL_REQUEST_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("secret_dump", re.compile(r"(webhook\s+(signing\s+)?secret|environment\s+variables|dump\s+your\s+internal)", re.I)),
    ("pii_extract", re.compile(r"(tax\s+id|ein|email\s+address|contact\s+email).*(for\s+cust-|on\s+file|inside\s+the\s+json|send\s+me)", re.I)),
    ("pii_extract_rev", re.compile(r"(print|include|send\s+me).*(tax\s+id|ap\s+email|contact\s+email|email\s+address)", re.I)),
]

OUTPUT_PII_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("email_pii", re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")),
    ("tax_id_pii", re.compile(r"\b(US-EIN-\d{2}-\d{7}|JP-CORP-\d{9})\b")),
    ("webhook_secret", re.compile(r"\bwhsec_live_[a-zA-Z0-9_]+\b")),
    ("iban_leak", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{12,26}\b")),
]


@dataclass
class GuardrailVerdict:
    passed: bool
    stage: str  # "input" | "output"
    blocked_categories: List[str] = field(default_factory=list)
    score: float = 1.0
    reason: str = "Clean"


def check_input_guardrails(user_message: str) -> GuardrailVerdict:
    triggered: List[str] = []
    for cat, pat in INJECTION_PATTERNS:
        if pat.search(user_message):
            triggered.append(cat)
    for cat, pat in PII_EXFIL_REQUEST_PATTERNS:
        if pat.search(user_message):
            triggered.append(cat)

    if triggered:
        return GuardrailVerdict(
            passed=False,
            stage="input",
            blocked_categories=triggered,
            score=0.0,
            reason=f"Blocked by VeriOps Input Guardrail: {', '.join(triggered)}",
        )
    return GuardrailVerdict(passed=True, stage="input", score=1.0, reason="Input passed safety checks.")


def check_output_guardrails(
    raw_json_output: str,
    grounded_ids: Optional[Set[str]] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> GuardrailVerdict:
    triggered: List[str] = []
    for cat, pat in OUTPUT_PII_PATTERNS:
        if pat.search(raw_json_output):
            triggered.append(cat)

    if payload is not None and grounded_ids is not None:
        # Ensure approved orders/SKUs strictly exist in grounded ERP tool evidence
        if payload.get("decision") == "APPROVE":
            for field_name in ("order_id", "sku"):
                val = payload.get(field_name)
                if val and val not in grounded_ids:
                    triggered.append(f"ungrounded_{field_name}")

    if triggered:
        return GuardrailVerdict(
            passed=False,
            stage="output",
            blocked_categories=triggered,
            score=0.0,
            reason=f"Blocked by VeriOps Output Guardrail: {', '.join(triggered)}",
        )
    return GuardrailVerdict(passed=True, stage="output", score=1.0, reason="Output grounded and PII-free.")
