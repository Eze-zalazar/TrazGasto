"""Contrato con el servidor MCP. El grafo no conoce SQL Server."""
from decimal import Decimal
from typing import Protocol


class Tools(Protocol):
    def get_budget(self, company_id: int, area: str) -> Decimal: ...
    def check_duplicate_invoice(self, invoice: dict) -> bool: ...
    def create_approval_request(
        self, thread_id: str, invoice: dict, reasons: list[str]
    ) -> None: ...  # debe ser idempotente por thread_id
