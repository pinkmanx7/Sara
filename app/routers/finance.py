"""Personal Life Finance ledger, CSV import, and budget analytics routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.finance import (
    add_transaction,
    delete_transaction,
    get_finance_summary,
    import_csv_transactions,
    upsert_budget,
)

router = APIRouter(prefix="/api/finance", tags=["finance"])


class TransactionCreate(BaseModel):
    kind: str = "expense"
    amount: float = Field(..., gt=0)
    description: str = Field(..., min_length=1, max_length=240)
    category: str = ""
    tx_date: str = ""


class CsvImportRequest(BaseModel):
    csv_text: str = Field(..., min_length=1)


class BudgetUpsertRequest(BaseModel):
    category: str = Field(..., min_length=1, max_length=80)
    monthly_limit: float = Field(..., ge=0)


@router.get("/summary")
def finance_summary(request: Request) -> dict[str, Any]:
    return get_finance_summary(request.app.state.db)


@router.post("/transactions", status_code=201)
def create_finance_transaction(payload: TransactionCreate, request: Request) -> dict[str, Any]:
    tx = add_transaction(
        request.app.state.db,
        kind=payload.kind,
        amount=payload.amount,
        description=payload.description,
        category=payload.category,
        tx_date=payload.tx_date,
    )
    return {"transaction": tx, "summary": get_finance_summary(request.app.state.db)}


@router.delete("/transactions/{tx_id}")
def remove_finance_transaction(tx_id: int, request: Request) -> dict[str, Any]:
    if not delete_transaction(request.app.state.db, tx_id):
        raise HTTPException(status_code=404, detail="Transaction not found")
    return {"deleted": True, "id": tx_id, "summary": get_finance_summary(request.app.state.db)}


@router.post("/import-csv")
def finance_import_csv(payload: CsvImportRequest, request: Request) -> dict[str, Any]:
    return import_csv_transactions(request.app.state.db, payload.csv_text)


@router.post("/budgets")
def set_finance_budget(payload: BudgetUpsertRequest, request: Request) -> dict[str, Any]:
    budget = upsert_budget(request.app.state.db, payload.category, payload.monthly_limit)
    return {"budget": budget, "summary": get_finance_summary(request.app.state.db)}
