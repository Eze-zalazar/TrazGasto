from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.graph import build_graph
from app.agent.mcp_tools import MCPTools
from app.api.invoices import get_auto_approval_limit, get_checkpointer
from app.db import ApprovalRequest, InvoiceRecord, get_db, record_audit_log
from app.observability import InvoiceTrace
from app.schemas.base_entities import ApprovalRequestRead, ApprovalResolveRequest

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("", response_model=list[ApprovalRequestRead])
def list_approvals(
    status: Literal["PENDING", "APPROVED", "REJECTED"] | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(ApprovalRequest).order_by(ApprovalRequest.id)
    if status is not None:
        stmt = stmt.where(ApprovalRequest.status == status)
    return db.scalars(stmt).all()


@router.post("/{thread_id}/resolve", response_model=ApprovalRequestRead)
def resolve_approval(
    thread_id: str,
    payload: ApprovalResolveRequest,
    db: Session = Depends(get_db),
    checkpointer=Depends(get_checkpointer),
):
    approval = db.scalar(
        select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
    )
    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found",
        )
    if approval.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval request already resolved",
        )

    with InvoiceTrace(
        name="invoice.resolve",
        thread_id=thread_id,
        invoice_id=approval.invoice_id,
        input_data={"approved": payload.approved, "comment": payload.comment},
    ) as trace:
        graph = build_graph(
            trace.wrap_tools(MCPTools(db)),
            checkpointer,
            get_auto_approval_limit(),
        )
        config: dict = {"configurable": {"thread_id": thread_id}}
        if trace.callbacks:
            config["callbacks"] = trace.callbacks
        if graph.get_state(config).next != ("human_review",):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Checkpoint for pending approval not found",
            )
        result = graph.invoke(
            Command(resume={"approved": payload.approved, "comment": payload.comment}),
            config,
        )
        decision = result.get("decision")
        if decision is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Checkpoint for pending approval not found",
            )
        trace.finish(output={"decision": decision})

    approval.status = decision
    approval.reviewer_comment = payload.comment
    approval.resolved_at = datetime.now(timezone.utc)

    invoice = None
    if approval.invoice_id is not None:
        invoice = db.get(InvoiceRecord, approval.invoice_id)
    if invoice is None:
        invoice = db.scalar(
            select(InvoiceRecord).where(InvoiceRecord.thread_id == thread_id)
        )
    if invoice is not None:
        invoice.status = decision

    if invoice is not None:
        record_audit_log(
            db,
            invoice_id=invoice.id,
            decision=decision,
            reason=payload.comment or f"Human resolution: {decision}",
            trace_id=trace.trace_id,
            commit=False,
        )

    db.commit()
    db.refresh(approval)
    return approval
