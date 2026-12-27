from decimal import Decimal

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.graph import build_graph
from app.agent.tools import BudgetInfo
from app.db import Base, Budget, Company
from app.schemas.invoice import Invoice
from mcp_server import server as mcp_server
from mcp_server.server import fetch_budget, get_budget, mcp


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


def test_fetch_budget_returns_decimal_breakdown(db_session_factory):
    with db_session_factory() as db:
        company = Company(name="Acme SA", tax_id="30-55555555-5")
        db.add(company)
        db.flush()
        db.add(
            Budget(
                company_id=company.id,
                area="IT",
                total_amount=Decimal("1500.75"),
                consumed_amount=Decimal("400.25"),
            )
        )
        db.commit()

        info = fetch_budget(db, company.id, "IT")
        assert isinstance(info["total"], Decimal)
        assert isinstance(info["consumed"], Decimal)
        assert isinstance(info["available"], Decimal)
        assert info == {
            "total": Decimal("1500.75"),
            "consumed": Decimal("400.25"),
            "available": Decimal("1100.50"),
        }


def test_mcp_get_budget_tool_returns_string_decimals(db_session_factory):
    with db_session_factory() as db:
        company = Company(name="Acme SA", tax_id="30-66666666-6")
        db.add(company)
        db.flush()
        db.add(
            Budget(
                company_id=company.id,
                area="FIN",
                total_amount=Decimal("2000.00"),
                consumed_amount=Decimal("500.50"),
            )
        )
        db.commit()
        company_id = company.id

    result = get_budget(company_id, "FIN")
    assert result == {
        "total": "2000.00",
        "consumed": "500.50",
        "available": "1499.50",
    }
    assert mcp.name == "trazgasto-mcp"


def test_fetch_budget_missing_raises(db_session_factory):
    with db_session_factory() as db:
        with pytest.raises(ValueError, match="Budget not found"):
            fetch_budget(db, 999, "IT")


def test_graph_with_budget_info_contract():
    class BudgetInfoTools:
        def get_budget(self, company_id: int, area: str) -> BudgetInfo:
            return {
                "total": Decimal("1000.00"),
                "consumed": Decimal("600.00"),
                "available": Decimal("400.00"),
            }

        def check_duplicate_invoice(self, invoice: dict) -> bool:
            return False

        def create_approval_request(
            self, thread_id: str, invoice: dict, reasons: list[str]
        ) -> None:
            pass

    graph = build_graph(BudgetInfoTools(), InMemorySaver(), Decimal("500.00"))
    invoice = Invoice(
        invoice_number="B-1",
        company_id=1,
        area="IT",
        supplier="Acme",
        amount=Decimal("450.00"),
        issue_date="2026-12-01",
    )
    result = graph.invoke(
        {"invoice": invoice.model_dump(mode="json")},
        {"configurable": {"thread_id": "t-budget-info"}},
    )
    assert "__interrupt__" in result
    assert result["decision"] == "PENDING"
    assert "OVER_BUDGET" in result["reasons"]
