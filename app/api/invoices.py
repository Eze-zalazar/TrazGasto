from decimal import Decimal
import os
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session

from app.agent.graph import build_graph
from app.agent.mcp_tools import MCPTools
from app.db import Company, InvoiceRecord, get_db, record_audit_log
from app.schemas.invoice import Invoice, InvoiceProcessResponse

router = APIRouter(prefix="/invoices", tags=["invoices"])

_default_checkpointer = InMemorySaver()


def get_checkpointer():
    return _default_checkpointer


def get_auto_approval_limit() -> Decimal:
    return Decimal(os.environ.get("AUTO_APPROVAL_LIMIT", "500.00"))


@router.post("/process", response_model=InvoiceProcessResponse)
def process_invoice(
    payload: Invoice,
    db: Session = Depends(get_db),
    checkpointer=Depends(get_checkpointer),
):
    if db.get(Company, payload.company_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Company not found"
        )

    thread_id = str(uuid4())
    record = InvoiceRecord(
        company_id=payload.company_id,
        invoice_number=payload.invoice_number,
        area=payload.area,
        supplier=payload.supplier,
        amount=payload.amount,
        issue_date=payload.issue_date,
        concept=payload.concept,
        notes=payload.notes,
        status="RECEIVED",
        thread_id=thread_id,
    )
    db.add(record)
    db.flush()

    invoice_data = payload.model_dump(mode="json")
    invoice_data["id"] = record.id

    graph = build_graph(MCPTools(db), checkpointer, get_auto_approval_limit())
    try:
        result = graph.invoke(
            {"invoice": invoice_data},
            {"configurable": {"thread_id": thread_id}},
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    decision = result["decision"]
    reasons = result.get("reasons", [])
    record.status = decision
    db.commit()
    db.refresh(record)

    audit_reason = ", ".join(reasons) if reasons else "Auto-approved"
    record_audit_log(
        db,
        invoice_id=record.id,
        decision=decision,
        reason=audit_reason,
    )

    return InvoiceProcessResponse(
        invoice_id=record.id,
        thread_id=record.thread_id,
        status=record.status,
        reasons=reasons,
        invoice=payload,
    )
