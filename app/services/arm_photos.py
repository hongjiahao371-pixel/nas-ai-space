"""Persist only unfinished ARM photo work; never treat a classifier tag as a caption."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import time

from app.database import Database, utc_now
from app.services.local_ai import ModelMemoryPressure

INDEX_TASKS = {"index_files", "index_pending", "scan_library", "reindex_all", "repair_index"}


def enabled() -> bool:
    # The ARM deployment helper emits "light" on <=8 GiB machines,
    # while the UGOS image supplies a board-specific profile.
    return os.getenv("NAS_AI_ARM_PROFILE") in {"light", "ugos-rk3588"}


class DeferredPhotos(ModelMemoryPressure):
    def __init__(self, required_mb, files):
        super().__init__(required_mb)
        self.files = files


def checkpoint(db: Database, task_id: int, file: dict, result: dict) -> None:
    """Expose searchable, verified text on new files only. Do not replace a previous index."""
    caption = result.get("caption", "").strip()
    text = result.get("text", "").strip()
    if not (caption or text) or file["status"] != "pending" or file.get("indexed_at"):
        return
    metadata = dict(result.get("metadata") or {})
    metadata["arm_photo_stage"] = "embedding" if caption else "vision"
    with db.transaction() as conn:
        changed = conn.execute(
            """UPDATE files SET extracted_text=?,ai_caption=?,metadata_json=?,quick_hash=?,
                      vision_status=?,embedding_status='pending',updated_at=?
               WHERE id=? AND kind='image' AND status='pending' AND manual_caption=''
               AND indexed_at IS NULL AND path=? AND size=? AND mtime_ns=?
               AND NOT EXISTS (SELECT 1 FROM content_chunks WHERE file_id=files.id)
               AND NOT EXISTS (SELECT 1 FROM excluded_project_files WHERE file_id=files.id)
               AND EXISTS (SELECT 1 FROM tasks WHERE id=? AND cancel_requested=0)
               AND (ai_caption='' OR ai_caption=?)""",
            (text, caption, json.dumps(metadata, ensure_ascii=False), result["quick_hash"],
             "ready" if caption else "pending", utc_now(), file["id"], file["path"],
             file["size"], file["mtime_ns"], task_id, caption),
        )
        if changed.rowcount:
            conn.execute("DELETE FROM files_fts WHERE rowid=?", (file["id"],))
            conn.execute("INSERT INTO files_fts(rowid,name,path,content,caption) VALUES (?,?,?,?,?)",
                         (file["id"], file["name"], file["relative_path"], text, caption))


def park(db: Database, task_id: int, pending: DeferredPhotos) -> bool:
    with db.transaction() as conn:
        task = conn.execute("SELECT status,cancel_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task or task[0] != "running" or task[1]:
            return False
        previous = conn.execute("SELECT attempts,files FROM photo_resume WHERE task_id=?", (task_id,)).fetchone()
        # A successful subset starts a fresh backoff window.
        progress = previous and len(pending.files) < len(json.loads(previous[1]))
        attempts = previous[0] + 1 if previous and not progress else 1
        delay = min(600, 60 * 2 ** min(attempts - 1, 4))
        conn.execute("""INSERT OR REPLACE INTO photo_resume
                        (task_id,files,required_mb,attempts,retry_at) VALUES (?,?,?,?,?)""",
                     (task_id, json.dumps(pending.files), pending.required_mb, attempts, time.time()+delay))
        conn.execute("""UPDATE tasks SET status='pending',message=?,heartbeat_at=? WHERE id=?""",
                     (f"内存紧张，已保留已完成内容，等待自动续处理 {len(pending.files)} 个文件", utc_now(), task_id))
        return True


def edit_signature(row: dict) -> str:
    edits = [row.get("manual_caption") or "", row.get("manual_transcript") or ""]
    return hashlib.sha256(json.dumps(edits).encode()).hexdigest()


def resume_ids(db: Database, waiting: dict) -> list[int]:
    """An interrupted scan is resumed as its original subset, never a fresh library scan."""
    ids = []
    for fid, size, mtime, inode, status, indexed, path, edits in json.loads(waiting["files"]):
        row = db.fetchone("""SELECT f.path, f.manual_caption, f.manual_transcript FROM files f JOIN libraries l ON l.id=f.library_id
            WHERE f.id=? AND l.enabled=1 AND f.status<>'missing'
              AND f.size=? AND f.mtime_ns=? AND f.inode=?
              AND f.status=? AND f.indexed_at IS ? AND f.path=?
              AND f.id NOT IN (SELECT file_id FROM excluded_project_files)""", (fid, size, mtime, inode, status, indexed, path))
        if not row or edit_signature(row) != edits:
            continue
        try:
            st = Path(row["path"]).stat()
        except OSError:
            continue
        if st.st_size == size and st.st_mtime_ns == mtime and (not inode or st.st_ino == inode):
            ids.append(fid)
    return ids
