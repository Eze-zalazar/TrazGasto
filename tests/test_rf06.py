from decimal import Decimal
import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.graph import build_graph
from app.agent.tools import BudgetInfo, DuplicateCheckResult
from app.db import ApprovalRequest, Base
from app.schemas.invoice import Invoice
from mcp_server import server as mcp_server
from mcp_server.server import create_approval_request, upsert_approval_request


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


def test_upsert_approval_request_is_idempotent_and_uses_decimal(db_session_factory):
    invoice = {
        "company_id": 1,
        "invoice_number": "FAC-600",
        "supplier": "Cloud Corp",
        "amount": "750.25",
    }
    with db_session_factory() as db:
        first = upsert_approval_request(db, "thread-600", invoice, ["OVER_AUTO_LIMIT"])
        second = upsert_approval_request(
            db, "thread-600", invoice, ["OVER_AUTO_LIMIT", "DUPLICATE"]
        )

        assert first.id == second.id
        assert first.status == "PENDING"
        assert isinstance(first.amount, Decimal)
        assert first.amount == Decimal("750.25")
        assert json.loads(first.reasons) == ["OVER_AUTO_LIMIT"]

        rows = db.scalars(select(ApprovalRequest)).all()
        assert len(rows) == 1


def test_mcp_create_approval_request_tool_idempotent(db_session_factory):
    invoice = {
        "company_id": 1,
        "invoice_number": "FAC-601",
        "supplier": "Acme",
        "amount": "900.00",
    }
    res1 = create_approval_request("thread-601", invoice, ["OVER_BUDGET"])
    res2 = create_approval_request("thread-601", invoice, ["OVER_BUDGET"])

    assert res1 == res2
    assert res1["status"] == "PENDING"
    assert res1["amount"] == "900.00"
    assert res1["reasons"] == ["OVER_BUDGET"]

    with db_session_factory() as db:
        assert len(db.scalars(select(ApprovalRequest)).all()) == 1


@pytest.mark.parametrize(
    "invoice,reasons",
    [
        ({"company_id": 1, "invoice_number": "F", "supplier": "S", "amount": "NaN", "issue_date": "2026-12-10"}, ["OVER_BUDGET"]),
        ({"company_id": 1, "invoice_number": "F", "supplier": "S", "amount": "10.123", "issue_date": "2026-12-10"}, ["OVER_BUDGET"]),
        ({"company_id": 1, "invoice_number": "F", "supplier": "S", "amount": "100.00", "issue_date": "2026-12-10"}, "not-a-list"),
    ],
)
def test_upsert_approval_request_rejects_invalid_input(
    db_session_factory, invoice, reasons
):
    with db_session_factory() as db:
        with pytest.raises(ValueError):
            upsert_approval_request(db, "thread-invalid", invoice, reasons)


def test_graph_executes_request_approval_before_interrupt_idempotently(
    db_session_factory,
):
    class DbApprovalTools:
        def get_budget(self, company_id: int, area: str) -> BudgetInfo:
            return {
                "total": Decimal("1000.00"),
                "consumed": Decimal("0.00"),
                "available": Decimal("1000.00"),
            }

        def check_duplicate_invoice(self, invoice: dict) -> DuplicateCheckResult:
            return {"is_duplicate": False, "match": None}

        def create_approval_request(
            self, thread_id: str, invoice: dict, reasons: list[str]
        ) -> None:
            create_approval_request(thread_id, invoice, reasons)

    graph = build_graph(DbApprovalTools(), InMemorySaver(), Decimal("500.00"))
    invoice = Invoice(
        invoice_number="FAC-602",
        company_id=1,
        area="IT",
        supplier="Cloud Corp",
        amount=Decimal("650.00"),
        issue_date="2026-12-10",
    )
    config = {"configurable": {"thread_id": "thread-602"}}
    paused = graph.invoke({"invoice": invoice.model_dump(mode="json")}, config)
    assert "__interrupt__" in paused
    assert paused["decision"] == "PENDING"

    with db_session_factory() as db:
        rows = db.scalars(select(ApprovalRequest)).all()
        assert len(rows) == 1
        assert rows[0].thread_id == "thread-602"
        assert rows[0].status == "PENDING"

    resumed = graph.invoke(
        Command(resume={"approved": True, "comment": "OK"}), config
    )
    assert resumed["decision"] == "APPROVED"

    with db_session_factory() as db:
        assert len(db.scalars(select(ApprovalRequest)).all()) == 1
