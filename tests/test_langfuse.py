from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.invoices import get_checkpointer
from app.db import AuditLog, Base, get_db
from app.main import app
from app.observability import langfuse as lf_module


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


def _seed_company_and_budget(client: TestClient, tax_id: str = "30-11111111-9") -> int:
    company_id = client.post(
        "/companies",
        json={"name": "Obs SA", "tax_id": tax_id},
    ).json()["id"]
    client.post(
        "/budgets",
        json={"company_id": company_id, "area": "IT", "total_amount": "5000.00"},
    )
    return company_id


@dataclass
class _FakeSpan:
    name: str
    as_type: str
    kwargs: dict[str, Any]
    updated: dict[str, Any] = field(default_factory=dict)
    ended: bool = False

    def update(self, **kwargs: Any) -> None:
        self.updated.update(kwargs)

    def end(self) -> None:
        self.ended = True


class _FakeLangfuseClient:
    def __init__(self, fail_on_start: bool = False, fail_on_flush: bool = False):
        self.fail_on_start = fail_on_start
        self.fail_on_flush = fail_on_flush
        self.spans: list[_FakeSpan] = []
        self.flushed = 0

    def create_trace_id(self, seed: str | None = None) -> str:
        return f"trace-{seed}"

    def start_observation(self, **kwargs: Any) -> _FakeSpan:
        if self.fail_on_start:
            raise RuntimeError("langfuse down")
        span = _FakeSpan(
            name=kwargs["name"],
            as_type=kwargs.get("as_type", "span"),
            kwargs=kwargs,
        )
        self.spans.append(span)
        return span

    def flush(self) -> None:
        if self.fail_on_flush:
            raise RuntimeError("flush failed")
        self.flushed += 1


def test_langfuse_fallback_when_env_missing(
    client: TestClient, db_session_factory, monkeypatch
):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_HOST", raising=False)
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")

    assert lf_module.is_langfuse_configured() is False
    assert lf_module.get_langfuse_client() is None

    company_id = _seed_company_and_budget(client, "30-11111111-1")
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-LF-001",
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

    resolve_resp = client.post(
        f"/approvals/{body['thread_id']}/resolve",
        json={"approved": True, "comment": "OK"},
    )
    assert resolve_resp.status_code == 200
    assert resolve_resp.json()["status"] == "APPROVED"

    with db_session_factory() as db:
        logs = db.scalars(
            select(AuditLog)
            .where(AuditLog.invoice_id == body["invoice_id"])
            .order_by(AuditLog.id)
        ).all()
        assert len(logs) == 2
        assert all(log.trace_id is None for log in logs)


def test_langfuse_records_tools_latency_tokens_cost_and_trace_id(
    client: TestClient, db_session_factory, monkeypatch
):
    fake_client = _FakeLangfuseClient()
    monkeypatch.setattr(lf_module, "get_langfuse_client", lambda: fake_client)
    monkeypatch.setattr(lf_module, "_build_langchain_callback", lambda trace_id: [])
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")

    company_id = _seed_company_and_budget(client, "30-22222222-2")
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-LF-002",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Cloud Corp",
            "amount": "800.00",
            "issue_date": "2026-12-20",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    expected_trace_id = f"trace-{body['thread_id']}"

    root_spans = [s for s in fake_client.spans if s.name == "invoice.process"]
    tool_spans = [s for s in fake_client.spans if s.as_type == "tool"]

    assert len(root_spans) == 1
    root = root_spans[0]
    assert root.ended is True
    assert root.updated["usage_details"] == {"input": 0, "output": 0, "total": 0}
    assert root.updated["cost_details"] == {"total": Decimal("0")}
    assert root.updated["metadata"]["latency_ms"] >= 0
    assert root.updated["metadata"]["tools_invoked"] == [
        "get_budget",
        "check_duplicate_invoice",
        "create_approval_request",
    ]
    assert [s.name for s in tool_spans] == [
        "get_budget",
        "check_duplicate_invoice",
        "create_approval_request",
    ]
    assert all(s.ended and s.kwargs["metadata"]["latency_ms"] >= 0 for s in tool_spans)
    assert fake_client.flushed == 1

    resolve_resp = client.post(
        f"/approvals/{body['thread_id']}/resolve",
        json={"approved": True, "comment": "Aprobada"},
    )
    assert resolve_resp.status_code == 200
    assert fake_client.flushed == 2

    with db_session_factory() as db:
        logs = db.scalars(
            select(AuditLog)
            .where(AuditLog.invoice_id == body["invoice_id"])
            .order_by(AuditLog.id)
        ).all()
        assert [log.decision for log in logs] == ["PENDING", "APPROVED"]
        assert all(log.trace_id == expected_trace_id for log in logs)


def test_langfuse_errors_do_not_break_invoice_processing(
    client: TestClient, db_session_factory, monkeypatch
):
    broken_client = _FakeLangfuseClient(fail_on_start=True, fail_on_flush=True)
    monkeypatch.setattr(lf_module, "get_langfuse_client", lambda: broken_client)
    monkeypatch.setenv("AUTO_APPROVAL_LIMIT", "500.00")

    company_id = _seed_company_and_budget(client, "30-33333333-3")
    resp = client.post(
        "/invoices/process",
        json={
            "invoice_number": "FAC-LF-003",
            "company_id": company_id,
            "area": "IT",
            "supplier": "Paper Co",
            "amount": "150.00",
            "issue_date": "2026-12-20",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "APPROVED"

    with db_session_factory() as db:
        log = db.scalar(
            select(AuditLog).where(AuditLog.invoice_id == body["invoice_id"])
        )
        assert log is not None
        assert log.decision == "APPROVED"
        assert log.trace_id is None
