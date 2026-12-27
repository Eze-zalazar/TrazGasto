from sqlalchemy.orm import Session

from app.agent.tools import BudgetInfo, DuplicateCheckResult
from mcp_server.server import (
    fetch_budget,
    find_duplicate_invoice,
    upsert_approval_request,
)


class MCPTools:
    """Adapter implementing Tools by delegating to mcp_server operations."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_budget(self, company_id: int, area: str) -> BudgetInfo:
        return fetch_budget(self._db, company_id, area)

    def check_duplicate_invoice(self, invoice: dict) -> DuplicateCheckResult:
        return find_duplicate_invoice(self._db, invoice)

    def create_approval_request(
        self, thread_id: str, invoice: dict, reasons: list[str]
    ) -> None:
        upsert_approval_request(
            self._db, thread_id, invoice, reasons, commit=False
        )
