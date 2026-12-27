"""Contrato con el servidor MCP. El grafo no conoce SQL Server."""
from decimal import Decimal
from typing import Protocol, TypedDict


class BudgetInfo(TypedDict):
    total: Decimal
    consumed: Decimal
    available: Decimal


class DuplicateMatch(TypedDict):
    id: int
    invoice_number: str
    supplier: str
    amount: Decimal
    issue_date: str
    status: str


class DuplicateCheckResult(TypedDict):
    is_duplicate: bool
    match: DuplicateMatch | None


class Tools(Protocol):
    def get_budget(self, company_id: int, area: str) -> BudgetInfo: ...
    def check_duplicate_invoice(self, invoice: dict) -> DuplicateCheckResult: ...
    def create_approval_request(
        self, thread_id: str, invoice: dict, reasons: list[str]
    ) -> None: ...  # debe ser idempotente por thread_id
