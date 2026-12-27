from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.invoices import get_checkpointer
from app.db import ApprovalRequest, AuditLog, Base, Company, InvoiceRecord, get_db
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
    yield TestingSessionLocal
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_session_factory):
    saver = InMemorySaver()

    def override_get_db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_checkpointer] = lambda: saver
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _create_paused_invoice(client: TestClient, invoice_number: str = "FAC-901") -> dict:
    company_id = client.post(
        "/companies",
        json={"name": "Acme SA", "tax_id": f"30-{invoice_number}-9"},
    ).json()["id"]
    client.post(
        "/budgets",
        json={"company_id": company_id, "area": "IT", "total_amount": "5000.00"},
    )
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": invoice_number,
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "800.00",
            "issue_date": "2026-12-20",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "PENDING"
    return body


def test_resolve_approval_approved(client: TestClient, db_session_factory, monkeypatch):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    paused = _create_paused_invoice(client, "FAC-901")
    thread_id = paused["thread_id"]

    resp = client.post(
        f"/approvals/{thread_id}/resolve",
        json={"approved": True, "comment": "Aprobado por gerencia"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "APPROVED"
    assert body["reviewer_comment"] == "Aprobado por gerencia"
    assert body["resolved_at"] is not None

    with db_session_factory() as db:
        inv = db.get(InvoiceRecord, paused["invoice_id"])
        assert inv.status == "APPROVED"
        logs = db.scalars(
            select(AuditLog)
            .where(AuditLog.invoice_id == paused["invoice_id"])
            .order_by(AuditLog.id)
        ).all()
        assert [log.decision for log in logs] == ["PENDING", "APPROVED"]
        assert logs[-1].reason == "Aprobado por gerencia"


def test_resolve_approval_rejected(client: TestClient, db_session_factory, monkeypatch):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    paused = _create_paused_invoice(client, "FAC-902")
    thread_id = paused["thread_id"]

    resp = client.post(
        f"/approvals/{thread_id}/resolve",
        json={"approved": False, "comment": "Proveedor no autorizado"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "REJECTED"

    with db_session_factory() as db:
        inv = db.get(InvoiceRecord, paused["invoice_id"])
        assert inv.status == "REJECTED"
        logs = db.scalars(
            select(AuditLog)
            .where(AuditLog.invoice_id == paused["invoice_id"])
            .order_by(AuditLog.id)
        ).all()
        assert [log.decision for log in logs] == ["PENDING", "REJECTED"]


def test_resolve_missing_thread_returns_404(client: TestClient):
    resp = client.post(
        "/approvals/non-existent-thread/resolve",
        json={"approved": True, "comment": "OK"},
    )
    assert resp.status_code == 404


def test_resolve_twice_returns_409(client: TestClient, db_session_factory, monkeypatch):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    paused = _create_paused_invoice(client, "FAC-903")
    thread_id = paused["thread_id"]

    first = client.post(
        f"/approvals/{thread_id}/resolve",
        json={"approved": True, "comment": "OK"},
    )
    assert first.status_code == 200

    second = client.post(
        f"/approvals/{thread_id}/resolve",
        json={"approved": False, "comment": "Cambio de opinión"},
    )
    assert second.status_code == 409

    with db_session_factory() as db:
        req = db.scalar(
            select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
        )
        assert req.status == "APPROVED"
        logs = db.scalars(
            select(AuditLog).where(AuditLog.invoice_id == paused["invoice_id"])
        ).all()
        assert len(logs) == 2


def test_resolve_without_checkpoint_returns_409(client, db_session_factory):
    with db_session_factory() as db:
        company = Company(name="Acme SA", tax_id="30-90909090-9")
        db.add(company)
        db.flush()
        db.add(
            ApprovalRequest(
                thread_id="orphan-thread",
                company_id=company.id,
                invoice_number="FAC-904",
                supplier="Cloud Corp",
                amount=Decimal("800.00"),
                reasons='["OVER_AUTO_LIMIT"]',
                status="PENDING",
            )
        )
        db.commit()

    resp = client.post(
        "/approvals/orphan-thread/resolve",
        json={"approved": True, "comment": "OK"},
    )
    assert resp.status_code == 409

    with db_session_factory() as db:
        req = db.scalar(
            select(ApprovalRequest).where(ApprovalRequest.thread_id == "orphan-thread")
        )
        assert req.status == "PENDING"
        assert db.scalars(select(AuditLog)).all() == []
