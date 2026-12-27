from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Company, PurchaseOrder, get_db
from app.schemas.base_entities import PurchaseOrderCreate, PurchaseOrderRead

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=PurchaseOrderRead, status_code=status.HTTP_201_CREATED)
def create_order(payload: PurchaseOrderCreate, db: Session = Depends(get_db)):
    if db.get(Company, payload.company_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Company not found"
        )

    order = PurchaseOrder(
        company_id=payload.company_id,
        order_number=payload.order_number,
        area=payload.area,
        supplier=payload.supplier,
        amount=payload.amount,
        status=payload.status,
    )
    db.add(order)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Purchase order with this order_number already exists for the company",
        )
    db.refresh(order)
    return order


@router.get("", response_model=list[PurchaseOrderRead])
def list_orders(company_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(PurchaseOrder).order_by(PurchaseOrder.id)
    if company_id is not None:
        stmt = stmt.where(PurchaseOrder.company_id == company_id)
    return db.scalars(stmt).all()
