from datetime import date
from decimal import Decimal

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.graph import build_graph
from app.agent.tools import BudgetInfo, DuplicateCheckResult
from app.db import Base, Company, InvoiceRecord
from app.schemas.invoice import Invoice
from mcp_server import server as mcp_server
from mcp_server.server import check_duplicate_invoice, find_duplicate_invoice


@pytest.fixture()
def db_session_factory(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(mcp_server, "get_session_factory", lambda: TestingSessionLocal)
    yield TestingSessionLocal
    Base.metadata.drop_all(bind=engine)


def _seed_invoice(db) -> tuple[int, InvoiceRecord]:
    company = Company(name="Acme SA", tax_id="30-77777777-7")
    db.add(company)
    db.flush()
    inv = InvoiceRecord(
        company_id=company.id,
        invoice_number="FAC-500",
        area="IT",
        supplier="Cloud Corp",
        amount=Decimal("250.50"),
        issue_date=date(2026, 12, 10),
        concept="Servers",
        notes="",
        status="APPROVED",
        thread_id="thread-dup-seed",
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)
    return company.id, inv


def test_find_duplicate_invoice_exact_match(db_session_factory):
    with db_session_factory() as db:
        company_id, existing = _seed_invoice(db)
        result = find_duplicate_invoice(
            db,
            {
                "company_id": company_id,
                "invoice_number": "FAC-500",
                "supplier": "Cloud Corp",
                "amount": "250.50",
                "issue_date": "2026-12-10",
            },
        )
        assert result["is_duplicate"] is True
        assert result["match"] is not None
        assert result["match"]["id"] == existing.id
        assert isinstance(result["match"]["amount"], Decimal)
        assert result["match"]["amount"] == Decimal("250.50")
        assert result["match"]["status"] == "APPROVED"


@pytest.mark.parametrize(
    "override",
    [
        {"invoice_number": "FAC-501"},
        {"supplier": "Other Corp"},
        {"amount": "250.51"},
        {"issue_date": "2026-12-11"},
        {"company_id": 999},
    ],
)
def test_find_duplicate_invoice_no_match_when_field_differs(
    db_session_factory, override: dict
):
    with db_session_factory() as db:
        company_id, _ = _seed_invoice(db)
        payload = {
            "company_id": company_id,
            "invoice_number": "FAC-500",
            "supplier": "Cloud Corp",
            "amount": "250.50",
            "issue_date": "2026-12-10",
        }
        payload.update(override)
        result = find_duplicate_invoice(db, payload)
        assert result == {"is_duplicate": False, "match": None}


def test_find_duplicate_invoice_excludes_self_id(db_session_factory):
    with db_session_factory() as db:
        company_id, existing = _seed_invoice(db)
        result = find_duplicate_invoice(
            db,
            {
                "id": existing.id,
                "company_id": company_id,
                "invoice_number": "FAC-500",
                "supplier": "Cloud Corp",
                "amount": "250.50",
                "issue_date": "2026-12-10",
            },
        )
        assert result == {"is_duplicate": False, "match": None}


def test_mcp_check_duplicate_invoice_serializes_amount_as_str(db_session_factory):
    with db_session_factory() as db:
        company_id, existing = _seed_invoice(db)

    res = check_duplicate_invoice(
        {
            "company_id": company_id,
            "invoice_number": "FAC-500",
            "supplier": "Cloud Corp",
            "amount": "250.50",
            "issue_date": "2026-12-10",
        }
    )
    assert res["is_duplicate"] is True
    assert res["match"]["id"] == existing.id
    assert res["match"]["amount"] == "250.50"
    assert isinstance(res["match"]["amount"], str)


def test_graph_with_duplicate_check_result_contract():
    class DuplicateTools:
        def get_budget(self, company_id: int, area: str) -> BudgetInfo:
            return {
                "total": Decimal("1000.00"),
                "consumed": Decimal("0.00"),
                "available": Decimal("1000.00"),
            }

        def check_duplicate_invoice(self, invoice: dict) -> DuplicateCheckResult:
            return {
                "is_duplicate": True,
                "match": {
                    "id": 42,
                    "invoice_number": invoice["invoice_number"],
                    "supplier": invoice["supplier"],
                    "amount": Decimal(str(invoice["amount"])),
                    "issue_date": invoice["issue_date"],
                    "status": "APPROVED",
                },
            }

        def create_approval_request(
            self, thread_id: str, invoice: dict, reasons: list[str]
        ) -> None:
            pass

    graph = build_graph(DuplicateTools(), InMemorySaver(), Decimal("500.00"))
    invoice = Invoice(
        invoice_number="FAC-500",
        company_id=1,
        area="IT",
        supplier="Cloud Corp",
        amount=Decimal("250.50"),
        issue_date="2026-12-10",
    )
    result = graph.invoke(
        {"invoice": invoice.model_dump(mode="json")},
        {"configurable": {"thread_id": "t-dup-contract"}},
    )
    assert "__interrupt__" in result
    assert result["decision"] == "PENDING"
    assert "DUPLICATE" in result["reasons"]
    assert result["duplicate_match"]["id"] == 42


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"company_id": 0},
        {"amount": "NaN"},
        {"amount": "10.123"},
        {"issue_date": "not-a-date"},
        {"issue_date": None},
    ],
)
def test_find_duplicate_invoice_rejects_invalid_payload(db_session_factory, payload):
    base = {
        "company_id": 1,
        "invoice_number": "FAC-500",
        "supplier": "Cloud Corp",
        "amount": "250.50",
        "issue_date": "2026-12-10",
    }
    if payload:
        base.update(payload)
    else:
        del base["supplier"]
    with db_session_factory() as db:
        with pytest.raises(ValueError, match="Invalid invoice payload"):
            find_duplicate_invoice(db, base)
