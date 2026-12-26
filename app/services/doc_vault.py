"""Zero-Cloud Local Document & PDF Semantic RAG Vault (FTS5 + Vector Embeddings)."""

from __future__ import annotations

import hashlib
import re
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from app.config import BASE_DIR, settings
from app.db import decode_vector, encode_vector, utc_now
from app.services.memory import embed_text_sync, fallback_embed

ALLOWED_DOC_EXTS = {".txt", ".md", ".py", ".json", ".csv", ".log", ".pdf"}


def _extract_pdf_text_clean(raw: bytes) -> str:
    """Lightweight pure-Python PDF text extraction (FlateDecode streams + literal text objects)."""
    chunks: list[str] = []
    # Check optional pypdf if installed in user environment
    try:
        import io
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(raw))
        pages = [(p.extract_text() or "") for p in reader.pages[:80]]
        joined = "\n".join(pages).strip()
        if joined:
            return joined
    except Exception:
        pass

    # Decompress /FlateDecode streams and extract PDF text literals (...)
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        stream_data = match.group(1)
        for candidate in (stream_data,):
            try:
                candidate = zlib.decompress(stream_data)
            except Exception:
                pass
            for lit in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj|\[(.*?)\]\s*TJ", candidate, flags=re.DOTALL):
                grp = lit.group(1) or lit.group(2) or b""
                text = re.sub(rb"[^\x20-\x7E\r\n]+", b" ", grp).decode("ascii", errors="ignore")
                text = re.sub(r"\s+", " ", text).strip()
                if len(text) >= 2:
                    chunks.append(text)
    if chunks:
        return " ".join(chunks)
    # Fallback readable ASCII extraction
    ascii_runs = re.findall(rb"[A-Za-z0-9][A-Za-z0-9 ,.;:!?@#%&()\-_/+]{5,}", raw)
    return "\n".join(r.decode("ascii", errors="ignore") for r in ascii_runs[:400])


def extract_document_text(filename: str, raw: bytes) -> tuple[str, str]:
    ext = Path(filename or "note.txt").suffix.lower()
    if ext == ".pdf":
        return _extract_pdf_text_clean(raw), "pdf"
    text = raw.decode("utf-8", errors="replace")
    return text, ext.lstrip(".") or "text"


def _chunk_text(text: str, chunk_chars: int = 700, overlap: int = 100) -> list[str]:
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return []
    out: list[str] = []
    idx = 0
    step = max(120, chunk_chars - overlap)
    while idx < len(clean) and len(out) < 120:
        piece = clean[idx : idx + chunk_chars].strip()
        if piece:
            out.append(piece)
        idx += step
    return out


def index_document_bytes(db: Any, title: str, filename: str, raw: bytes) -> dict[str, Any]:
    """Extract, chunk, embed, and store a local document or PDF inside SQLite FTS5 + Vector Vault."""
    clean_name = Path(filename or "document.txt").name
    ext = Path(clean_name).suffix.lower() or ".txt"
    if ext not in ALLOWED_DOC_EXTS:
        raise ValueError(f"Unsupported document extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_DOC_EXTS))}")

    docs_dir = Path(getattr(db, "db_path", BASE_DIR / "data" / "jarvis.db")).parent / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / clean_name).write_bytes(raw)

    text, ftype = extract_document_text(clean_name, raw)
    chunks = _chunk_text(text)
    if not chunks:
        raise ValueError("No readable text extracted from document.")

    s = db.get_settings_map()
    ollama_url = s.get("ollama_base_url", settings.ollama_base_url)
    embed_model = s.get("ollama_embed_model", settings.ollama_embed_model)
    sha = hashlib.sha256(raw).hexdigest()
    now = utc_now()

    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO vault_documents (title, filename, file_type, file_size_bytes, chunk_count, sha256, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title.strip() or clean_name, clean_name, ftype, len(raw), len(chunks), sha, now),
        )
        doc_id = int(cur.lastrowid)
        for idx, piece in enumerate(chunks):
            vec, _ = embed_text_sync(piece, ollama_url, embed_model)
            conn.execute(
                """
                INSERT INTO vault_chunks (doc_id, chunk_index, content, embedding, embedding_dim)
                VALUES (?, ?, ?, ?, ?)
                """,
                (doc_id, idx, piece, encode_vector(vec), int(vec.size)),
            )
        row = conn.execute("SELECT * FROM vault_documents WHERE id = ?", (doc_id,)).fetchone()

    db.log_activity("docs.indexed", f"Indexed local doc '{clean_name}' ({len(chunks)} chunks)")
    return dict(row)


def list_documents(db: Any) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM vault_documents ORDER BY id DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]


def delete_document(db: Any, doc_id: int) -> bool:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM vault_documents WHERE id = ?", (doc_id,))
        return cur.rowcount > 0


def search_documents(db: Any, query: str, limit: int = 5) -> list[dict[str, Any]]:
    cleaned = (query or "").strip()
    if not cleaned:
        return []
    s = db.get_settings_map()
    ollama_url = s.get("ollama_base_url", settings.ollama_base_url)
    embed_model = s.get("ollama_embed_model", settings.ollama_embed_model)
    q_vec, _ = embed_text_sync(cleaned, ollama_url, embed_model)
    q_fb = fallback_embed(cleaned)

    fts_scores: dict[int, float] = {}
    tokens = re.findall(r"[A-Za-z0-9_]+", cleaned)
    with db.connect() as conn:
        if tokens:
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:8])
            try:
                for fr in conn.execute(
                    "SELECT rowid, bm25(vault_chunks_fts) AS rank FROM vault_chunks_fts WHERE vault_chunks_fts MATCH ? LIMIT 40",
                    (fts_q,),
                ).fetchall():
                    fts_scores[int(fr["rowid"])] = min(1.0, max(0.0, -float(fr["rank"]) / 5.0 + 0.35))
            except Exception:
                pass
        rows = conn.execute(
            """
            SELECT c.id, c.doc_id, c.chunk_index, c.content, c.embedding, c.embedding_dim,
                   d.title, d.filename, d.file_type
            FROM vault_chunks c
            JOIN vault_documents d ON d.id = c.doc_id
            ORDER BY c.id DESC
            LIMIT 400
            """
        ).fetchall()

    scored: list[dict[str, Any]] = []
    for r in rows:
        vec = decode_vector(r["embedding"], int(r["embedding_dim"]))
        cos = 0.0
        if vec is not None:
            if vec.size == q_vec.size:
                cos = max(0.0, float(np.dot(vec, q_vec)))
            elif vec.size == q_fb.size:
                cos = max(0.0, float(np.dot(vec, q_fb)))
        kw = fts_scores.get(int(r["id"]), 0.0)
        score = round(0.55 * cos + 0.45 * kw, 4)
        if score > 0.05 or kw > 0:
            scored.append(
                {
                    "chunk_id": r["id"],
                    "doc_id": r["doc_id"],
                    "title": r["title"],
                    "filename": r["filename"],
                    "file_type": r["file_type"],
                    "chunk_index": r["chunk_index"],
                    "excerpt": r["content"],
                    "score": score,
                }
            )
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[: max(1, min(20, int(limit)))]
