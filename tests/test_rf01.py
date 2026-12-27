from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, Budget, get_db
from app.main import app


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_companies_crud_and_duplicate_tax_id(client: TestClient):
    resp = client.post("/companies", json={"name": "Acme SA", "tax_id": "30-12345678-9"})
    assert resp.status_code == 201
    company = resp.json()
    assert company["name"] == "Acme SA"
    assert company["tax_id"] == "30-12345678-9"

    dup = client.post("/companies", json={"name": "Otra SA", "tax_id": "30-12345678-9"})
    assert dup.status_code == 409

    listed = client.get("/companies")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    fetched = client.get(f"/companies/{company['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == company["id"]

    missing = client.get("/companies/999")
    assert missing.status_code == 404


def test_budgets_decimal_precision_and_validations(client: TestClient):
    company_id = client.post(
        "/companies", json={"name": "Acme SA", "tax_id": "30-11111111-1"}
    ).json()["id"]

    resp = client.post(
        "/budgets",
        json={
            "company_id": company_id,
            "area": "IT",
            "total_amount": "1000.55",
            "consumed_amount": "250.25",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert Decimal(data["total_amount"]) == Decimal("1000.55")
    assert Decimal(data["consumed_amount"]) == Decimal("250.25")
    assert Decimal(data["available_amount"]) == Decimal("750.30")

    dup = client.post(
        "/budgets",
        json={"company_id": company_id, "area": "IT", "total_amount": "500.00"},
    )
    assert dup.status_code == 409

    missing_company = client.post(
        "/budgets",
        json={"company_id": 999, "area": "HR", "total_amount": "500.00"},
    )
    assert missing_company.status_code == 404

    invalid_consumed = client.post(
        "/budgets",
        json={
            "company_id": company_id,
            "area": "HR",
            "total_amount": "100.00",
            "consumed_amount": "150.00",
        },
    )
    assert invalid_consumed.status_code == 422

    filtered = client.get("/budgets", params={"company_id": company_id, "area": "IT"})
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1


def test_budget_available_amount_is_decimal():
    budget = Budget(
        company_id=1,
        area="IT",
        total_amount=Decimal("1000.55"),
        consumed_amount=Decimal("250.25"),
    )
    assert isinstance(budget.available_amount, Decimal)
    assert budget.available_amount == Decimal("750.30")


def test_purchase_orders_crud_and_validations(client: TestClient):
    company_id = client.post(
        "/companies", json={"name": "Acme SA", "tax_id": "30-22222222-2"}
    ).json()["id"]

    resp = client.post(
        "/orders",
        json={
            "company_id": company_id,
            "order_number": "OC-0001",
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "499.99",
        },
    )
    assert resp.status_code == 201
    order = resp.json()
    assert Decimal(order["amount"]) == Decimal("499.99")
    assert order["status"] == "OPEN"

    dup = client.post(
        "/orders",
        json={
            "company_id": company_id,
            "order_number": "OC-0001",
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "100.00",
        },
    )
    assert dup.status_code == 409

    missing_company = client.post(
        "/orders",
        json={
            "company_id": 999,
            "order_number": "OC-0002",
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "100.00",
        },
    )
    assert missing_company.status_code == 404

    listed = client.get("/orders", params={"company_id": company_id})
    assert listed.status_code == 200
    assert len(listed.json()) == 1
