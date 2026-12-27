from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import (
    AuditLog,
    Base,
    Company,
    InvoiceRecord,
    get_db,
    record_audit_log,
)
from app.main import app


@pytest.fixture()
def db_session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TRIGGER tr_audit_logs_no_update
                BEFORE UPDATE ON audit_logs
                BEGIN
                    SELECT RAISE(ABORT, 'audit_logs is immutable');
                END;
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER tr_audit_logs_no_delete
                BEFORE DELETE ON audit_logs
                BEGIN
                    SELECT RAISE(ABORT, 'audit_logs is immutable');
                END;
                """
            )
        )
    yield TestingSessionLocal
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_session_factory):
    def override_get_db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _create_invoice(db) -> InvoiceRecord:
    company = Company(name="Acme SA", tax_id="30-44444444-4")
    db.add(company)
    db.flush()
    invoice = InvoiceRecord(
        company_id=company.id,
        invoice_number="FAC-100",
        area="IT",
        supplier="Cloud Corp",
        amount=Decimal("200.00"),
        issue_date=date(2026, 12, 1),
        concept="Hosting",
        notes="",
        status="RECEIVED",
        thread_id="thread-audit-1",
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


def test_record_and_list_audit_logs(client: TestClient, db_session_factory):
    with db_session_factory() as db:
        invoice = _create_invoice(db)
        entry = record_audit_log(
            db,
            invoice_id=invoice.id,
            decision="APPROVED",
            reason="Valid, within budget and under auto-approval limit",
            trace_id="langfuse-trace-123",
        )
        assert entry.id > 0
        assert entry.created_at is not None

    resp = client.get("/audit-logs", params={"invoice_id": invoice.id})
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["invoice_id"] == invoice.id
    assert items[0]["decision"] == "APPROVED"
    assert items[0]["trace_id"] == "langfuse-trace-123"
    assert items[0]["created_at"] is not None


def test_audit_log_orm_prevents_update_and_delete(db_session_factory):
    with db_session_factory() as db:
        invoice = _create_invoice(db)
        entry = record_audit_log(
            db,
            invoice_id=invoice.id,
            decision="PENDING",
            reason="OVER_AUTO_LIMIT",
        )

        entry.decision = "APPROVED"
        with pytest.raises(ValueError, match="immutable"):
            db.commit()
        db.rollback()

        persisted = db.get(AuditLog, entry.id)
        db.delete(persisted)
        with pytest.raises(ValueError, match="immutable"):
            db.commit()
        db.rollback()


def test_audit_log_db_trigger_prevents_raw_update_and_delete(db_session_factory):
    with db_session_factory() as db:
        invoice = _create_invoice(db)
        entry = record_audit_log(
            db,
            invoice_id=invoice.id,
            decision="REJECTED",
            reason="Rejected by reviewer",
            trace_id="trace-999",
        )

        with pytest.raises(IntegrityError):
            db.execute(
                text("UPDATE audit_logs SET decision = 'APPROVED' WHERE id = :id"),
                {"id": entry.id},
            )
            db.commit()
        db.rollback()

        with pytest.raises(IntegrityError):
            db.execute(
                text("DELETE FROM audit_logs WHERE id = :id"),
                {"id": entry.id},
            )
            db.commit()
        db.rollback()

        rows = db.scalars(select(AuditLog)).all()
        assert len(rows) == 1
        assert rows[0].decision == "REJECTED"


def test_record_audit_log_without_commit_persists_on_caller_commit(db_session_factory):
    with db_session_factory() as db:
        invoice = _create_invoice(db)
        entry = record_audit_log(
            db,
            invoice_id=invoice.id,
            decision="APPROVED",
            reason="Committed with state change",
            commit=False,
        )
        assert entry.id > 0
        db.commit()

    with db_session_factory() as db:
        logs = db.scalars(select(AuditLog)).all()
        assert len(logs) == 1
        assert logs[0].decision == "APPROVED"
