from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db import Company, InvoiceRecord, get_db
from app.schemas.invoice import Invoice, InvoiceProcessResponse

router = APIRouter(prefix="/invoices", tags=["invoices"])


@router.post("/process", response_model=InvoiceProcessResponse)
def process_invoice(payload: Invoice, db: Session = Depends(get_db)):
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
    db.commit()
    db.refresh(record)

    return InvoiceProcessResponse(
        invoice_id=record.id,
        thread_id=record.thread_id,
        status=record.status,
        invoice=payload,
    )
