"""Projects and tasks CRUD routes."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.db import utc_now
from app.models import ProjectCreate, ProjectUpdate, TaskCreate, TaskUpdate
from app.services.reminders import create_reminder_record, parse_remind_at

router = APIRouter(prefix="/api", tags=["projects-and-tasks"])


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "project"


def _row_to_project(row: Any) -> dict[str, Any]:
    total = int(row["total_tasks"] or 0)
    done = int(row["done_tasks"] or 0)
    return {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "repo_path": row["repo_path"],
        "goals": row["goals"],
        "deadline": row["deadline"],
        "color": row["color"],
        "total_tasks": total,
        "done_tasks": done,
        "progress_pct": int((done / total) * 100) if total else 0,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_task(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "project_name": row["project_name"],
        "project_color": row["project_color"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "due_at": row["due_at"],
        "estimated_mins": row["estimated_mins"],
        "tags": json.loads(row["tags_json"] or "[]"),
        "completed_at": row["completed_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/projects")
def list_projects(request: Request, include_archived: bool = False) -> list[dict[str, Any]]:
    db = request.app.state.db
    where = "" if include_archived else "WHERE p.status != 'archived'"
    with db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.*,
                   COUNT(t.id) AS total_tasks,
                   SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS done_tasks
            FROM projects p
            LEFT JOIN tasks t ON t.project_id = p.id
            {where}
            GROUP BY p.id
            ORDER BY p.id DESC
            """
        ).fetchall()
    return [_row_to_project(r) for r in rows]


@router.post("/projects", status_code=201)
def create_project(payload: ProjectCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    now = utc_now()
    slug = _slugify(payload.name)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
            slug = f"{slug}-{int(conn.execute('SELECT COALESCE(MAX(id),0)+1 FROM projects').fetchone()[0])}"
        cur = conn.execute(
            """
            INSERT INTO projects (name, slug, description, status, priority, repo_path, goals, deadline, color, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name.strip(),
                slug,
                payload.description,
                payload.status,
                payload.priority,
                payload.repo_path,
                payload.goals,
                payload.deadline,
                payload.color,
                now,
                now,
            ),
        )
        pid = cur.lastrowid
        row = conn.execute(
            """
            SELECT p.*, 0 AS total_tasks, 0 AS done_tasks
            FROM projects p WHERE p.id = ?
            """,
            (pid,),
        ).fetchone()
    db.log_activity("project.created", f"Created project '{payload.name.strip()}'", {"project_id": pid})
    return _row_to_project(row)


@router.patch("/projects/{project_id}")
def update_project(project_id: int, payload: ProjectUpdate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    # exclude_unset keeps intentional nulls (deadline can be cleared); other
    # columns are NOT NULL and must never be written as NULL.
    updates = {
        k: v for k, v in payload.model_dump(exclude_unset=True).items()
        if k == "deadline" or v is not None
    }
    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided to update")
    updates["updated_at"] = utc_now()
    assignments = ", ".join(f"{col} = ?" for col in updates)
    values = list(updates.values()) + [project_id]

    with db.connect() as conn:
        cur = conn.execute(f"UPDATE projects SET {assignments} WHERE id = ?", values)
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
        row = conn.execute(
            """
            SELECT p.*,
                   COUNT(t.id) AS total_tasks,
                   SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS done_tasks
            FROM projects p
            LEFT JOIN tasks t ON t.project_id = p.id
            WHERE p.id = ?
            GROUP BY p.id
            """,
            (project_id,),
        ).fetchone()
    return _row_to_project(row)


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
    db.log_activity("project.deleted", f"Deleted project #{project_id}")
    return {"deleted": True, "id": project_id}


@router.post("/projects/{project_id}/scan")
def scan_project_workspace(project_id: int, request: Request) -> dict[str, Any]:
    executor = request.app.state.tool_executor
    res = executor.invoke("scan_project_workspace", {"project_id": project_id})
    if not res["ok"]:
        raise HTTPException(status_code=404, detail=res["output"].get("error", "Scan failed"))
    return res["output"]


@router.get("/tasks")
def list_tasks(
    request: Request,
    project_id: int | None = None,
    status: str | None = None,
    priority: str | None = None,
) -> list[dict[str, Any]]:
    db = request.app.state.db
    sql = """
        SELECT t.*, p.name AS project_name, p.color AS project_color
        FROM tasks t
        LEFT JOIN projects p ON p.id = t.project_id
        WHERE 1=1
    """
    params: list[Any] = []
    if project_id is not None:
        sql += " AND t.project_id = ?"
        params.append(project_id)
    if status:
        sql += " AND t.status = ?"
        params.append(status)
    if priority:
        sql += " AND t.priority = ?"
        params.append(priority)
    sql += " ORDER BY CASE t.status WHEN 'done' THEN 2 ELSE 1 END, CASE t.priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, t.id DESC"
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_task(r) for r in rows]


@router.post("/tasks", status_code=201)
def create_task(payload: TaskCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    now = utc_now()
    completed_at = now if payload.status == "done" else None
    with db.connect() as conn:
        if payload.project_id is not None:
            if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (payload.project_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Referenced project not found")
        cur = conn.execute(
            """
            INSERT INTO tasks (project_id, title, description, status, priority, due_at, estimated_mins, tags_json, completed_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.project_id,
                payload.title.strip(),
                payload.description,
                payload.status,
                payload.priority,
                payload.due_at,
                payload.estimated_mins,
                json.dumps(payload.tags),
                completed_at,
                now,
                now,
            ),
        )
        tid = cur.lastrowid
        row = conn.execute(
            """
            SELECT t.*, p.name AS project_name, p.color AS project_color
            FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
            WHERE t.id = ?
            """,
            (tid,),
        ).fetchone()
    db.log_activity("task.created", f"Created task '{payload.title.strip()}'", {"task_id": tid})
    if payload.remind_at:
        create_reminder_record(db, payload.title.strip(), parse_remind_at(payload.title, payload.remind_at), task_id=tid)
    return _row_to_task(row)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, payload: TaskUpdate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    raw = payload.model_dump(exclude_unset=True)
    if not raw:
        raise HTTPException(status_code=400, detail="No fields provided to update")

    updates: dict[str, Any] = {}
    for k, v in raw.items():
        if v is None and k not in ("project_id", "due_at"):
            continue
        if k == "tags":
            updates["tags_json"] = json.dumps(v or [])
        else:
            updates[k] = v

    now = utc_now()
    updates["updated_at"] = now
    if "status" in updates:
        updates["completed_at"] = now if updates["status"] == "done" else None

    assignments = ", ".join(f"{col} = ?" for col in updates)
    values = list(updates.values()) + [task_id]

    with db.connect() as conn:
        cur = conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", values)
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Task not found")
        row = conn.execute(
            """
            SELECT t.*, p.name AS project_name, p.color AS project_color
            FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
            WHERE t.id = ?
            """,
            (task_id,),
        ).fetchone()
    return _row_to_task(row)


@router.delete("/tasks/{task_id}")
def delete_task(task_id: int, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Task not found")
    db.log_activity("task.deleted", f"Deleted task #{task_id}")
    return {"deleted": True, "id": task_id}
