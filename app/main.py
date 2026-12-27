from fastapi import FastAPI

from app.api.audit import router as audit_router
from app.api.budgets import router as budgets_router
from app.api.companies import router as companies_router
from app.api.invoices import router as invoices_router
from app.api.orders import router as orders_router

app = FastAPI(title="TrazGasto API", version="0.1.0")

app.include_router(companies_router)
app.include_router(budgets_router)
app.include_router(orders_router)
app.include_router(invoices_router)
app.include_router(audit_router)


@app.get("/health")
def health():
    return {"status": "ok"}
