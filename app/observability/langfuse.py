from decimal import Decimal
import logging
import os
import time
from collections.abc import Callable
from typing import Any, TypeVar

from app.agent.tools import BudgetInfo, DuplicateCheckResult, Tools

logger = logging.getLogger(__name__)

T = TypeVar("T")


def is_langfuse_configured() -> bool:
    """Return True when minimal Langfuse credentials are present in env."""
    return bool(
        os.environ.get("LANGFUSE_PUBLIC_KEY")
        and os.environ.get("LANGFUSE_SECRET_KEY")
    )


def get_langfuse_client() -> Any | None:
    """Create a Langfuse client if configured, or None as a safe fallback."""
    if not is_langfuse_configured():
        return None
    try:
        from langfuse import Langfuse

        host = os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL")
        kwargs: dict[str, Any] = {
            "public_key": os.environ["LANGFUSE_PUBLIC_KEY"],
            "secret_key": os.environ["LANGFUSE_SECRET_KEY"],
        }
        if host:
            kwargs["host"] = host
        return Langfuse(**kwargs)
    except Exception as exc:  # pragma: no cover - defensive fallback
        logger.warning("Failed to initialize Langfuse client: %s", exc)
        return None


def _build_langchain_callback(trace_id: str | None) -> list[Any]:
    """Build LangChain CallbackHandler if available, returning [] on failure."""
    if not trace_id or not is_langfuse_configured():
        return []
    try:
        from langfuse.langchain import CallbackHandler

        return [
            CallbackHandler(
                public_key=os.environ.get("LANGFUSE_PUBLIC_KEY"),
                trace_context={"trace_id": trace_id},
            )
        ]
    except Exception as exc:  # pragma: no cover - defensive fallback
        logger.warning("Failed to initialize Langfuse CallbackHandler: %s", exc)
        return []


class InvoiceTrace:
    """Safe observability context for an invoice processing or resolution run."""

    def __init__(
        self,
        *,
        name: str,
        thread_id: str,
        invoice_id: int | None = None,
        input_data: dict[str, Any] | None = None,
        client: Any | None = None,
        use_default_client: bool = True,
    ) -> None:
        self.name = name
        self.thread_id = thread_id
        self.invoice_id = invoice_id
        self.input_data = input_data
        self._client = client if client is not None else (
            get_langfuse_client() if use_default_client else None
        )
        self.trace_id: str | None = None
        self.callbacks: list[Any] = []
        self.tool_calls: list[dict[str, Any]] = []
        self._root_span: Any | None = None
        self._started_at: float = 0.0
        self._finished: bool = False

    def __enter__(self) -> "InvoiceTrace":
        self._started_at = time.perf_counter()
        if self._client is None:
            return self
        try:
            self.trace_id = self._client.create_trace_id(seed=self.thread_id)
            self._root_span = self._client.start_observation(
                name=self.name,
                as_type="chain",
                trace_context={"trace_id": self.trace_id},
                input=self.input_data,
                metadata={
                    "thread_id": self.thread_id,
                    "invoice_id": self.invoice_id,
                },
            )
            self.callbacks = _build_langchain_callback(self.trace_id)
        except Exception as exc:
            logger.warning("Langfuse trace start failed, continuing without trace: %s", exc)
            self._client = None
            self._root_span = None
            self.trace_id = None
            self.callbacks = []
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if not self._finished:
            self.finish(error=exc_val)

    def wrap_tools(self, tools: Tools) -> Tools:
        """Return a tracked wrapper around Tools when Langfuse is active."""
        if self._client is None:
            return tools
        return TrackedTools(tools, self)

    def record_tool_call(
        self,
        tool_name: str,
        input_data: dict[str, Any],
        fn: Callable[[], T],
    ) -> T:
        """Execute a tool call and record its latency and outcome in Langfuse."""
        start = time.perf_counter()
        error: Exception | None = None
        result: Any = None
        try:
            result = fn()
            return result
        except Exception as exc:
            error = exc
            raise
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
            self.tool_calls.append({"name": tool_name, "latency_ms": latency_ms})
            if self._client is not None and self.trace_id is not None:
                try:
                    span = self._client.start_observation(
                        name=tool_name,
                        as_type="tool",
                        trace_context={"trace_id": self.trace_id},
                        input=input_data,
                        output=None if error else _safe_serialize(result),
                        metadata={"latency_ms": latency_ms},
                        level="ERROR" if error else "DEFAULT",
                        status_message=str(error) if error else None,
                    )
                    span.end()
                except Exception as exc:
                    logger.warning("Langfuse tool span failed for %s: %s", tool_name, exc)

    def finish(
        self,
        *,
        output: dict[str, Any] | None = None,
        usage_details: dict[str, int] | None = None,
        cost_details: dict[str, Decimal] | None = None,
        error: BaseException | None = None,
    ) -> None:
        """Finalize root span with latency, tokens, estimated cost, and flush."""
        if self._finished:
            return
        self._finished = True

        if self._client is None:
            return

        latency_ms = round((time.perf_counter() - self._started_at) * 1000.0, 3)
        usage = usage_details or {"input": 0, "output": 0, "total": 0}
        cost = cost_details or {"total": Decimal("0")}

        try:
            if self._root_span is not None:
                self._root_span.update(
                    output=output,
                    usage_details=usage,
                    cost_details=cost,
                    metadata={
                        "thread_id": self.thread_id,
                        "invoice_id": self.invoice_id,
                        "latency_ms": latency_ms,
                        "tools_invoked": [c["name"] for c in self.tool_calls],
                        "tool_latencies_ms": self.tool_calls,
                    },
                    level="ERROR" if error else "DEFAULT",
                    status_message=str(error) if error else None,
                )
                self._root_span.end()
            self._client.flush()
        except Exception as exc:
            logger.warning("Langfuse trace finish/flush failed: %s", exc)


class TrackedTools:
    """Proxy for Tools that records each invocation in InvoiceTrace."""

    def __init__(self, inner: Tools, trace: InvoiceTrace) -> None:
        self._inner = inner
        self._trace = trace

    def get_budget(self, company_id: int, area: str) -> BudgetInfo:
        return self._trace.record_tool_call(
            "get_budget",
            {"company_id": company_id, "area": area},
            lambda: self._inner.get_budget(company_id, area),
        )

    def check_duplicate_invoice(self, invoice: dict) -> DuplicateCheckResult:
        return self._trace.record_tool_call(
            "check_duplicate_invoice",
            {
                "company_id": invoice.get("company_id"),
                "invoice_number": invoice.get("invoice_number"),
                "supplier": invoice.get("supplier"),
            },
            lambda: self._inner.check_duplicate_invoice(invoice),
        )

    def create_approval_request(
        self, thread_id: str, invoice: dict, reasons: list[str]
    ) -> None:
        return self._trace.record_tool_call(
            "create_approval_request",
            {"thread_id": thread_id, "reasons": reasons},
            lambda: self._inner.create_approval_request(thread_id, invoice, reasons),
        )


def _safe_serialize(value: Any) -> Any:
    """Convert Decimal or nested structures into JSON-friendly values for tracing."""
    if isinstance(value, dict):
        return {k: _safe_serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_safe_serialize(v) for v in value]
    if hasattr(value, "__fspath__") or isinstance(value, Decimal):
        return str(value)
    return value
