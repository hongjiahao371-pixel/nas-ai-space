"""Per-project intake. Only new versions enter this durable outbox."""
import asyncio
import logging
import time
from pathlib import Path

from app.services import editing_proxy

log = logging.getLogger(__name__)


async def dispatch(tasks):
    db = tasks.database
    now = int(time.time())
    due = db.fetchall("""SELECT n.project_id,n.library_id,n.directory FROM project_ingest i
        JOIN project_nas_settings n ON n.project_id=i.project_id JOIN projects p ON p.id=n.project_id
        JOIN libraries l ON l.id=n.library_id WHERE i.auto_sync=1 AND i.next_sync<=?
        AND l.enabled=1 AND p.status='active' AND n.directory<>''""", (now,))
    for binding in due:
        lid = binding["library_id"]
        if any(db.active_task_for_library(kind, lid) for kind in ("scan_library", "scan_only", "project_nas_sync")):
            continue
        root = Path(binding["directory"])
        try:
            if not await asyncio.to_thread(root.is_dir) or root.resolve() != root:
                continue
        except (OSError, RuntimeError):
            continue
        await tasks.submit_unique("project_nas_sync", binding, priority=5)
        # A scan covers every project in this library. Existing watcher events
        # still take effect between periodic reconciliations.
        db.execute("""UPDATE project_ingest SET next_sync=? WHERE auto_sync=1 AND project_id IN
            (SELECT project_id FROM project_nas_settings WHERE library_id=?)""", (now + 300, lid))
    if not db.fetchone("SELECT 1 AS pending FROM ingest_proxy_queue LIMIT 1"):
        return
    if sum(len(db.active_tasks(t)) for t in ("editing_proxy", "library_media_proxy")) >= 6:
        return
    rows = db.fetchall("""SELECT q.version_id,i.playback,i.editing,v.file_id,v.archived_at,
            a.cover_version_id,p.status,
            EXISTS(SELECT 1 FROM project_proxy_exports e WHERE e.project_id=i.project_id
                   AND e.profile=i.editing AND q.version_id>e.after_version) AS sidecar
            FROM ingest_proxy_queue q JOIN project_ingest i ON i.project_id=q.project_id
            JOIN projects p ON p.id=i.project_id JOIN asset_versions v ON v.id=q.version_id
            JOIN assets a ON a.id=v.asset_id AND a.project_id=i.project_id ORDER BY q.version_id LIMIT 2""")
    for row in rows:
        vid = row["version_id"]
        if row["archived_at"] is None and row["cover_version_id"] == vid and row["status"] == "active":
            file = db.get_file(row["file_id"]) if row["file_id"] else None
            if file and file["status"] != "missing":
                if row["playback"]:
                    await tasks.submit_unique("library_media_proxy", {
                        "file_id": file["id"], "source_revision": f"{file['size']}:{file['mtime_ns']}",
                        "quality": row["playback"]}, priority=3)
                if row["editing"]:
                    try:
                        _, _, source = await asyncio.to_thread(editing_proxy.source_context, db, tasks.settings, vid)
                        revision = editing_proxy.revision(source)
                    except (OSError, ValueError, PermissionError):
                        revision = "offline"
                    await tasks.submit_unique("editing_proxy", {
                        "version_id": vid, "revision": revision, "profile": row["editing"],
                        **({"auto_export": True} if row["sidecar"] else {})}, priority=3)
        db.execute("DELETE FROM ingest_proxy_queue WHERE version_id=?", (vid,))


async def run_ingest(tasks):
    while not tasks.stopping:
        await asyncio.sleep(4)
        try:
            if not tasks.quiescing:
                await dispatch(tasks)
        except Exception:
            log.exception("无法调度项目入库任务")
