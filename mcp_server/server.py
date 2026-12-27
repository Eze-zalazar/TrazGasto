from datetime import date
from decimal import Decimal, InvalidOperation
import json

from fastmcp import FastMCP
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.tools import BudgetInfo, DuplicateCheckResult
from app.db import ApprovalRequest, Budget, InvoiceRecord
from app.db.session import get_session_factory

mcp = FastMCP("trazgasto-mcp")


def fetch_budget(db: Session, company_id: int, area: str) -> BudgetInfo:
    budget = db.scalar(
        select(Budget).where(
            Budget.company_id == company_id,
            Budget.area == area,
        )
    )
    if budget is None:
        raise ValueError(f"Budget not found for company_id={company_id}, area={area}")
    return {
        "total": Decimal(budget.total_amount),
        "consumed": Decimal(budget.consumed_amount),
        "available": budget.available_amount,
    }


REQUIRED_APPROVAL_FIELDS = ("company_id", "invoice_number", "supplier", "amount")
REQUIRED_INVOICE_FIELDS = (*REQUIRED_APPROVAL_FIELDS, "issue_date")


def _parse_invoice_input(
    invoice: dict, *, required_fields: tuple[str, ...] = REQUIRED_INVOICE_FIELDS
) -> tuple[int, str, str, Decimal, date | None]:
    if not isinstance(invoice, dict) or any(
        key not in invoice for key in required_fields
    ):
        raise ValueError("Invalid invoice payload: missing required fields")
    company_id = invoice["company_id"]
    if isinstance(company_id, bool) or not isinstance(company_id, int) or company_id <= 0:
        raise ValueError("Invalid invoice payload: company_id must be a positive integer")
    try:
        amount = Decimal(str(invoice["amount"]))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Invalid invoice payload: invalid amount") from exc
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValueError("Invalid invoice payload: amount must be positive with at most 2 decimals")
    issue_date_val = invoice.get("issue_date")
    if issue_date_val is None:
        if "issue_date" in required_fields:
            raise ValueError("Invalid invoice payload: invalid issue_date")
        parsed_date = None
    else:
        try:
            parsed_date = (
                issue_date_val
                if isinstance(issue_date_val, date)
                else date.fromisoformat(str(issue_date_val))
            )
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid invoice payload: invalid issue_date") from exc
    return company_id, invoice["invoice_number"], invoice["supplier"], amount, parsed_date


def find_duplicate_invoice(db: Session, invoice: dict) -> DuplicateCheckResult:
    company_id, invoice_number, supplier, amount, parsed_date = _parse_invoice_input(
        invoice
    )
    stmt = select(InvoiceRecord).where(
        InvoiceRecord.company_id == company_id,
        InvoiceRecord.invoice_number == invoice_number,
        InvoiceRecord.supplier == supplier,
        InvoiceRecord.amount == amount,
        InvoiceRecord.issue_date == parsed_date,
    )
    if "id" in invoice and invoice["id"] is not None:
        stmt = stmt.where(InvoiceRecord.id != invoice["id"])

    match = db.scalar(stmt.order_by(InvoiceRecord.id))
    if match is None:
        return {"is_duplicate": False, "match": None}
    return {
        "is_duplicate": True,
        "match": {
            "id": match.id,
            "invoice_number": match.invoice_number,
            "supplier": match.supplier,
            "amount": Decimal(match.amount),
            "issue_date": match.issue_date.isoformat(),
            "status": match.status,
        },
    }


@mcp.tool()
def get_budget(company_id: int, area: str) -> dict[str, str]:
    """Return total, consumed and available budget for a company and area."""
    with get_session_factory()() as db:
        info = fetch_budget(db, company_id, area)
    return {
        "total": str(info["total"]),
        "consumed": str(info["consumed"]),
        "available": str(info["available"]),
    }


@mcp.tool()
def check_duplicate_invoice(invoice: dict) -> dict:
    """Check if an invoice already exists by number, supplier, amount and date."""
    with get_session_factory()() as db:
        result = find_duplicate_invoice(db, invoice)
    if result["match"] is None:
        return {"is_duplicate": False, "match": None}
    return {
        "is_duplicate": True,
        "match": {
            **result["match"],
            "amount": str(result["match"]["amount"]),
        },
    }


def upsert_approval_request(
    db: Session,
    thread_id: str,
    invoice: dict,
    reasons: list[str],
    *,
    commit: bool = True,
) -> ApprovalRequest:
    existing = db.scalar(
        select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
    )
    if existing is not None:
        return existing

    company_id, invoice_number, supplier, amount, _ = _parse_invoice_input(
        invoice, required_fields=REQUIRED_APPROVAL_FIELDS
    )
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise ValueError("Invalid reasons: expected a list of strings")

    invoice_id = invoice.get("id")
    if invoice_id is None:
        inv_row = db.scalar(
            select(InvoiceRecord).where(InvoiceRecord.thread_id == thread_id)
        )
        if inv_row is not None:
            invoice_id = inv_row.id

    request = ApprovalRequest(
        thread_id=thread_id,
        invoice_id=invoice_id,
        company_id=company_id,
        invoice_number=invoice_number,
        supplier=supplier,
        amount=amount,
        reasons=json.dumps(reasons),
        status="PENDING",
    )
    db.add(request)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
        )
        if existing is not None:
            return existing
        raise
    if commit:
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(
                select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
            )
            if existing is not None:
                return existing
            raise
        db.refresh(request)
    return request


@mcp.tool()
def create_approval_request(
    thread_id: str, invoice: dict, reasons: list[str]
) -> dict:
    """Create a human approval request idempotently by thread_id."""
    with get_session_factory()() as db:
        req = upsert_approval_request(db, thread_id, invoice, reasons)
    return {
        "id": req.id,
        "thread_id": req.thread_id,
        "status": req.status,
        "amount": str(req.amount),
        "reasons": json.loads(req.reasons),
    }
