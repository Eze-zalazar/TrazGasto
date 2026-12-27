from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent import checkpointer as checkpointer_mod
from app.agent.graph import build_graph
from app.agent.mcp_tools import MCPTools
from app.api.invoices import get_checkpointer
from app.db import Base, get_db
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
        yield test_client, saver
    app.dependency_overrides.clear()


def test_default_checkpointer_falls_back_to_in_memory(monkeypatch):
    checkpointer_mod.close_checkpointer()
    monkeypatch.delenv("CHECKPOINTER_DATABASE_URL", raising=False)

    saver = checkpointer_mod.get_default_checkpointer()
    assert isinstance(saver, InMemorySaver)
    checkpointer_mod.close_checkpointer()


def test_default_checkpointer_uses_postgres_saver_lazily(monkeypatch):
    checkpointer_mod.close_checkpointer()
    events = {"entered": 0, "setup": 0, "exited": 0}

    class FakeSaver:
        def setup(self):
            events["setup"] += 1

    class FakeCM:
        def __enter__(self):
            events["entered"] += 1
            return FakeSaver()

        def __exit__(self, exc_type, exc, tb):
            events["exited"] += 1

    monkeypatch.setenv(
        "CHECKPOINTER_DATABASE_URL",
        "postgresql://user:pass@localhost:5432/trazgasto_checkpoints",
    )
    monkeypatch.setattr(
        checkpointer_mod.PostgresSaver,
        "from_conn_string",
        lambda url: FakeCM(),
    )

    s1 = checkpointer_mod.get_default_checkpointer()
    s2 = checkpointer_mod.get_default_checkpointer()
    assert s1 is s2
    assert events == {"entered": 1, "setup": 1, "exited": 0}

    checkpointer_mod.close_checkpointer()
    assert events["exited"] == 1


def test_paused_invoice_persists_state_and_lists_pending_approval(
    client, db_session_factory, monkeypatch
):
    test_client, saver = client
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")

    company_id = test_client.post(
        "/companies", json={"name": "Acme SA", "tax_id": "30-12121212-1"}
    ).json()["id"]
    test_client.post(
        "/budgets",
        json={"company_id": company_id, "area": "IT", "total_amount": "2000.00"},
    )

    resp = test_client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-801",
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
    thread_id = body["thread_id"]

    with db_session_factory() as db:
        graph = build_graph(MCPTools(db), saver, Decimal("500.00"))
        state = graph.get_state({"configurable": {"thread_id": thread_id}})
        assert state.next == ("human_review",)

    approvals = test_client.get("/approvals", params={"status": "PENDING"})
    assert approvals.status_code == 200
    rows = approvals.json()
    assert len(rows) == 1
    assert rows[0]["thread_id"] == thread_id
    assert rows[0]["status"] == "PENDING"
    assert Decimal(rows[0]["amount"]) == Decimal("800.00")
