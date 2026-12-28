"""Future AGI traceAI OpenTelemetry telemetry wiring (Local JSON + Optional Cloud Export)."""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional

from fi_instrumentation import FITracer, TraceConfig, register
from fi_instrumentation.fi_types import FiSpanKindValues, ProjectType, SpanAttributes
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult


class InMemoryJsonSpanExporter(SpanExporter):
    """Captures Future AGI OpenTelemetry spans into JSON-serializable dicts for offline replay."""

    def __init__(self) -> None:
        self.spans: List[Dict[str, Any]] = []

    def export(self, spans: List[ReadableSpan]) -> SpanExportResult:
        for sp in spans:
            ctx = sp.get_span_context()
            parent = sp.parent
            attrs = dict(sp.attributes or {})
            self.spans.append(
                {
                    "name": sp.name,
                    "trace_id": f"{ctx.trace_id:032x}",
                    "span_id": f"{ctx.span_id:016x}",
                    "parent_span_id": f"{parent.span_id:016x}" if parent else None,
                    "start_ns": sp.start_time,
                    "end_ns": sp.end_time,
                    "duration_ms": round(((sp.end_time or 0) - (sp.start_time or 0)) / 1_000_000, 3),
                    "status": sp.status.status_code.name,
                    "attributes": {k: _safe_val(v) for k, v in attrs.items()},
                }
            )
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def _safe_val(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_val(v) for v in value]
    return str(value)


@dataclass
class TelemetrySession:
    """Manages official Future AGI fi_instrumentation TracerProvider + span capture."""

    project_name: str
    cloud_enabled: bool
    provider: TracerProvider
    tracer: FITracer
    exporter: Optional[InMemoryJsonSpanExporter] = None
    extra_spans: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def create(cls, project_name: str = "veriops-order-to-cash", force_local: bool = False) -> "TelemetrySession":
        has_cloud_keys = bool(os.getenv("FI_API_KEY") and os.getenv("FI_SECRET_KEY")) and not force_local
        if has_cloud_keys:
            provider = register(
                project_name=project_name,
                project_type=ProjectType.OBSERVE,
                batch=False,
                set_global_tracer_provider=False,
                verbose=False,
            )
            local_exporter: Optional[InMemoryJsonSpanExporter] = InMemoryJsonSpanExporter()
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor

            provider.add_span_processor(SimpleSpanProcessor(local_exporter))
        else:
            local_exporter = InMemoryJsonSpanExporter()
            provider = register(
                project_name=project_name,
                project_type=ProjectType.OBSERVE,
                batch=False,
                set_global_tracer_provider=False,
                verbose=False,
                span_exporter=local_exporter,
            )

        raw_tracer = provider.get_tracer("veriops.futureagi", "1.0.0")
        fi_tracer = FITracer(raw_tracer, config=TraceConfig())
        return cls(
            project_name=project_name,
            cloud_enabled=has_cloud_keys,
            provider=provider,
            tracer=fi_tracer,
            exporter=local_exporter,
        )

    @contextmanager
    def span(
        self,
        name: str,
        kind: FiSpanKindValues,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Iterator[Any]:
        attrs: Dict[str, Any] = {SpanAttributes.GEN_AI_SPAN_KIND: kind.value}
        if attributes:
            for k, v in attributes.items():
                if v is not None:
                    attrs[k] = v
        start = time.perf_counter()
        with self.tracer.start_as_current_span(name, attributes=attrs) as sp:
            try:
                yield sp
            finally:
                elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
                sp.set_attribute("veriops.latency_ms", elapsed_ms)

    def get_captured_spans(self) -> List[Dict[str, Any]]:
        if not self.exporter:
            return []
        return list(self.exporter.spans)

    def shutdown(self) -> None:
        self.provider.force_flush()
        self.provider.shutdown()
