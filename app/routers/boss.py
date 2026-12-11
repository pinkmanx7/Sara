"""Boss Profile & Autonomous Task Execution API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/boss", tags=["boss-brain"])


class BossTodoCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    instruction: str = ""
    category: str = "general"
    priority: str = "medium"
    auto_execute: bool = True
    run_now: bool = False


@router.get("/profile")
def get_boss_profile(request: Request) -> dict[str, Any]:
    return request.app.state.boss_brain.get_profile()


@router.post("/analyze")
def analyze_databases(request: Request) -> dict[str, Any]:
    return request.app.state.boss_brain.analyze_existing_databases()


@router.get("/todos")
def list_boss_todos(request: Request, status: str | None = None, limit: int = 50) -> dict[str, Any]:
    todos = request.app.state.boss_brain.list_todos(status=status, limit=limit)
    return {"todos": todos, "count": len(todos)}


@router.post("/todos", status_code=201)
def create_boss_todo(payload: BossTodoCreate, request: Request) -> dict[str, Any]:
    brain = request.app.state.boss_brain
    todo = brain.assign_todo(
        title=payload.title,
        instruction=payload.instruction,
        category=payload.category,
        priority=payload.priority,
        auto_execute=payload.auto_execute,
    )
    if payload.run_now:
        todo = brain.execute_todo(int(todo["id"]))
    return {"todo": todo}


@router.post("/todos/{todo_id}/run")
def run_boss_todo(todo_id: int, request: Request) -> dict[str, Any]:
    try:
        todo = request.app.state.boss_brain.execute_todo(todo_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"todo": todo}


@router.post("/run-pending")
def run_pending_boss_todos(request: Request, limit: int = 5) -> dict[str, Any]:
    executed = request.app.state.boss_brain.run_pending_todos(limit=limit)
    return {"executed": executed, "count": len(executed)}
