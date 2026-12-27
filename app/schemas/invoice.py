from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class Invoice(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    invoice_number: str = Field(min_length=1, max_length=50)
    company_id: int = Field(gt=0)
    area: str = Field(min_length=1, max_length=50)
    supplier: str = Field(min_length=1, max_length=200)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    issue_date: date
    concept: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=2000)


class InvoiceProcessResponse(BaseModel):
    invoice_id: int
    thread_id: str
    status: str
    reasons: list[str] = Field(default_factory=list)
    invoice: Invoice
    duplicate_match: dict | None = None
