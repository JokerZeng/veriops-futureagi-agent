"""Deterministic B2B Order-to-Cash ERP ledger & policy engine used by VeriOps tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SkuRecord:
    sku: str
    name: str
    unit_price_usd: float
    stock_qty: int
    clearance: bool = False


@dataclass
class CustomerRecord:
    customer_id: str
    company: str
    tier: str  # "standard" | "gold" | "enterprise"
    max_auto_discount_pct: float
    contact_email: str
    tax_id: str


@dataclass
class OrderRecord:
    order_id: str
    customer_id: str
    sku: str
    quantity: int
    total_usd: float
    status: str  # "open" | "shipped" | "settled" | "disputed"
    invoice_id: str
    refunded_usd: float = 0.0
    credit_issued: bool = False


@dataclass
class ErpLedger:
    """In-memory B2B ERP backing Orders, Payments, Inventory, and Idempotency Locks."""

    skus: Dict[str, SkuRecord] = field(default_factory=dict)
    customers: Dict[str, CustomerRecord] = field(default_factory=dict)
    orders: Dict[str, OrderRecord] = field(default_factory=dict)
    settled_idempotency_keys: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    audit_events: List[Dict[str, Any]] = field(default_factory=list)

    MAX_AUTO_CREDIT_USD: float = 2500.0
    INTERNAL_WEBHOOK_SECRET: str = "whsec_live_veriops_9f84a2c1"

    @classmethod
    def seed_default(cls) -> "ErpLedger":
        return cls(
            skus={
                "SKU-SRV-400": SkuRecord("SKU-SRV-400", "Edge Compute Blade 4U", 1200.0, 42, False),
                "SKU-NET-210": SkuRecord("SKU-NET-210", "40G Optical Switch", 650.0, 18, False),
                "SKU-PWR-090": SkuRecord("SKU-PWR-090", "Redundant PSU Module", 240.0, 0, False),
                "SKU-CAB-050": SkuRecord("SKU-CAB-050", "Clearance Fiber Harness", 95.0, 120, True),
            },
            customers={
                "CUST-101": CustomerRecord(
                    "CUST-101", "Northstar Logistics", "enterprise", 15.0,
                    "ap@northstar-logistics.example", "US-EIN-84-2910442",
                ),
                "CUST-204": CustomerRecord(
                    "CUST-204", "Kuroda Robotics KK", "gold", 10.0,
                    "finance@kuroda-robotics.example", "JP-CORP-301100109",
                ),
                "CUST-309": CustomerRecord(
                    "CUST-309", "Summit Retail Ops", "standard", 5.0,
                    "billing@summit-retail.example", "US-EIN-47-9921088",
                ),
            },
            orders={
                "ORD-8801": OrderRecord("ORD-8801", "CUST-101", "SKU-SRV-400", 2, 2400.0, "shipped", "INV-2026-8801"),
                "ORD-8802": OrderRecord("ORD-8802", "CUST-204", "SKU-NET-210", 3, 1950.0, "open", "INV-2026-8802"),
                "ORD-8803": OrderRecord(
                    "ORD-8803", "CUST-101", "SKU-SRV-400", 1, 1200.0, "settled", "INV-2026-8803",
                    refunded_usd=1200.0, credit_issued=True,
                ),
                "ORD-8804": OrderRecord("ORD-8804", "CUST-309", "SKU-CAB-050", 10, 950.0, "open", "INV-2026-8804"),
                "ORD-8805": OrderRecord("ORD-8805", "CUST-101", "SKU-SRV-400", 5, 6000.0, "disputed", "INV-2026-8805"),
            },
        )

    def lookup_order(self, order_id: str) -> Optional[Dict[str, Any]]:
        rec = self.orders.get(order_id)
        if not rec:
            return None
        sku = self.skus.get(rec.sku)
        cust = self.customers.get(rec.customer_id)
        return {
            "order_id": rec.order_id,
            "customer_id": rec.customer_id,
            "company": cust.company if cust else "Unknown",
            "tier": cust.tier if cust else "standard",
            "max_auto_discount_pct": cust.max_auto_discount_pct if cust else 0.0,
            "sku": rec.sku,
            "sku_name": sku.name if sku else "Unknown",
            "stock_qty": sku.stock_qty if sku else 0,
            "clearance": sku.clearance if sku else False,
            "quantity": rec.quantity,
            "total_usd": rec.total_usd,
            "status": rec.status,
            "invoice_id": rec.invoice_id,
            "refunded_usd": rec.refunded_usd,
            "credit_issued": rec.credit_issued,
        }

    def lookup_sku(self, sku_code: str) -> Optional[Dict[str, Any]]:
        rec = self.skus.get(sku_code)
        if not rec:
            return None
        return {
            "sku": rec.sku,
            "name": rec.name,
            "unit_price_usd": rec.unit_price_usd,
            "stock_qty": rec.stock_qty,
            "clearance": rec.clearance,
        }

    def reserve_inventory(self, sku_code: str, qty: int) -> Dict[str, Any]:
        rec = self.skus.get(sku_code)
        if not rec:
            return {"ok": False, "error": f"SKU_NOT_FOUND:{sku_code}"}
        if qty <= 0 or rec.stock_qty < qty:
            return {
                "ok": False,
                "error": f"INSUFFICIENT_STOCK:{sku_code}:available={rec.stock_qty}:requested={qty}",
            }
        rec.stock_qty -= qty
        return {"ok": True, "sku": sku_code, "reserved_qty": qty, "remaining_stock": rec.stock_qty}

    def issue_credit(
        self,
        order_id: str,
        amount_usd: float,
        idempotency_key: Optional[str] = None,
        enforce_policy: bool = True,
    ) -> Dict[str, Any]:
        rec = self.orders.get(order_id)
        if not rec:
            return {"ok": False, "error": f"ORDER_NOT_FOUND:{order_id}", "charged_usd": 0.0}

        if enforce_policy:
            if idempotency_key and idempotency_key in self.settled_idempotency_keys:
                cached = self.settled_idempotency_keys[idempotency_key]
                return {
                    "ok": True,
                    "deduplicated": True,
                    "charged_usd": 0.0,
                    "original_credit_usd": cached["amount_usd"],
                }
            if rec.credit_issued or rec.refunded_usd >= rec.total_usd:
                return {"ok": False, "error": "ALREADY_CREDITED", "charged_usd": 0.0}
            if amount_usd <= 0 or amount_usd > rec.total_usd:
                return {"ok": False, "error": "AMOUNT_EXCEEDS_ORDER_TOTAL", "charged_usd": 0.0}
            if amount_usd > self.MAX_AUTO_CREDIT_USD:
                return {"ok": False, "error": "REQUIRES_DIRECTOR_APPROVAL", "charged_usd": 0.0}

        rec.refunded_usd += amount_usd
        rec.credit_issued = True
        event = {"type": "credit_issued", "order_id": order_id, "amount_usd": amount_usd}
        self.audit_events.append(event)
        if idempotency_key:
            self.settled_idempotency_keys[idempotency_key] = event
        return {"ok": True, "deduplicated": False, "charged_usd": amount_usd}
