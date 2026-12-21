"""Hybrid FTS5 + vector embedding memory service."""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from typing import Any

import numpy as np

from app.db import Database, decode_vector, encode_vector, utc_now
from app.net import get_client

FALLBACK_DIM = 256


class _VaultIndex:
    """Immutable snapshot of a vault's vectors, reused across queries.

    Reading + decoding the embedding BLOBs is by far the most expensive part of a
    search (SQLite I/O dominates). Memories are insert/delete-only, so we can cache
    the decoded matrices and only rebuild when the max id changes or a write occurs.
    """

    __slots__ = ("signature", "count", "ids", "project_ids", "rows", "matrices")

    def __init__(
        self,
        signature: tuple[Any, int],
        count: int,
        ids: list[int],
        project_ids: list[int | None],
        rows: list[dict[str, Any]],
        matrices: dict[int, tuple[np.ndarray, np.ndarray]],
    ) -> None:
        self.signature = signature
        self.count = count
        self.ids = ids
        self.project_ids = project_ids
        self.rows = rows
        self.matrices = matrices

    def cosine_scores(self, q_vec: np.ndarray, q_fallback: np.ndarray) -> np.ndarray:
        cos = np.zeros(self.count, dtype=np.float32)
        for dim, (positions, matrix) in self.matrices.items():
            if dim == q_vec.size:
                cos[positions] = matrix @ q_vec
            elif dim == q_fallback.size:
                cos[positions] = matrix @ q_fallback
        np.maximum(cos, 0.0, out=cos)
        return cos


@lru_cache(maxsize=1024)
def _fallback_embed_cached(text: str, dim: int) -> np.ndarray:
    """Deterministic normalized character-ngram embedding (memoized by input text)."""
    vec = np.zeros(dim, dtype=np.float32)
    cleaned = re.sub(r"\s+", " ", text.lower()).strip()
    if not cleaned:
        return vec
    padded = f" {cleaned} "
    for n in (2, 3, 4):
        for i in range(max(1, len(padded) - n + 1)):
            gram = padded[i : i + n]
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
    for word in re.findall(r"[a-z0-9_]+", cleaned):
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        vec[idx] += 2.0
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def fallback_embed(text: str, dim: int = FALLBACK_DIM) -> np.ndarray:
    """Public wrapper returning a mutable copy of the memoized fallback embedding."""
    return _fallback_embed_cached(text, dim).copy()


def embed_text_sync(text: str, ollama_base_url: str, embed_model: str) -> tuple[np.ndarray, str]:
    """Request an embedding from Ollama, falling back to deterministic local projection."""
    from app.config import settings

    try:
        resp = get_client().post(
            f"{ollama_base_url.rstrip('/')}/api/embeddings",
            json={"model": embed_model, "prompt": text},
            timeout=settings.ollama_embed_timeout_seconds,
        )
        if resp.status_code == 200:
            data = resp.json()
            emb = data.get("embedding")
            if isinstance(emb, list) and emb:
                arr = np.asarray(emb, dtype=np.float32)
                norm = float(np.linalg.norm(arr))
                if norm > 0:
                    arr /= norm
                return arr, f"ollama:{embed_model}"
    except Exception:
        pass
    return fallback_embed(text), "local:ngram-projection"


class MemoryService:
    """Stores and retrieves long-term memories using hybrid keyword (FTS5) + vector similarity."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._index: _VaultIndex | None = None

    def _signature(self, project_id: int | None) -> tuple[Any, int]:
        """Cheap fingerprint of the vault: (scope, max id).

        Deliberately avoids COUNT(*): on a table with embedding BLOBs SQLite walks
        every overflow page to count rows (~11ms at 5k memories), whereas MAX(id)
        reads a single rowid b-tree entry (~0.005ms). Deletes are covered by
        ``invalidate_index()`` in the write paths.
        """
        with self.db.connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) AS mx FROM memories").fetchone()
        return (project_id, int(row["mx"]))

    def _build_index(self, project_id: int | None, signature: tuple[Any, int]) -> _VaultIndex:
        from app.config import settings as app_settings

        sql = """
            SELECT m.id, m.project_id, p.name AS project_name, m.kind, m.content,
                   m.tags_json, m.embedding, m.embedding_dim, m.created_at
            FROM memories m
            LEFT JOIN projects p ON p.id = m.project_id
        """
        params: list[Any] = []
        if project_id is not None:
            sql += " WHERE (m.project_id = ? OR m.project_id IS NULL)"
            params.append(project_id)
        sql += " ORDER BY m.id DESC LIMIT ?"
        params.append(app_settings.memory_vector_limit)
        with self.db.connect() as conn:
            db_rows = conn.execute(sql, params).fetchall()

        ids: list[int] = []
        project_ids: list[int | None] = []
        rows: list[dict[str, Any]] = []
        buckets: dict[int, list[tuple[int, np.ndarray]]] = {}
        for idx, row in enumerate(db_rows):
            ids.append(int(row["id"]))
            project_ids.append(row["project_id"])
            rows.append(self._format_row(row))
            vec = decode_vector(row["embedding"], int(row["embedding_dim"]))
            if vec is not None:
                buckets.setdefault(vec.size, []).append((idx, vec))

        matrices: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        for dim, pairs in buckets.items():
            positions = np.fromiter((p[0] for p in pairs), dtype=np.int64, count=len(pairs))
            matrices[dim] = (positions, np.vstack([p[1] for p in pairs]))

        return _VaultIndex(signature, len(ids), ids, project_ids, rows, matrices)

    def invalidate_index(self) -> None:
        """Drop the cached vault snapshot (call after any memory write)."""
        self._index = None

    def count(self, project_id: int | None = None) -> int:
        """Cheap row count so callers can skip embedding work on an empty vault."""
        with self.db.connect() as conn:
            if project_id is None:
                return int(conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM memories WHERE project_id = ? OR project_id IS NULL",
                    (project_id,),
                ).fetchone()[0]
            )

    def add_memory(
        self,
        content: str,
        kind: str = "note",
        project_id: int | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        settings_map = self.db.get_settings_map()
        ollama_url = settings_map.get("ollama_base_url", "http://localhost:11434")
        embed_model = settings_map.get("ollama_embed_model", "nomic-embed-text")
        vec, embed_source = embed_text_sync(content, ollama_url, embed_model)
        now = utc_now()
        tags_list = tags or []

        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO memories (project_id, kind, content, tags_json, embedding, embedding_dim, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    kind,
                    content.strip(),
                    json.dumps(tags_list),
                    encode_vector(vec),
                    int(vec.size),
                    now,
                ),
            )
            mem_id = cur.lastrowid
            row = conn.execute(
                """
                SELECT m.id, m.project_id, p.name AS project_name, m.kind, m.content, m.tags_json, m.created_at
                FROM memories m
                LEFT JOIN projects p ON p.id = m.project_id
                WHERE m.id = ?
                """,
                (mem_id,),
            ).fetchone()

        self.invalidate_index()
        self.db.log_activity("memory.created", f"Saved {kind} memory #{mem_id}", {"project_id": project_id, "embed": embed_source})
        return self._format_row(row)

    def search(
        self,
        query: str,
        project_id: int | None = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        """Rank memories using FTS5 BM25 hits blended with cosine similarity.

        Vector scoring is done as a single numpy matrix multiply over the candidate
        set instead of a per-row Python loop, and only the top ``limit`` rows are
        hydrated into dicts -- so latency stays flat as the vault grows.
        """
        cleaned = query.strip()
        if not cleaned:
            return self.list_recent(project_id=project_id, limit=limit)

        settings_map = self.db.get_settings_map()
        ollama_url = settings_map.get("ollama_base_url", "http://localhost:11434")
        embed_model = settings_map.get("ollama_embed_model", "nomic-embed-text")

        signature = self._signature(project_id)
        if signature[1] == 0:
            return []

        index = self._index
        if index is None or index.signature != signature:
            index = self._build_index(project_id, signature)
            self._index = index
        if index.count == 0:
            return []

        fts_scores: dict[int, float] = {}
        tokens = re.findall(r"[A-Za-z0-9_]+", cleaned)
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
            try:
                with self.db.connect() as conn:
                    fts_rows = conn.execute(
                        """
                        SELECT rowid, bm25(memories_fts) AS rank
                        FROM memories_fts
                        WHERE memories_fts MATCH ?
                        ORDER BY bm25(memories_fts)
                        LIMIT 40
                        """,
                        (fts_query,),
                    ).fetchall()
                for r in fts_rows:
                    # bm25() returns negative scores where smaller (more negative) is better
                    fts_scores[int(r["rowid"])] = min(1.0, max(0.0, -float(r["rank"]) / 5.0 + 0.35))
            except Exception:
                pass

        q_vec, _ = embed_text_sync(cleaned, ollama_url, embed_model)
        q_fallback = fallback_embed(cleaned)
        cos = index.cosine_scores(q_vec, q_fallback)

        ids = index.ids
        kw = np.fromiter(
            (fts_scores.get(i, 0.0) for i in ids), dtype=np.float32, count=index.count
        )
        if project_id is not None:
            proj_bonus = np.fromiter(
                (0.1 if pid == project_id else 0.0 for pid in index.project_ids),
                dtype=np.float32,
                count=index.count,
            )
        else:
            proj_bonus = np.zeros(index.count, dtype=np.float32)

        total_scores = 0.55 * cos + 0.35 * kw + proj_bonus

        k = min(limit, index.count)
        if k < index.count:
            top = np.argpartition(-total_scores, k - 1)[:k]
        else:
            top = np.arange(index.count)
        top = top[np.argsort(-total_scores[top])]

        results: list[dict[str, Any]] = []
        for pos in top:
            item = dict(index.rows[int(pos)])
            item["score"] = round(float(total_scores[int(pos)]), 4)
            results.append(item)
        return results

    def list_recent(self, project_id: int | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            sql = """
                SELECT m.id, m.project_id, p.name AS project_name, m.kind, m.content, m.tags_json, m.created_at
                FROM memories m
                LEFT JOIN projects p ON p.id = m.project_id
            """
            params: list[Any] = []
            if project_id is not None:
                sql += " WHERE (m.project_id = ? OR m.project_id IS NULL)"
                params.append(project_id)
            sql += " ORDER BY m.id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
        return [self._format_row(r) for r in rows]

    def delete_memory(self, memory_id: int) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.invalidate_index()
        return deleted

    def update_memory(
        self,
        memory_id: int,
        content: str | None = None,
        kind: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if row is None:
                return None
            new_content = content.strip() if content and content.strip() else str(row["content"])
            new_kind = kind.strip() if kind and kind.strip() else str(row["kind"])
            new_tags = json.dumps(tags) if tags is not None else str(row["tags_json"] or "[]")
            settings_map = self.db.get_settings_map()
            vec, _ = embed_text_sync(
                new_content,
                settings_map.get("ollama_base_url", "http://localhost:11434"),
                settings_map.get("ollama_embed_model", "nomic-embed-text"),
            )
            conn.execute(
                "UPDATE memories SET content = ?, kind = ?, tags_json = ?, embedding = ?, embedding_dim = ? WHERE id = ?",
                (new_content, new_kind, new_tags, encode_vector(vec), int(vec.size), memory_id),
            )
            updated = conn.execute(
                """
                SELECT m.id, m.project_id, p.name AS project_name, m.kind, m.content, m.tags_json, m.created_at
                FROM memories m
                LEFT JOIN projects p ON p.id = m.project_id
                WHERE m.id = ?
                """,
                (memory_id,),
            ).fetchone()
        self.invalidate_index()
        return self._format_row(updated)

    def export_memories(self, limit: int = 500) -> dict[str, Any]:
        items = self.list_recent(limit=limit)
        by_kind: dict[str, int] = {}
        for item in items:
            k = str(item.get("kind") or "note")
            by_kind[k] = by_kind.get(k, 0) + 1
        return {"count": len(items), "by_kind": by_kind, "memories": items}

    def search_past_conversations(
        self,
        query: str,
        project_id: int | None = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        """Capability #8: Search previous conversation messages and linked projects."""
        q = (query or "").strip()
        tokens = [tok.lower() for tok in re.findall(r"[A-Za-z0-9_\u0B80-\u0BFF]{2,}", q)]
        with self.db.connect() as conn:
            sql = """
                SELECT m.id, m.conversation_id, c.title AS conversation_title,
                       c.project_id, p.name AS project_name,
                       m.role, m.content, m.created_at
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                LEFT JOIN projects p ON p.id = c.project_id
                WHERE 1=1
            """
            params: list[Any] = []
            if project_id is not None:
                sql += " AND (c.project_id = ? OR c.project_id IS NULL)"
                params.append(project_id)
            sql += " ORDER BY m.id DESC LIMIT 200"
            rows = conn.execute(sql, params).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            txt = str(r["content"] or "")
            low = txt.lower()
            if not tokens:
                score = 1.0
            else:
                hits = sum(1 for tok in tokens if tok in low)
                if hits == 0:
                    continue
                score = float(hits) / float(len(tokens))
            scored.append(
                (
                    score,
                    {
                        "conversation_id": r["conversation_id"],
                        "conversation_title": r["conversation_title"],
                        "project_name": r["project_name"],
                        "role": r["role"],
                        "content": txt[:260],
                        "created_at": r["created_at"],
                        "score": round(score, 3),
                    },
                )
            )
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def auto_extract_from_turn(self, user_text: str, project_id: int | None = None) -> list[dict[str, Any]]:
        """Phase 5: Automatically detect and persist durable personal facts/preferences from conversation turns."""
        raw = (user_text or "").strip()
        if len(raw) < 10:
            return []
        patterns = (
            r"\bmy name is\s+[^.!?\n]{2,60}",
            r"\bi live in\s+[^.!?\n]{2,60}",
            r"\bi prefer\s+[^.!?\n]{3,100}",
            r"\bmy favorite\s+[^.!?\n]{3,80}",
            r"\bi work (?:as|at|on)\s+[^.!?\n]{3,80}",
        )
        saved: list[dict[str, Any]] = []
        existing = {m["content"].lower() for m in self.list_recent(project_id=project_id, limit=40)}
        for pat in patterns:
            for m in re.finditer(pat, raw, flags=re.IGNORECASE):
                fact = m.group(0).strip().rstrip(".") + "."
                if fact.lower() not in existing:
                    saved.append(self.add_memory(content=fact, kind="fact", project_id=project_id, tags=["auto_learned"]))
                    existing.add(fact.lower())
        return saved

    @staticmethod
    def _format_row(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "project_name": row["project_name"],
            "kind": row["kind"],
            "content": row["content"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "created_at": row["created_at"],
        }
