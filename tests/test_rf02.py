from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, InvoiceRecord, get_db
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


def _create_company(client: TestClient) -> int:
    resp = client.post("/companies", json={"name": "Acme SA", "tax_id": "30-33333333-3"})
    assert resp.status_code == 201
    return resp.json()["id"]


def test_process_valid_invoice(client: TestClient, db_session_factory):
    company_id = _create_company(client)
    budget_resp = client.post(
        "/budgets",
        json={"company_id": company_id, "area": "IT", "total_amount": "1000.00"},
    )
    assert budget_resp.status_code == 201

    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "  FAC-0001  ",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "123.45",
            "issue_date": "2026-12-01",
            "concept": "Hosting",
            "notes": "",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "APPROVED"
    assert body["invoice_id"] > 0
    assert len(body["thread_id"]) > 0
    assert body["invoice"]["invoice_number"] == "FAC-0001"
    assert Decimal(body["invoice"]["amount"]) == Decimal("123.45")

    with db_session_factory() as db:
        rows = db.scalars(select(InvoiceRecord)).all()
        assert len(rows) == 1
        assert rows[0].amount == Decimal("123.45")
        assert rows[0].thread_id == body["thread_id"]


@pytest.mark.parametrize(
    "patch",
    [
        {"amount": "0"},
        {"amount": "-10.00"},
        {"amount": "10.123"},
        {"invoice_number": "   "},
        {"supplier": ""},
        {"issue_date": "not-a-date"},
        {"extra_field": "forbidden"},
    ],
)
def test_process_invalid_invoice_rejected_before_agent(
    client: TestClient, db_session_factory, patch: dict
):
    company_id = _create_company(client)
    payload = {
        "invoice_number": "FAC-0002",
        "company_id": company_id,
        "area": "IT",
        "supplier": "Cloud Corp",
        "amount": "100.00",
        "issue_date": "2026-12-01",
    }
    payload.update(patch)

    resp = client.post("/invoices/process", json=payload)
    assert resp.status_code == 422

    with db_session_factory() as db:
        assert db.scalars(select(InvoiceRecord)).all() == []


def test_process_invoice_missing_field_rejected(client: TestClient, db_session_factory):
    company_id = _create_company(client)
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-0003",
            "company_id": company_id,
            "area": "IT",
            "amount": "100.00",
            "issue_date": "2026-12-01",
        },
    )
    assert resp.status_code == 422
    with db_session_factory() as db:
        assert db.scalars(select(InvoiceRecord)).all() == []


def test_process_invoice_missing_company_rejected(
    client: TestClient, db_session_factory
):
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-0004",
            "company_id": 999,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "100.00",
            "issue_date": "2026-12-01",
        },
    )
    assert resp.status_code == 404
    with db_session_factory() as db:
        assert db.scalars(select(InvoiceRecord)).all() == []
