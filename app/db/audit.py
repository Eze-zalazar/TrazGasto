from sqlalchemy.orm import Session

from .models import AuditLog


def record_audit_log(
    db: Session,
    *,
    invoice_id: int,
    decision: str,
    reason: str,
    trace_id: str | None = None,
    commit: bool = True,
) -> AuditLog:
    """Append an immutable audit log entry."""
    entry = AuditLog(
        invoice_id=invoice_id,
        decision=decision,
        reason=reason,
        trace_id=trace_id,
    )
    db.add(entry)
    if commit:
        db.commit()
        db.refresh(entry)
    else:
        db.flush()
    return entry
