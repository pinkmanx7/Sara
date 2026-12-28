"""10 GB Storage Guard, Atomic SQLite Hot-Backup Vault, and Safe Restore Engine."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, settings
from app.db import utc_now

DEFAULT_BUDGET_GB = 10.0
_SAFE_FILENAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_backup_dir(db_path: Path | None = None) -> Path:
    base = (Path(db_path).parent if db_path else (BASE_DIR / "data")) / "backups"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _ollama_models_footprint(ollama_url: str) -> tuple[float, list[dict[str, Any]]]:
    try:
        from app.llm import OllamaClient

        st = OllamaClient(ollama_url or settings.ollama_base_url).status(use_cache=True)
        models = st.get("models") or []
        out = [{"name": m.get("name", ""), "size_gb": float(m.get("size_gb") or 0.0)} for m in models]
        total_mb = round(sum(float(m["size_gb"]) * 1024.0 for m in out), 1)
        return total_mb, out
    except Exception:
        return 0.0, []


def measure_storage_footprint(db: Any, budget_gb: float = DEFAULT_BUDGET_GB) -> dict[str, Any]:
    """Measure SARA app, personal DB, voice models, training cache, and Ollama model disk usage."""
    db_path = Path(getattr(db, "db_path", BASE_DIR / "data" / "jarvis.db"))
    data_dir = db_path.parent
    backup_dir = get_backup_dir(db_path)

    app_mb = round((_dir_size_bytes(BASE_DIR / "app") + _dir_size_bytes(BASE_DIR / "static")) / (1024**2), 2)
    android_mb = round(_dir_size_bytes(BASE_DIR / "android-app" / "www") / (1024**2), 2)
    data_mb = round(_dir_size_bytes(data_dir) / (1024**2), 2)
    backups_mb = round(_dir_size_bytes(backup_dir) / (1024**2), 2)
    voice_models_mb = round(_dir_size_bytes(BASE_DIR / "models") / (1024**2), 2)
    training_mb = round(
        (_dir_size_bytes(BASE_DIR / ".venv-train") + _dir_size_bytes(BASE_DIR / "training") + _dir_size_bytes(BASE_DIR / "unsloth_compiled_cache"))
        / (1024**2),
        1,
    )

    ollama_url = db.get_settings_map().get("ollama_base_url", settings.ollama_base_url)
    ollama_mb, ollama_models = _ollama_models_footprint(ollama_url)

    runtime_core_mb = round(app_mb + android_mb + data_mb + voice_models_mb, 2)
    # Deduplicate modelfiles/base weights roughly or show true effective AI runtime total
    active_stack_mb = round(runtime_core_mb + ollama_mb, 1)
    budget_mb = round(float(budget_gb) * 1024.0, 1)
    usage_pct = round(min(100.0, (active_stack_mb / budget_mb) * 100.0), 1) if budget_mb > 0 else 0.0

    recs: list[str] = []
    if training_mb > 1500:
        recs.append(f"Training archives (.venv-train + training/) use {round(training_mb / 1024.0, 2)} GB; delete or archive externally once fine-tuning finishes.")
    if len(ollama_models) > 2:
        recs.append("Keep only 1 primary quantized LLM (qwen2.5:7b ~4.7 GB or qwen2.5:3b ~1.9 GB) + nomic-embed-text (~0.3 GB) to stay comfortably under 10 GB.")
    elif ollama_mb > 6500:
        recs.append("Duplicate Ollama variants detected (e.g. sara-voice + qwen2.5:7b); keep one primary 7B Q4 model.")
    if data_mb > 500:
        recs.append("Run Storage Prune to trim old screenshots & vacuum SQLite WAL files.")
    if not recs:
        recs.append("Runtime + Personal Data + AI stack is lean and cleanly inside your 10 GB budget.")

    return {
        "budget_gb": round(float(budget_gb), 1),
        "budget_mb": budget_mb,
        "runtime_core_mb": runtime_core_mb,
        "data_mb": data_mb,
        "backups_mb": backups_mb,
        "voice_models_mb": voice_models_mb,
        "ollama_mb": ollama_mb,
        "ollama_models": ollama_models,
        "training_archive_mb": training_mb,
        "active_stack_mb": active_stack_mb,
        "active_stack_gb": round(active_stack_mb / 1024.0, 2),
        "usage_pct": usage_pct,
        "within_budget": active_stack_mb <= budget_mb,
        "breakdown": [
            {"label": "App Code + UI + Android Web", "mb": round(app_mb + android_mb, 2)},
            {"label": "Personal Data & Backups (data/)", "mb": data_mb},
            {"label": "Local Voice Models (Piper/Kokoro)", "mb": voice_models_mb},
            {"label": "Ollama LLMs & Embeddings", "mb": ollama_mb},
            {"label": "Optional Training Cache (.venv-train/training)", "mb": training_mb},
        ],
        "recommendations": recs,
    }


def _sqlite_hot_copy(src_db: Path, dst_db: Path) -> None:
    src = sqlite3.connect(str(src_db), timeout=15.0)
    dst = sqlite3.connect(str(dst_db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def create_safe_backup(
    db: Any,
    backup_dir: Path | None = None,
    keep_latest: int = 7,
    reason: str = "manual",
) -> dict[str, Any]:
    """Atomically snapshot personal SQLite DBs + metadata into a verified zip archive."""
    db_path = Path(getattr(db, "db_path", settings.db_path))
    target_dir = backup_dir or get_backup_dir(db_path)
    target_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:18]
    zip_name = f"sara_backup_{stamp}.zip"
    zip_path = target_dir / zip_name

    boss_db_path = db_path.parent / f"{db_path.stem}_boss.db"
    checksums: dict[str, str] = {}

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        snap_main = td_path / "jarvis.db"
        _sqlite_hot_copy(db_path, snap_main)
        checksums["jarvis.db"] = _sha256_file(snap_main)

        files_to_pack: list[tuple[Path, str]] = [(snap_main, "jarvis.db")]
        if boss_db_path.exists():
            snap_boss = td_path / "jarvis_boss.db"
            _sqlite_hot_copy(boss_db_path, snap_boss)
            checksums["jarvis_boss.db"] = _sha256_file(snap_boss)
            files_to_pack.append((snap_boss, "jarvis_boss.db"))

        manifest = {
            "app": "SARA AGENT",
            "created_at": utc_now(),
            "reason": reason,
            "checksums": checksums,
        }
        manifest_path = td_path / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        files_to_pack.append((manifest_path, "manifest.json"))

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for src_file, arc_name in files_to_pack:
                zf.write(src_file, arcname=arc_name)

    zip_sha = _sha256_file(zip_path)
    rotated = _rotate_backups(target_dir, keep_latest=max(1, int(keep_latest)))
    db.set_setting("last_auto_backup_at", utc_now())
    db.log_activity("system.backup", f"Created safe backup {zip_name} ({round(zip_path.stat().st_size / 1024.0, 1)} KB)")

    return {
        "ok": True,
        "filename": zip_name,
        "path": str(zip_path),
        "size_kb": round(zip_path.stat().st_size / 1024.0, 1),
        "sha256": zip_sha,
        "reason": reason,
        "rotated_removed": rotated,
        "synced_path": _sync_to_external_dir(db, zip_path),
    }


def _sync_to_external_dir(db: Any, file_path: Path) -> str:
    """Optionally replicate backup archive to a user-configured OneDrive/Google Drive/LAN folder."""
    sync_dir_raw = (db.get_settings_map().get("backup_sync_dir") or "").strip()
    if not sync_dir_raw:
        return ""
    try:
        dest_dir = Path(sync_dir_raw)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / file_path.name
        shutil.copy2(file_path, dest_file)
        return str(dest_file)
    except Exception:
        return ""


def create_encrypted_backup(
    db: Any,
    passphrase: str | None = None,
    keep_latest: int = 7,
    reason: str = "encrypted_vault",
) -> dict[str, Any]:
    """Create an AES-256-GCM encrypted `.saraenc` backup protected by Windows DPAPI or passphrase."""
    from app.services.vault_crypto import encrypt_file, ensure_vault_passphrase

    res = create_safe_backup(db, keep_latest=keep_latest, reason=reason)
    zip_path = Path(res["path"])
    enc_path = zip_path.with_suffix(".saraenc")
    secret = (passphrase or "").strip() or ensure_vault_passphrase(db)
    encrypt_file(zip_path, enc_path, secret)
    synced_enc = _sync_to_external_dir(db, enc_path)
    db.log_activity("system.backup_encrypted", f"Encrypted AES-256 backup {enc_path.name}")
    return {
        "ok": True,
        "filename": enc_path.name,
        "zip_filename": res["filename"],
        "size_kb": round(enc_path.stat().st_size / 1024.0, 1),
        "encrypted": True,
        "cipher": "AES-256-GCM (PBKDF2-SHA256 + Windows DPAPI)",
        "synced_path": synced_enc,
    }


def decrypt_and_restore_backup(
    db: Any,
    filename: str,
    passphrase: str | None = None,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """Decrypt a `.saraenc` backup using DPAPI/passphrase and restore SQLite atomically."""
    from app.services.vault_crypto import decrypt_file, ensure_vault_passphrase

    clean_name = Path(filename or "").name.strip()
    if not clean_name or not clean_name.endswith(".saraenc") or not set(clean_name).issubset(_SAFE_FILENAME_CHARS):
        raise ValueError("Invalid encrypted backup filename.")
    db_path = Path(getattr(db, "db_path", settings.db_path))
    target_dir = (backup_dir or get_backup_dir(db_path)).resolve()
    enc_path = (target_dir / clean_name).resolve()
    if not str(enc_path).startswith(str(target_dir)) or not enc_path.exists():
        raise FileNotFoundError(f"Encrypted backup '{clean_name}' not found.")

    secret = (passphrase or "").strip() or ensure_vault_passphrase(db)
    temp_zip = target_dir / f"_dec_{clean_name[:-8]}.zip"
    try:
        decrypt_file(enc_path, temp_zip, secret)
        out = restore_backup(db, temp_zip.name, backup_dir=target_dir)
    finally:
        if temp_zip.exists():
            temp_zip.unlink(missing_ok=True)
    return {"ok": True, "restored": clean_name, "encrypted": True, **out}


def _rotate_backups(backup_dir: Path, keep_latest: int = 7) -> int:
    zips = sorted(backup_dir.glob("sara_backup_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in zips[keep_latest:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def list_backups(db: Any, backup_dir: Path | None = None) -> list[dict[str, Any]]:
    db_path = Path(getattr(db, "db_path", settings.db_path))
    target_dir = backup_dir or get_backup_dir(db_path)
    if not target_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(
        list(target_dir.glob("sara_backup_*.zip")) + list(target_dir.glob("sara_backup_*.saraenc")),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )[:30]:
        st = p.stat()
        out.append(
            {
                "filename": p.name,
                "encrypted": p.suffix == ".saraenc",
                "size_kb": round(st.st_size / 1024.0, 1),
                "size_mb": round(st.st_size / (1024**2), 3),
                "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return out


def restore_backup(db: Any, filename: str, backup_dir: Path | None = None) -> dict[str, Any]:
    """Validate and atomically restore a SARA backup zip into live SQLite databases."""
    clean_name = Path(filename or "").name.strip()
    if not clean_name or not clean_name.endswith(".zip") or not set(clean_name).issubset(_SAFE_FILENAME_CHARS):
        raise ValueError("Invalid backup filename.")

    db_path = Path(getattr(db, "db_path", settings.db_path))
    target_dir = (backup_dir or get_backup_dir(db_path)).resolve()
    zip_path = (target_dir / clean_name).resolve()
    if not str(zip_path).startswith(str(target_dir)) or not zip_path.exists():
        raise FileNotFoundError(f"Backup '{clean_name}' not found.")

    boss_db_path = db_path.parent / f"{db_path.stem}_boss.db"
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            if "jarvis.db" not in names:
                raise ValueError("Backup archive does not contain jarvis.db.")
            zf.extract("jarvis.db", path=td_path)
            if "jarvis_boss.db" in names:
                zf.extract("jarvis_boss.db", path=td_path)

        main_extracted = td_path / "jarvis.db"
        if main_extracted.read_bytes()[:15] != b"SQLite format 3":
            raise ValueError("Corrupt jarvis.db header inside backup.")
        _sqlite_hot_copy(main_extracted, db_path)

        boss_extracted = td_path / "jarvis_boss.db"
        if boss_extracted.exists() and boss_extracted.read_bytes()[:15] == b"SQLite format 3":
            _sqlite_hot_copy(boss_extracted, boss_db_path)

    db.log_activity("system.restore", f"Restored personal backup {clean_name}")
    return {"ok": True, "restored": clean_name}


def prune_storage(
    db: Any,
    keep_backups: int = 7,
    max_screenshot_days: int = 7,
    max_activity_rows: int = 500,
    remove_unsloth_cache: bool = False,
) -> dict[str, Any]:
    """Reclaim disk space safely: trim old screenshots, activity logs, WAL checkpoint & VACUUM."""
    db_path = Path(getattr(db, "db_path", settings.db_path))
    data_dir = db_path.parent
    backup_dir = get_backup_dir(db_path)

    deleted_screenshots = 0
    reclaimed_bytes = 0
    shots_dir = data_dir / "screenshots"
    cutoff = time.time() - (max(1, int(max_screenshot_days)) * 86400)
    if shots_dir.exists():
        for png in shots_dir.glob("*.png"):
            try:
                if png.stat().st_mtime < cutoff:
                    sz = png.stat().st_size
                    png.unlink()
                    deleted_screenshots += 1
                    reclaimed_bytes += sz
            except OSError:
                pass

    rotated_backups = _rotate_backups(backup_dir, keep_latest=max(1, int(keep_backups)))

    trimmed_logs = 0
    with db.connect() as conn:
        cur = conn.execute(
            """
            DELETE FROM activity_logs
            WHERE id NOT IN (SELECT id FROM activity_logs ORDER BY id DESC LIMIT ?)
            """,
            (max(50, int(max_activity_rows)),),
        )
        trimmed_logs = int(cur.rowcount or 0)

    # Compact SQLite WAL & database file
    raw_conn = sqlite3.connect(str(db_path), timeout=15.0)
    try:
        raw_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        raw_conn.execute("VACUUM")
    finally:
        raw_conn.close()

    cache_cleared_mb = 0.0
    if remove_unsloth_cache:
        cache_dir = BASE_DIR / "unsloth_compiled_cache"
        if cache_dir.exists():
            cache_cleared_mb = round(_dir_size_bytes(cache_dir) / (1024**2), 2)
            shutil.rmtree(cache_dir, ignore_errors=True)

    db.log_activity(
        "system.prune",
        f"Pruned {deleted_screenshots} old screenshots, {trimmed_logs} logs, {rotated_backups} backups",
    )
    return {
        "ok": True,
        "deleted_screenshots": deleted_screenshots,
        "rotated_backups": rotated_backups,
        "trimmed_activity_logs": trimmed_logs,
        "reclaimed_mb": round(reclaimed_bytes / (1024**2) + cache_cleared_mb, 2),
        "storage": measure_storage_footprint(db),
    }


def evict_ollama_models(ollama_url: str | None = None, active_model: str = "") -> list[str]:
    """Unload active Ollama models from RAM/VRAM via keep_alive=0 (offline-safe)."""
    base = (ollama_url or settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/")
    evicted: list[str] = []
    try:
        from app.net import get_client

        client = get_client(timeout=2.5)
        targets: list[str] = []
        ps = client.get(f"{base}/api/ps", timeout=2.0)
        if ps.status_code == 200:
            for item in (ps.json().get("models") or []):
                name = str(item.get("name") or item.get("model") or "").strip()
                if name and name not in targets:
                    targets.append(name)
        if active_model and active_model not in targets:
            targets.append(active_model)
        for model_name in targets:
            try:
                r = client.post(
                    f"{base}/api/generate",
                    json={"model": model_name, "prompt": "", "keep_alive": 0, "stream": False},
                    timeout=2.5,
                )
                if r.status_code == 200:
                    evicted.append(model_name)
            except Exception:
                pass
    except Exception:
        pass
    return evicted


def deep_junk_and_cache_sweep(
    db: Any,
    *,
    evict_ollama: bool = True,
    clean_logs: bool = True,
    max_screenshot_days: int = 1,
    keep_backups: int = 7,
) -> dict[str, Any]:
    """Unified Junk, Log Rotation, Temp-File, SQLite Vacuum & Ollama VRAM/RAM Sweep."""
    reclaimed_bytes = 0
    cleaned_files = 0
    rotated_logs = 0

    data_dir = Path(db.db_path).parent if getattr(db, "db_path", None) else (BASE_DIR / "data")
    if clean_logs and data_dir.exists():
        for log_file in list(data_dir.glob("*.log")) + list((BASE_DIR / "logs").glob("*.log") if (BASE_DIR / "logs").exists() else []):
            try:
                sz = log_file.stat().st_size
                if sz > 128 * 1024:
                    lines = log_file.read_text(encoding="utf-8", errors="ignore").splitlines()[-200:]
                    new_text = "\n".join(lines) + ("\n" if lines else "")
                    log_file.write_text(new_text, encoding="utf-8")
                    reclaimed_bytes += max(0, sz - len(new_text.encode("utf-8")))
                    rotated_logs += 1
            except OSError:
                pass

    # Remove stale temporary WAV/audio/cache files inside data/
    for pattern in ("*.tmp", "*.wav", "*.bak"):
        for tmp_file in data_dir.glob(pattern):
            try:
                reclaimed_bytes += tmp_file.stat().st_size
                tmp_file.unlink()
                cleaned_files += 1
            except OSError:
                pass

    prune_res = prune_storage(
        db,
        keep_backups=keep_backups,
        max_screenshot_days=max_screenshot_days,
        max_activity_rows=250,
    )

    evicted_models: list[str] = []
    if evict_ollama:
        smap = db.get_settings_map()
        ollama_url = smap.get("ollama_base_url") or settings.ollama_base_url
        active_model = smap.get("ollama_model") or "qwen2.5:7b"
        evicted_models = evict_ollama_models(ollama_url, active_model=active_model)

    # Scan optional training/build folders to inform user safely without deleting code
    bloat_alerts: list[dict[str, Any]] = []
    for label, rel in (
        ("Training Venv (.venv-train)", BASE_DIR / ".venv-train"),
        ("Fine-tune Artifacts (training)", BASE_DIR / "training"),
        ("Android Gradle Cache", BASE_DIR / "android-app" / "android" / ".gradle"),
    ):
        mb = round(_dir_size_bytes(rel) / (1024**2), 1)
        if mb >= 50.0:
            bloat_alerts.append({"label": label, "mb": mb, "path": str(rel)})

    total_reclaimed_mb = round(reclaimed_bytes / (1024**2) + float(prune_res.get("reclaimed_mb") or 0.0), 2)
    db.log_activity(
        "system.cache_sweep",
        f"Deep sweep reclaimed {total_reclaimed_mb} MB (logs={rotated_logs}, tmp={cleaned_files}, shots={prune_res.get('deleted_screenshots', 0)})",
    )
    return {
        "ok": True,
        "reclaimed_mb": total_reclaimed_mb,
        "deleted_screenshots": prune_res.get("deleted_screenshots", 0),
        "rotated_logs": rotated_logs,
        "cleaned_temp_files": cleaned_files,
        "trimmed_activity_logs": prune_res.get("trimmed_activity_logs", 0),
        "ollama_evicted": evicted_models,
        "bloat_alerts": bloat_alerts,
        "storage": prune_res.get("storage") or measure_storage_footprint(db),
    }


def run_auto_backup_if_due(db: Any, interval_hours: float = 24.0) -> dict[str, Any] | None:
    """Called safely by BackgroundScheduler to keep automated daily backups fresh."""
    s = db.get_settings_map()
    if s.get("auto_backup_enabled", "true") == "false":
        return None
    last_raw = (s.get("last_auto_backup_at") or "").strip()
    if last_raw:
        try:
            last_dt = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
            if (datetime.now(timezone.utc) - last_dt) < timedelta(hours=interval_hours):
                return None
        except ValueError:
            pass
    return create_safe_backup(db, keep_latest=7, reason="scheduled_auto")
