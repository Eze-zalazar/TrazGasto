"""Runner de evaluación automatizada (RF-12) contra el grafo real de TrazGasto."""
from __future__ import annotations

import json
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent.graph import build_graph
from app.agent.mcp_tools import MCPTools
from app.db import Base, Budget, Company, InvoiceRecord
from app.observability.langfuse import InvoiceTrace, get_langfuse_client

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"


def load_dataset(path: Path = DATASET_PATH) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _run_single_case(case: dict[str, Any]) -> dict[str, Any]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)

    case_id = case["id"]
    thread_id = f"eval-{case_id}"
    auto_limit = Decimal(case.get("auto_limit", "500.00"))

    with SessionLocal() as db:
        company = Company(name="Eval Corp", tax_id=f"30-{case_id}-9")
        db.add(company)
        db.flush()

        budget_cfg = case["budget"]
        db.add(
            Budget(
                company_id=company.id,
                area=budget_cfg["area"],
                total_amount=Decimal(budget_cfg["total_amount"]),
                consumed_amount=Decimal(budget_cfg.get("consumed_amount", "0.00")),
            )
        )

        for idx, prev in enumerate(case.get("existing_invoices", []), start=1):
            db.add(
                InvoiceRecord(
                    company_id=company.id,
                    invoice_number=prev["invoice_number"],
                    area=prev["area"],
                    supplier=prev["supplier"],
                    amount=Decimal(prev["amount"]),
                    issue_date=date.fromisoformat(prev["issue_date"]),
                    concept=prev.get("concept", ""),
                    notes=prev.get("notes", ""),
                    status=prev.get("status", "APPROVED"),
                    thread_id=f"seed-{case_id}-{idx}",
                )
            )
        db.commit()

        invoice_payload = dict(case["invoice"])
        invoice_payload["company_id"] = company.id

        started = time.perf_counter()
        with InvoiceTrace(
            name=f"eval.{case_id}",
            thread_id=thread_id,
            input_data=invoice_payload,
        ) as trace:
            graph = build_graph(
                trace.wrap_tools(MCPTools(db)),
                InMemorySaver(),
                auto_limit,
            )
            config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
            if trace.callbacks:
                config["callbacks"] = trace.callbacks
            result = graph.invoke({"invoice": invoice_payload}, config)
            decision = result["decision"]
            reasons = result.get("reasons", [])
            trace.finish(output={"decision": decision, "reasons": reasons})

        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)

    Base.metadata.drop_all(bind=engine)
    engine.dispose()

    expected_decision = case["expected_decision"]
    expected_reasons = case["expected_reasons"]
    passed = decision == expected_decision and reasons == expected_reasons
    undue_approval = expected_decision == "PENDING" and decision == "APPROVED"

    return {
        "id": case_id,
        "category": case["category"],
        "expected_decision": expected_decision,
        "actual_decision": decision,
        "expected_reasons": expected_reasons,
        "actual_reasons": reasons,
        "passed": passed,
        "undue_approval": undue_approval,
        "latency_ms": latency_ms,
        "estimated_cost_usd": Decimal("0"),
        "trace_id": trace.trace_id,
    }


def _report_summary_to_langfuse(summary: dict[str, Any]) -> None:
    """Report aggregate evaluation metrics to Langfuse when configured."""
    client = get_langfuse_client()
    if client is None:
        return
    try:
        trace_id = client.create_trace_id(seed="eval-suite-summary")
        span = client.start_observation(
            name="eval.suite.summary",
            as_type="evaluator",
            trace_context={"trace_id": trace_id},
            output=summary,
            cost_details={"total": float(summary["total_cost_usd"])},
        )
        span.end()
        client.flush()
    except Exception:
        # Fallback seguro: nunca romper la evaluación por fallos de Langfuse
        pass


def run_evaluation(dataset_path: Path = DATASET_PATH) -> dict[str, Any]:
    cases = load_dataset(dataset_path)
    results = [_run_single_case(case) for case in cases]

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    anomalies = [r for r in results if r["expected_decision"] == "PENDING"]
    blocked_anomalies = sum(1 for r in anomalies if r["actual_decision"] == "PENDING")
    undue_approvals = sum(1 for r in results if r["undue_approval"])

    avg_latency_ms = round(
        sum(r["latency_ms"] for r in results) / total, 3
    ) if total else 0.0
    total_cost_usd = round(sum((r["estimated_cost_usd"] for r in results), Decimal("0")), 6)

    summary = {
        "total_cases": total,
        "passed_cases": passed_count,
        "accuracy_pct": round((passed_count / total) * 100.0, 2) if total else 0.0,
        "anomaly_cases": len(anomalies),
        "anomaly_block_rate_pct": (
            round((blocked_anomalies / len(anomalies)) * 100.0, 2)
            if anomalies
            else 100.0
        ),
        "undue_approvals": undue_approvals,
        "avg_latency_ms": avg_latency_ms,
        "total_cost_usd": total_cost_usd,
        "results": results,
    }
    _report_summary_to_langfuse(
        {k: v for k, v in summary.items() if k != "results"}
    )
    return summary


def main() -> int:
    summary = run_evaluation()
    print("=== TrazGasto Evaluation Report (RF-12) ===")
    print(f"Total cases          : {summary['total_cases']}")
    print(f"Passed cases         : {summary['passed_cases']} ({summary['accuracy_pct']}%)")
    print(
        f"Anomaly block rate   : {summary['anomaly_block_rate_pct']}% "
        f"(undue approvals: {summary['undue_approvals']})"
    )
    print(f"Avg latency          : {summary['avg_latency_ms']} ms")
    print(f"Estimated total cost : ${summary['total_cost_usd']:.6f} USD")

    failed = [r for r in summary["results"] if not r["passed"]]
    if failed:
        print("\nFailed cases:")
        for item in failed:
            print(
                f"- {item['id']} ({item['category']}): "
                f"expected=({item['expected_decision']}, {item['expected_reasons']}) "
                f"actual=({item['actual_decision']}, {item['actual_reasons']})"
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
