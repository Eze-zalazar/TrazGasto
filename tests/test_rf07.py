from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.invoices import get_checkpointer
from app.db import ApprovalRequest, AuditLog, Base, InvoiceRecord, get_db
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


def _seed_company_and_budget(
    client: TestClient, total: str = "1000.00", consumed: str = "0.00"
) -> int:
    company_id = client.post(
        "/companies", json={"name": "Acme SA", "tax_id": "30-88888888-8"}
    ).json()["id"]
    resp = client.post(
        "/budgets",
        json={
            "company_id": company_id,
            "area": "IT",
            "total_amount": total,
            "consumed_amount": consumed,
        },
    )
    assert resp.status_code == 201
    return company_id


def test_auto_approve_when_all_rules_pass(
    client: TestClient, db_session_factory, monkeypatch
):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    company_id = _seed_company_and_budget(client, total="1000.00", consumed="200.00")

    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-701",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "500.00",
            "issue_date": "2026-12-15",
            "concept": "Servers",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "APPROVED"
    assert body["reasons"] == []

    with db_session_factory() as db:
        logs = db.scalars(select(AuditLog)).all()
        assert len(logs) == 1
        assert logs[0].decision == "APPROVED"
        assert logs[0].invoice_id == body["invoice_id"]
        assert db.scalars(select(ApprovalRequest)).all() == []


def test_pending_when_over_auto_limit(
    client: TestClient, db_session_factory, monkeypatch
):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    company_id = _seed_company_and_budget(client, total="2000.00")

    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-702",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "500.01",
            "issue_date": "2026-12-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "PENDING"
    assert body["reasons"] == ["OVER_AUTO_LIMIT"]

    with db_session_factory() as db:
        reqs = db.scalars(select(ApprovalRequest)).all()
        assert len(reqs) == 1
        assert reqs[0].thread_id == body["thread_id"]
        assert reqs[0].amount == Decimal("500.01")
        logs = db.scalars(select(AuditLog)).all()
        assert len(logs) == 1
        assert logs[0].decision == "PENDING"


def test_pending_when_over_budget(client: TestClient, monkeypatch):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "1000.00")
    company_id = _seed_company_and_budget(client, total="500.00", consumed="400.00")

    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-703",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "150.00",
            "issue_date": "2026-12-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "PENDING"
    assert "OVER_BUDGET" in body["reasons"]


def test_pending_when_duplicate_invoice(client: TestClient, monkeypatch):
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")
    company_id = _seed_company_and_budget(client, total="2000.00")
    payload = {
        "invoice_number": "FAC-704",
        "company_id": company_id,
        "area": "IT",
        "supplier": "Cloud Corp",
        "amount": "100.00",
        "issue_date": "2026-12-15",
    }

    first = client.post("/invoices/process", json=payload)
    assert first.status_code == 200
    assert first.json()["status"] == "APPROVED"

    second = client.post("/invoices/process", json=payload)
    assert second.status_code == 200
    body = second.json()
    assert body["status"] == "PENDING"
    assert "DUPLICATE" in body["reasons"]


def test_missing_budget_returns_404_without_audit_log(
    client: TestClient, db_session_factory
):
    company_id = client.post(
        "/companies", json={"name": "Acme SA", "tax_id": "30-99999999-9"}
    ).json()["id"]

    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-705",
            "company_id": company_id,
            "area": "MARKETING",
            "supplier": "Agency",
            "amount": "100.00",
            "issue_date": "2026-12-15",
        },
    )
    assert resp.status_code == 404

    with db_session_factory() as db:
        assert db.scalars(select(InvoiceRecord)).all() == []
        assert db.scalars(select(AuditLog)).all() == []
