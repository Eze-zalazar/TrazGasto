from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, StrictBool


class CompanyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    tax_id: str = Field(min_length=1, max_length=50)


class CompanyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    tax_id: str
    created_at: datetime


class BudgetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    company_id: int = Field(gt=0)
    area: str = Field(min_length=1, max_length=50)
    total_amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)
    consumed_amount: Decimal = Field(
        default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2
    )


class BudgetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    area: str
    total_amount: Decimal
    consumed_amount: Decimal
    available_amount: Decimal


class PurchaseOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    company_id: int = Field(gt=0)
    order_number: str = Field(min_length=1, max_length=50)
    area: str = Field(min_length=1, max_length=50)
    supplier: str = Field(min_length=1, max_length=200)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    status: str = Field(default="OPEN", min_length=1, max_length=30)


class PurchaseOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    order_number: str
    area: str
    supplier: str
    amount: Decimal
    status: str
    created_at: datetime


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_id: int
    decision: str
    reason: str
    trace_id: str | None
    created_at: datetime


class ApprovalRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    thread_id: str
    invoice_id: int | None
    company_id: int
    invoice_number: str
    supplier: str
    amount: Decimal
    reasons: str
    status: str
    reviewer_comment: str | None
    created_at: datetime
    resolved_at: datetime | None


class ApprovalResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    approved: StrictBool
    comment: str = Field(default="", max_length=1000)
