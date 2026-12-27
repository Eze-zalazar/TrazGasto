from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import AuditLog, get_db
from app.schemas.base_entities import AuditLogRead

router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])


@router.get("", response_model=list[AuditLogRead])
def list_audit_logs(invoice_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.id)
    if invoice_id is not None:
        stmt = stmt.where(AuditLog.invoice_id == invoice_id)
    return db.scalars(stmt).all()
