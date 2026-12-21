"""Plane Web App Bridge & Local Issue/Work Categorization Clone for SARA AGENT."""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlparse

from app.db import utc_now
from app.net import get_client

PLANE_CATEGORIES: tuple[str, ...] = (
    "Bug & Fixes",
    "Voice & AI",
    "Mobile & APK",
    "UI & Design",
    "Security & Firewall",
    "Ops & Release",
    "Engineering",
    "Personal",
)

PLANE_STATES: tuple[str, ...] = ("backlog", "todo", "in_progress", "review", "done", "cancelled")

_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Security & Firewall", ("security", "auth", "token", "firewall", "permission", "shield", "proxy", "password", "xss", "cors")),
    ("Bug & Fixes", ("bug", "fix", "error", "crash", "fail", "broken", "issue", "500", "404", "patch", "repair")),
    ("Voice & AI", ("voice", "wake", "sara", "whisper", "kokoro", "piper", "ollama", "qwen", "llm", "model", "train", "tts", "stt")),
    ("Mobile & APK", ("android", "apk", "phone", "termux", "mobile", "capacitor", "guild", "sms", "notification")),
    ("UI & Design", ("ui", "ux", "hud", "css", "layout", "theme", "design", "tailwind", "card", "button", "minimal", "stitch")),
    ("Ops & Release", ("deploy", "git", "ci", "pr", "docker", "release", "build", "startup", "vbs", "cron", "backup")),
    ("Personal", ("call", "buy", "drink", "sleep", "meeting", "dentist", "email", "remind", "lunch", "gym", "family")),
]


def _is_allowed_plane_url(raw_url: str) -> bool:
    """Allow HTTPS anywhere or private LAN/localhost HTTP for self-hosted Plane."""
    try:
        parsed = urlparse(raw_url.strip())
    except Exception:
        return False
    if parsed.scheme == "https" and bool(parsed.netloc):
        return True
    if parsed.scheme != "http" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "host.docker.internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def classify_work_category(title: str, description: str = "") -> tuple[str, str, list[str]]:
    """Deterministically categorize work into a Plane category, priority, and labels."""
    text = f"{title} {description}".lower()
    matched_cat = "Engineering"
    labels: list[str] = []

    for cat, keywords in _CATEGORY_RULES:
        hits = [kw for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", text)]
        if hits:
            matched_cat = cat
            labels.extend(hits[:3])
            break

    priority = "medium"
    if any(w in text for w in ("urgent", "critical", "asap", "immediately", "crash", "outage", "broken", "security")):
        priority = "urgent"
    elif any(w in text for w in ("high", "important", "bug", "fix", "release", "deadline")):
        priority = "high"
    elif any(w in text for w in ("later", "someday", "minor", "cleanup", "idea", "backlog")):
        priority = "low"

    if not labels:
        labels = [matched_cat.split("&")[0].strip().lower()]
    return matched_cat, priority, sorted(set(labels))[:4]


def _row_to_work(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "remote_id": row["remote_id"],
        "sequence_id": row["sequence_id"] or f"SARA-{row['id']}",
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "state": row["state"],
        "priority": row["priority"],
        "project_slug": row["project_slug"],
        "labels": json.loads(row["labels_json"] or "[]"),
        "source": row["source"],
        "synced_at": row["synced_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_plane_status(db: Any) -> dict[str, Any]:
    s = db.get_settings_map()
    base_url = s.get("plane_base_url", "").strip()
    workspace_slug = s.get("plane_workspace_slug", "").strip()
    project_id = s.get("plane_project_id", "").strip()
    has_key = bool(s.get("plane_api_key", "").strip())
    remote_configured = bool(base_url and workspace_slug and has_key and _is_allowed_plane_url(base_url))

    with db.connect() as conn:
        cat_rows = conn.execute(
            "SELECT category, COUNT(*) AS c FROM plane_work_items GROUP BY category ORDER BY c DESC"
        ).fetchall()
        st_rows = conn.execute(
            "SELECT state, COUNT(*) AS c FROM plane_work_items GROUP BY state"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) AS c FROM plane_work_items").fetchone()["c"]

    return {
        "mode": "plane_linked" if remote_configured else "local_clone",
        "connected": remote_configured,
        "base_url": base_url or "https://api.plane.so",
        "workspace_slug": workspace_slug,
        "project_id": project_id,
        "has_api_key": has_key,
        "categories": list(PLANE_CATEGORIES),
        "states": list(PLANE_STATES),
        "total_works": int(total or 0),
        "counts_by_category": {r["category"]: int(r["c"]) for r in cat_rows},
        "counts_by_state": {r["state"]: int(r["c"]) for r in st_rows},
    }


def list_work_items(db: Any, category: str | None = None, state: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if category and category.strip() and category.strip().lower() != "all":
        clauses.append("category = ?")
        params.append(category.strip())
    if state and state.strip() and state.strip().lower() != "all":
        clauses.append("state = ?")
        params.append(state.strip().lower())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM plane_work_items{where} ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [_row_to_work(r) for r in rows]


def create_work_item(
    db: Any,
    title: str,
    description: str = "",
    category: str = "",
    state: str = "todo",
    priority: str = "",
    project_slug: str = "SARA",
    push_remote: bool = True,
) -> dict[str, Any]:
    clean_title = title.strip()
    auto_cat, auto_prio, auto_labels = classify_work_category(clean_title, description)
    final_cat = category.strip() if category.strip() in PLANE_CATEGORIES else auto_cat
    final_prio = priority.strip().lower() if priority.strip().lower() in ("urgent", "high", "medium", "low") else auto_prio
    final_state = state.strip().lower() if state.strip().lower() in PLANE_STATES else "todo"
    now = utc_now()

    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO plane_work_items (
                remote_id, sequence_id, title, description, category, state, priority,
                project_slug, labels_json, source, created_at, updated_at
            ) VALUES ('', '', ?, ?, ?, ?, ?, ?, ?, 'local', ?, ?)
            """,
            (clean_title, description.strip(), final_cat, final_state, final_prio, project_slug, json.dumps(auto_labels), now, now),
        )
        new_id = int(cur.lastrowid)
        seq = f"SARA-{new_id}"
        conn.execute("UPDATE plane_work_items SET sequence_id = ? WHERE id = ?", (seq, new_id))
        row = conn.execute("SELECT * FROM plane_work_items WHERE id = ?", (new_id,)).fetchone()

    item = _row_to_work(row)
    if push_remote:
        remote_res = push_item_to_remote_plane(db, item)
        if remote_res.get("synced"):
            item = remote_res["item"]
    db.log_activity("plane.work_created", f"Plane work {item['sequence_id']} [{item['category']}]: {clean_title}")
    return item


def update_work_item(
    db: Any,
    item_id: int,
    state: str | None = None,
    category: str | None = None,
    priority: str | None = None,
) -> dict[str, Any]:
    with db.connect() as conn:
        existing = conn.execute("SELECT * FROM plane_work_items WHERE id = ?", (item_id,)).fetchone()
        if not existing:
            raise KeyError(f"Plane work item #{item_id} not found")
        new_state = state.strip().lower() if state and state.strip().lower() in PLANE_STATES else existing["state"]
        new_cat = category.strip() if category and category.strip() in PLANE_CATEGORIES else existing["category"]
        new_prio = priority.strip().lower() if priority and priority.strip().lower() in ("urgent", "high", "medium", "low") else existing["priority"]
        conn.execute(
            "UPDATE plane_work_items SET state = ?, category = ?, priority = ?, updated_at = ? WHERE id = ?",
            (new_state, new_cat, new_prio, utc_now(), item_id),
        )
        row = conn.execute("SELECT * FROM plane_work_items WHERE id = ?", (item_id,)).fetchone()
    db.log_activity("plane.work_updated", f"Updated {row['sequence_id']} -> {new_state} [{new_cat}]")
    return _row_to_work(row)


def auto_categorize_all(db: Any) -> dict[str, Any]:
    """Import open SARA tasks not yet in Plane Hub and re-classify categories cleanly."""
    imported = 0
    recategorized = 0
    now = utc_now()
    with db.connect() as conn:
        open_tasks = conn.execute("SELECT id, title, description, status, priority FROM tasks ORDER BY id DESC LIMIT 40").fetchall()
        existing_titles = {r["title"].strip().lower() for r in conn.execute("SELECT title FROM plane_work_items").fetchall()}
        for t in open_tasks:
            t_title = str(t["title"]).strip()
            if not t_title or t_title.lower() in existing_titles:
                continue
            cat, auto_prio, labels = classify_work_category(t_title, str(t["description"] or ""))
            mapped_state = "done" if t["status"] == "done" else ("in_progress" if t["status"] == "in_progress" else "todo")
            prio = t["priority"] if t["priority"] in ("urgent", "high", "medium", "low") else auto_prio
            cur = conn.execute(
                """
                INSERT INTO plane_work_items (
                    remote_id, sequence_id, title, description, category, state, priority,
                    project_slug, labels_json, source, created_at, updated_at
                ) VALUES ('', '', ?, ?, ?, ?, ?, 'SARA', ?, 'local', ?, ?)
                """,
                (t_title, str(t["description"] or ""), cat, mapped_state, prio, json.dumps(labels), now, now),
            )
            nid = int(cur.lastrowid)
            conn.execute("UPDATE plane_work_items SET sequence_id = ? WHERE id = ?", (f"SARA-{nid}", nid))
            existing_titles.add(t_title.lower())
            imported += 1

        # Re-check items still in generic Engineering
        rows = conn.execute("SELECT id, title, description, category FROM plane_work_items").fetchall()
        for r in rows:
            cat, _, labels = classify_work_category(r["title"], r["description"])
            if r["category"] == "Engineering" and cat != "Engineering":
                conn.execute(
                    "UPDATE plane_work_items SET category = ?, labels_json = ?, updated_at = ? WHERE id = ?",
                    (cat, json.dumps(labels), now, r["id"]),
                )
                recategorized += 1

    db.log_activity("plane.categorized", f"Auto-categorized {imported} imported + {recategorized} refined works")
    return {"ok": True, "imported": imported, "recategorized": recategorized, "status": get_plane_status(db)}


def push_item_to_remote_plane(db: Any, item: dict[str, Any]) -> dict[str, Any]:
    s = db.get_settings_map()
    base_url = s.get("plane_base_url", "").strip().rstrip("/")
    api_key = s.get("plane_api_key", "").strip()
    slug = s.get("plane_workspace_slug", "").strip()
    proj_id = s.get("plane_project_id", "").strip()
    if not (base_url and api_key and slug and proj_id and _is_allowed_plane_url(base_url)):
        return {"synced": False, "reason": "local_clone_mode"}

    src_kind = "plane_cloud" if "plane.so" in base_url else "plane_self_hosted"
    try:
        resp = get_client().post(
            f"{base_url}/api/v1/workspaces/{slug}/projects/{proj_id}/issues/",
            headers={"X-API-Key": api_key, "Content-Type": "application/json"},
            json={
                "name": item["title"],
                "description_html": f"<p>{item['description'] or item['title']}</p><p>Category: {item['category']}</p>",
                "priority": item["priority"],
            },
            timeout=10.0,
        )
        if resp.status_code in (200, 201):
            data = resp.json()
            remote_id = str(data.get("id") or "")
            now = utc_now()
            with db.connect() as conn:
                conn.execute(
                    "UPDATE plane_work_items SET remote_id = ?, source = ?, synced_at = ?, updated_at = ? WHERE id = ?",
                    (remote_id, src_kind, now, now, item["id"]),
                )
                row = conn.execute("SELECT * FROM plane_work_items WHERE id = ?", (item["id"],)).fetchone()
            return {"synced": True, "item": _row_to_work(row)}
        return {"synced": False, "reason": f"HTTP {resp.status_code}"}
    except Exception as exc:
        return {"synced": False, "reason": str(exc)}


def sync_with_plane_api(db: Any) -> dict[str, Any]:
    """Pull remote Plane issues into SARA's categorized hub and push unsynced local items."""
    s = db.get_settings_map()
    base_url = s.get("plane_base_url", "").strip().rstrip("/")
    api_key = s.get("plane_api_key", "").strip()
    slug = s.get("plane_workspace_slug", "").strip()
    proj_id = s.get("plane_project_id", "").strip()
    if not (base_url and api_key and slug):
        cat_res = auto_categorize_all(db)
        return {
            "ok": True,
            "mode": "local_clone",
            "message": "Plane remote credentials not configured yet; organized works in Local Plane Clone mode.",
            **cat_res,
        }
    if not _is_allowed_plane_url(base_url):
        return {"ok": False, "error": "Blocked unsafe Plane URL. Use HTTPS or local private IP HTTP."}

    headers = {"X-API-Key": api_key}
    pulled = 0
    pushed = 0
    src_kind = "plane_cloud" if "plane.so" in base_url else "plane_self_hosted"

    try:
        # Resolve first project automatically if project_id omitted
        if not proj_id:
            pr = get_client().get(f"{base_url}/api/v1/workspaces/{slug}/projects/", headers=headers, timeout=10.0)
            pr.raise_for_status()
            plist = pr.json().get("results") or pr.json() or []
            if isinstance(plist, list) and plist:
                proj_id = str(plist[0].get("id") or "")
                db.set_setting("plane_project_id", proj_id)

        if not proj_id:
            return {"ok": False, "error": "No Plane project found in workspace."}

        ir = get_client().get(
            f"{base_url}/api/v1/workspaces/{slug}/projects/{proj_id}/issues/",
            headers=headers,
            timeout=12.0,
        )
        ir.raise_for_status()
        issues = ir.json().get("results") or ir.json() or []
        now = utc_now()

        with db.connect() as conn:
            known_remote = {
                r["remote_id"] for r in conn.execute("SELECT remote_id FROM plane_work_items WHERE remote_id != ''").fetchall()
            }
            for iss in issues:
                rid = str(iss.get("id") or "")
                title = str(iss.get("name") or "").strip()
                if not rid or not title or rid in known_remote:
                    continue
                cat, auto_prio, labels = classify_work_category(title, str(iss.get("description_stripped") or ""))
                prio = str(iss.get("priority") or auto_prio).lower()
                if prio not in ("urgent", "high", "medium", "low"):
                    prio = auto_prio
                seq = str(iss.get("sequence_id") or "")
                cur = conn.execute(
                    """
                    INSERT INTO plane_work_items (
                        remote_id, sequence_id, title, description, category, state, priority,
                        project_slug, labels_json, source, synced_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'todo', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        f"{slug.upper()}-{seq}" if seq else "",
                        title,
                        str(iss.get("description_stripped") or ""),
                        cat,
                        prio,
                        slug.upper(),
                        json.dumps(labels),
                        src_kind,
                        now,
                        now,
                        now,
                    ),
                )
                nid = int(cur.lastrowid)
                if not seq:
                    conn.execute("UPDATE plane_work_items SET sequence_id = ? WHERE id = ?", (f"PLANE-{nid}", nid))
                pulled += 1

        # Push unsynced local items
        with db.connect() as conn:
            unsynced = [_row_to_work(r) for r in conn.execute("SELECT * FROM plane_work_items WHERE remote_id = '' LIMIT 15").fetchall()]
        for item in unsynced:
            if push_item_to_remote_plane(db, item).get("synced"):
                pushed += 1

        db.log_activity("plane.synced", f"Synced Plane ({slug}): pulled {pulled}, pushed {pushed}")
        return {"ok": True, "mode": src_kind, "pulled": pulled, "pushed": pushed, "status": get_plane_status(db)}
    except Exception as exc:
        return {"ok": False, "error": f"Plane sync error: {exc}"}
