from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Budget, Company, get_db
from app.schemas.base_entities import BudgetCreate, BudgetRead

router = APIRouter(prefix="/budgets", tags=["budgets"])


@router.post("", response_model=BudgetRead, status_code=status.HTTP_201_CREATED)
def create_budget(payload: BudgetCreate, db: Session = Depends(get_db)):
    if db.get(Company, payload.company_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Company not found"
        )
    if payload.consumed_amount > payload.total_amount:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="consumed_amount cannot exceed total_amount",
        )

    budget = Budget(
        company_id=payload.company_id,
        area=payload.area,
        total_amount=payload.total_amount,
        consumed_amount=payload.consumed_amount,
    )
    db.add(budget)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Budget for this company and area already exists",
        )
    db.refresh(budget)
    return budget


@router.get("", response_model=list[BudgetRead])
def list_budgets(
    company_id: int | None = None,
    area: str | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(Budget).order_by(Budget.id)
    if company_id is not None:
        stmt = stmt.where(Budget.company_id == company_id)
    if area is not None:
        stmt = stmt.where(Budget.area == area)
    return db.scalars(stmt).all()
