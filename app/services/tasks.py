from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import Settings
from app.database import Database, utc_now
from app.services.extractors import (
    caption_upgrade_content,
    embed_caption_upgrade,
    embed_index_chunks,
    index_file,
    prepare_caption_upgrade_image,
)
from app.services.faces import analyze_people
from app.services.hardware import detect_hardware, memory_runtime
from app.services import arm_photos, project_colors
from app.services.backup_schedule import BackupSchedule
from app.services.recovery import create_database_backup, database_points
from app.services.ingest import collect_project_inbox
from app.services.local_ai import LocalAIClient, ModelMemoryPressure
from app.services.albums import analyze_events, analyze_places
from app.services.organizer import analyze_duplicates, analyze_similar
from app.services.proxy import generate_comment_video, generate_library_proxy, generate_look_preview, generate_proxy
from app.services.productivity import ProductivityService
from app.services.scanner import scan_library
from app.services.runtime_history import RuntimeHistory
from app.services.share_cloud_cache import ShareCloudCache
from app.services.vectors import VectorStore
from app.services.workspaces import WorkspaceService


logger = logging.getLogger(__name__)


@dataclass
class _PendingImage:
    """Only small extraction results survive the turn. No decoded frames are kept."""

    original: dict[str, Any]
    result: dict[str, Any]
    chunks: list[dict[str, Any]]

    def matches(self, current: dict[str, Any] | None) -> bool:
        if not current or current.get("status") == "missing":
            return False
        for key in ("path", "kind", "size", "mtime_ns", "inode", "manual_caption", "manual_transcript"):
            if current.get(key) != self.original.get(key):
                return False
        try:
            info = Path(current["path"]).stat()
        except OSError:
            return False
        return (info.st_size == current["size"] and info.st_mtime_ns == current["mtime_ns"]
                and (not current.get("inode") or info.st_ino == current["inode"]))


class _IndexSuperseded(Exception):
    """A queued source changed while another file was being described."""


class TaskManager:
    def __init__(self, database: Database, settings: Settings, ai: LocalAIClient, vectors: VectorStore):
        self.database = database
        self.settings = settings
        self.ai = ai
        self.vectors = vectors
        self.productivity = ProductivityService(database, settings, ai)
        self.share_cloud_cache = ShareCloudCache(database, settings)
        self.workspaces = WorkspaceService(database)
        self.queue: asyncio.PriorityQueue[tuple[int, int]] = asyncio.PriorityQueue()
        self.light_queue: asyncio.PriorityQueue[tuple[int, int]] = asyncio.PriorityQueue()
        self.workers: list[asyncio.Task] = []
        self.light_workers: list[asyncio.Task] = []
        self.scheduler: asyncio.Task | None = None
        self.index_policy_changed = asyncio.Event()
        self.maintenance: asyncio.Task | None = None
        self.backup_scheduler: asyncio.Task | None = None
        self.backup_changed = asyncio.Event()
        self.scan_locks: dict[int, asyncio.Lock] = {}
        self.stopping = False
        self.quiescing = False
        self.running_workers = 0
        self.backup_gate = asyncio.Lock()
        from app.services.recovery import RecoveryService
        from app.services.notifications import NotificationService
        self.recovery = RecoveryService(database,settings,vectors)
        self.external_notifications = NotificationService(database,settings)
        self.completed_since_prune = 0
        self._photo_timers: dict[int, asyncio.TimerHandle] = {}
        self._last_album_refresh_at = 0.0
        self._file_locks = [threading.Lock() for _ in range(64)]
        self._memory_floor_mb = 0
        self._memory_retry_at = 0.0
        self._memory_probe_used = False
        self.runtime_history = RuntimeHistory(settings, database)
        self.maintenance_state: dict[str, Any] = {
            "last_run_at": None,
            "last_backup": "",
            "last_pruned": 0,
            "last_error": "",
        }
        self.ingest_worker = None
        self.scheduler_state: dict[str, Any] = {
            "state": "starting",
            "reason": "调度器正在启动",
            "resource_mode": "unknown",
            "checked_at": None,
            "last_submitted_at": None,
            "last_task_id": None,
        }

    @asynccontextmanager
    async def quiesce(self):
        async with self.backup_gate:
            self.quiescing=True
            started=time.monotonic()
            try:
                while self.running_workers:
                    if time.monotonic()-started>1800:raise RuntimeError('后台任务尚未结束，请稍后创建完整备份')
                    await asyncio.sleep(.2)
                yield
            finally:
                self.quiescing=False

    async def start(self) -> None:
        self.database.prune_tasks(self.settings.task_retention_count, self.settings.task_retention_days)
        for task_id in self.database.recover_tasks():
            task = self.database.get_task(task_id)
            if task:
                await self._enqueue(task["type"], int(task["priority"]), task_id)
        count = self.settings.task_workers or max(1, min(2, detect_hardware().plan.index_workers))
        self.workers = [asyncio.create_task(self._worker(index, self.queue), name=f"task-worker-{index}") for index in range(count)]
        self.light_workers = [asyncio.create_task(self._worker(0, self.light_queue), name="task-light-worker")]
        from app.services.ingest_policy import run_ingest
        self.ingest_worker = asyncio.create_task(run_ingest(self), name="ingest-scheduler")
        self.scheduler = asyncio.create_task(self._auto_index_loop(), name="auto-index-scheduler")
        self.backup_scheduler = asyncio.create_task(self._backup_loop(), name="backup-scheduler")
        self.maintenance = asyncio.create_task(self._maintenance_loop(), name="maintenance-scheduler")

    async def stop(self) -> None:
        self.stopping = True
        for timer in self._photo_timers.values():
            timer.cancel()
        self._photo_timers.clear()
        tasks = [*self.workers, *self.light_workers]
        tasks.extend(task for task in (self.scheduler, self.maintenance, self.backup_scheduler, self.ingest_worker) if task is not None)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def submit(
        self,
        task_type: str,
        payload: dict[str, Any],
        priority: int = 0,
        user_id: int | None = None,
    ) -> int:
        task_id = self.database.create_task(task_type, payload, priority, user_id)
        await self._enqueue(task_type, priority, task_id)
        return task_id

    async def _enqueue(self, task_type: str, priority: int, task_id: int) -> None:
        queue = self.light_queue if task_type == "scan_only" else self.queue
        await queue.put((-priority, task_id))

    async def submit_unique(
        self,
        task_type: str,
        payload: dict[str, Any],
        priority: int = 0,
        user_id: int | None = None,
    ) -> tuple[int, bool]:
        if task_type == "scan_only":
            task_id, existing = self.database.create_or_reuse_discovery(payload, priority, user_id)
            if not existing:
                await self._enqueue(task_type, priority, task_id)
            return task_id, existing
        requested_scope = self._dedupe_scope(task_type, payload)
        for existing in self.database.active_tasks(task_type):
            if self._dedupe_scope(task_type, existing.get("payload") or {}) == requested_scope:
                return int(existing["id"]), True
        return await self.submit(task_type, payload, priority, user_id), False

    @staticmethod
    def _dedupe_scope(task_type: str, payload: dict[str, Any]) -> tuple[Any, ...]:
        if task_type == "collect_project_inbox":
            return task_type, payload.get("project_id"), payload.get("eagle_version_id"), payload.get("source_revision"), payload.get("folder_id"), payload.get("eagle_upload"), payload.get("user_id")
        if task_type in {"index_pending", "repair_index", "upgrade_captions"}:
            return (
                task_type,
                int(payload["library_id"]) if payload.get("library_id") is not None else None,
                str(payload.get("kind") or ""),
            )
        if task_type == "index_files":
            return task_type, tuple(sorted({int(value) for value in payload.get("file_ids", [])}))
        if task_type == "share_watermark_batch":
            return task_type, payload["share_id"]
        if task_type == "share_watermark":
            return task_type, payload.get("share_id"), payload.get("version_id"), payload.get("key")
        if task_type == "comment_video_preview":
            return task_type, payload["comment_id"], payload["name"], payload["revision"]
        if task_type == "library_media_proxy":
            return task_type, payload.get("file_id"), payload.get("source_revision"), payload.get("quality")
        if task_type == "office_preview":
            identifier = ("file", payload["file_id"]) if payload.get("file_id") else ("version", payload.get("version_id"))
            return task_type, identifier, payload.get("source_revision", "")
        if task_type == "generate_proxy":
            return task_type, payload.get("version_id")
        if task_type == "editing_proxy":
            return (task_type, payload.get("version_id"), payload.get("profile"), payload.get("revision"),
                    bool(payload.get("auto_export")))
        if task_type == "share_cloud_cache":
            return task_type, payload.get("share_id"), payload.get("revision", ""), payload.get("repair_version")
        if task_type == "project_colors":
            return task_type, payload.get("project_id"), bool(payload.get("retry")), payload.get("library_id"), payload.get("kind", "")
        if task_type == "project_nas_sync":
            return task_type, payload.get("project_id")
        return (task_type,)

    async def submit_unique_file(
        self,
        task_type: str,
        file_id: int,
        payload: dict[str, Any],
        priority: int = 0,
        user_id: int | None = None,
    ) -> tuple[int, bool]:
        # 按文件去重：同一文件已有排队/进行中的同类任务时直接复用，避免重复提交堆积重资源任务
        # Running jobs may already have read the old manual values. Coalesce
        # repeated edits into one pending successor for this file only.
        manual = task_type == "index_files" and payload.get("source") in {"manual_caption", "manual_transcript"}
        existing = self.database.active_task_with_file(task_type, file_id, pending_only=manual)
        if existing:
            return int(existing["id"]), True
        return await self.submit(task_type, payload, priority, user_id), False

    async def retry(self, task_id: int) -> None:
        self.database.reset_task(task_id)
        task = self.database.get_task(task_id)
        if task:
            await self._enqueue(task["type"], int(task["priority"]), task_id)

    def _notify_user(self, task: dict[str, Any], title: str, body: str) -> None:
        user_id = task.get("user_id")
        if user_id is None:
            return
        try:
            self.database.execute(
                """INSERT INTO notifications(user_id, type, title, body, target_type, target_id, created_at)
                   VALUES (?, 'task.finished', ?, ?, 'task', ?, ?)""",
                (int(user_id), title, body[:240], str(task["id"]), utc_now()),
            )
        except Exception:
            logger.exception("Failed to record task notification")

    def _retry_photo_later(self, task_id: int, priority: int, delay: float) -> None:
        def enqueue():
            self._photo_timers.pop(task_id, None)
            # The worker rechecks task state and handles transient database
            # errors. A read here could lose the only timer on a locked DB.
            if not self.stopping:
                self.queue.put_nowait((priority, task_id))
        previous = self._photo_timers.pop(task_id, None)
        if previous:
            previous.cancel()
        self._photo_timers[task_id] = asyncio.get_running_loop().call_later(delay, enqueue)

    async def _pause_for_memory(
        self, task_id: int, priority: int, pressure: ModelMemoryPressure, *, can_resume: bool,
    ) -> None:
        if self.stopping or self.database.is_task_cancelled(task_id):
            self.database.mark_task_cancelled(task_id)
            return
        if can_resume and isinstance(pressure, arm_photos.DeferredPhotos):
            # Retry the transaction only, never the inference. park() checks for
            # cancellation inside the same transaction on both attempts.
            try:
                parked = await asyncio.to_thread(arm_photos.park, self.database, task_id, pressure)
            except sqlite3.OperationalError:
                await asyncio.sleep(0.25)
                parked = await asyncio.to_thread(arm_photos.park, self.database, task_id, pressure)
            if parked:
                self._retry_photo_later(task_id, priority, 60)
            else:
                self.database.mark_task_cancelled(task_id)
            return
        # Keep the job retryable through the existing task center.
        self._memory_floor_mb = pressure.required_mb
        self._memory_retry_at = time.monotonic() + 60
        reason = "内存压力过高，已暂停本批，未完成的文件保留原索引。内存恢复后可重试。"
        current = self.database.get_task(task_id)
        self.database.update_task(task_id, current["progress"], reason)
        self.database.fail_task_with_notification(
            task_id, current.get("user_id"), reason, title="内存不足，已暂停处理",
        )

    async def _worker(self, _: int, queue: asyncio.PriorityQueue[tuple[int, int]]) -> None:
        while not self.stopping:
            queue_priority, task_id = await queue.get()
            task: dict[str, Any] | None = None
            task_started = False
            try:
                while self.quiescing and not self.stopping:
                    await asyncio.sleep(.1)
                resume = None
                task = self.database.get_task(task_id)
                if not task or task["cancel_requested"]:
                    self.database.mark_task_cancelled(task_id)
                    continue
                scheduled = (self.settings.internal_index_controller
                             and task["payload"].get("source") == "schedule"
                             and task["type"] in self.SCHEDULED_INDEX_TYPES)
                # Recovered batches must still be allowed by today's policy.
                if scheduled and not self._batch_allowed(task, self.index_policy(), datetime.now().hour):
                    self.database.cancel_task(task_id)
                    continue
                scope = ({"library_id": task["payload"].get("library_id"),
                          "kind": task["payload"].get("kind", ""), "enabled_only": True}
                         if scheduled else {})
                # Cancelling a pending look and immediately retrying can leave
                # two copies of its queue entry with the same task id.
                if task["type"] == "generate_look_preview" and task["status"] != "pending":
                    continue
                if arm_photos.enabled() and task["type"] in arm_photos.INDEX_TASKS:
                    if task["status"] != "pending":
                        continue
                    resume = self.database.fetchone("SELECT * FROM photo_resume WHERE task_id=?", (task_id,))
                    if resume:
                        delay = resume["retry_at"] - time.time()
                        available = memory_runtime()["available_bytes"]
                        if delay > 0 or (available and available < resume["required_mb"] * 1024**2):
                            self.database.execute("UPDATE tasks SET heartbeat_at=? WHERE id=? AND status='pending'",
                                                  (utc_now(), task_id))
                            self._retry_photo_later(task_id, queue_priority, min(60, delay) if delay > 0 else 60)
                            continue
                self.database.start_task(task_id)
                task_started = True
                self.running_workers += 1
                message = "完成"
                if resume:
                    ids = await asyncio.to_thread(arm_photos.resume_ids, self.database, resume)
                    message = await self._index_file_ids(task_id, ids)
                elif task["type"] == "scan_library":
                    message = await self._scan_and_index(task_id, int(task["payload"]["library_id"]))
                elif task["type"] == "scan_only":
                    message = await self._scan_only(task_id, int(task["payload"]["library_id"]))
                elif task["type"] == "project_nas_sync":
                    payload = task["payload"]
                    binding = self.workspaces.nas_settings(int(payload["project_id"]))
                    if binding["directory"] != payload["directory"] or binding["library_id"] != payload["library_id"]:
                        raise ValueError("NAS 项目目录已重新关联，请刷新后重试")
                    result = await self._scan(task_id, int(binding["library_id"]))
                    imported = result.get("project_imports", {}).get(int(payload["project_id"]), 0)
                    message = f"NAS 目录同步完成，新增 {imported:,} 个项目素材"
                elif task["type"] == "reindex_all":
                    self.database.execute(
                        """UPDATE files SET status = 'pending', error = '', retry_count = 0,
                           last_attempt_at = NULL, next_retry_at = NULL, terminal_error = 0,
                           last_error_fingerprint = '' WHERE status <> 'missing'
                           AND id NOT IN (SELECT file_id FROM excluded_project_files)"""
                    )
                    message = await self._index_pending(
                        task_id,
                        None,
                        order=str(task["payload"].get("order") or "balanced"),
                    )
                elif task["type"] == "index_pending":
                    message = await self._index_pending(
                        task_id,
                        task["payload"].get("library_id"),
                        limit=task["payload"].get("limit"),
                        kind=str(task["payload"].get("kind") or ""),
                        order=str(task["payload"].get("order") or "balanced"),
                        enabled_only=scheduled,
                    )
                elif task["type"] == "index_files":
                    message = await self._index_file_ids(
                        task_id,
                        [int(value) for value in task["payload"].get("file_ids", [])],
                    )
                elif task["type"] == "restore_file":
                    message = await self._restore_file(
                        task_id,
                        int(task["payload"]["library_id"]),
                        str(task["payload"]["path"]),
                    )
                elif task["type"] == "upgrade_captions":
                    file_ids = self.database.caption_upgrade_file_ids(int(task["payload"].get("limit") or 50), **scope)
                    message = await self._upgrade_captions(task_id, file_ids)
                elif task["type"] == "repair_index":
                    file_ids = self.database.repair_file_ids(int(task["payload"].get("limit") or 50), **scope)
                    message = await self._index_file_ids(task_id, file_ids)
                elif task["type"] == "project_colors":
                    message = await asyncio.to_thread(
                        project_colors.prepare, self.database, self.settings, task["payload"],
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.stopping or self.database.is_task_cancelled(task_id),
                    )
                elif task["type"] == "analyze_duplicates":
                    result = await asyncio.to_thread(
                        analyze_duplicates, self.database, self.settings,
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = f"发现 {result['groups']:,} 组重复文件"
                elif task["type"] == "analyze_similar":
                    result = await asyncio.to_thread(
                        analyze_similar, self.database, self.settings,
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = f"发现 {result['groups']:,} 组相似照片"
                elif task["type"] == "analyze_people":
                    result = await asyncio.to_thread(
                        analyze_people, self.database, self.settings,
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = f"识别 {result['people']:,} 组人物、{result['faces']:,} 张人脸"
                elif task["type"] == "analyze_places":
                    result = await asyncio.to_thread(
                        analyze_places, self.database,
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = f"生成 {result['places']:,} 个地点相册"
                elif task["type"] == "analyze_events":
                    result = await asyncio.to_thread(
                        analyze_events, self.database,
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = f"生成 {result['events']:,} 个事件相册"
                elif task["type"] == "export_clip":
                    from app.services.media_exports import export_clip
                    result=await asyncio.to_thread(export_clip,self.database,self.settings,int(task['payload']['export_id']),
                                                  lambda:self.database.is_task_cancelled(task_id))
                    message=f"视频片段已导出 · {result['duration']:.2f}秒"
                elif task["type"] == "office_preview":
                    from app.services.office_preview import render_office_pdf
                    version = self.workspaces.version(int(task["payload"]["version_id"])) if task["payload"].get("version_id") else None
                    file = self.database.get_file(version["file_id"]) if version and version.get("file_id") else None
                    if not file and task["payload"].get("file_id"):
                        file = self.database.get_file(int(task["payload"]["file_id"]))
                    if not file:
                        raise ValueError("原文件已离线")
                    await asyncio.to_thread(render_office_pdf, self.settings, Path(file["path"]),
                                            lambda: self.database.is_task_cancelled(task_id))
                    message = "文档排版预览已生成"
                elif task["type"] == "editing_proxy":
                    from app.services.editing_proxy import generate
                    result = await asyncio.to_thread(
                        generate, self.database, self.settings, int(task["payload"]["version_id"]),
                        task["payload"]["profile"], task["payload"]["revision"], task.get("user_id"),
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = "剪辑代理已生成并完成媒体属性校验"
                    if task["payload"].get("auto_export"):
                        from app.services.editing_proxy import publish_automatic
                        published = await asyncio.to_thread(
                            publish_automatic, self.database, self.settings, task["payload"],
                            lambda: self.database.is_task_cancelled(task_id),
                        )
                        if published:
                            result["sidecar"] = published
                            message = "剪辑代理已校验并写入原片旁的 .nasAIProxy"
                        else:
                            message = "剪辑代理已缓存，此版本不在自动写入范围内"
                elif task["type"] == "comment_video_preview":
                    payload = task["payload"]
                    await asyncio.to_thread(
                        generate_comment_video, self.settings, self.database, payload["comment_id"],
                        payload["name"], payload["revision"], lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = "评论视频播放预览已生成"
                elif task["type"] == "library_media_proxy":
                    payload = task["payload"]
                    await asyncio.to_thread(
                        generate_library_proxy, self.settings, self.database.get_file(int(payload["file_id"])),
                        payload["source_revision"], lambda: self.database.is_task_cancelled(task_id),
                        quality=payload.get("quality"),
                    )
                    message = "媒体库播放预览已生成"
                elif task["type"] == "generate_proxy":
                    result = await asyncio.to_thread(
                        generate_proxy,
                        self.database,
                        self.settings,
                        int(task["payload"]["version_id"]),
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                        task["payload"].get("source_revision"),
                    )
                    message = f"代理媒体已生成：版本 {result['version_id']}"
                elif task["type"] == "generate_look_preview":
                    result = await asyncio.to_thread(
                        generate_look_preview,
                        self.database,
                        self.settings,
                        int(task["payload"]["version_id"]),
                        int(task["payload"]["lut_file_id"]),
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                        task["payload"].get("source_revision"),
                        task["payload"].get("lut_revision"),
                    )
                    message = f"LUT 预览已生成：{result['look_name']}"
                elif task["type"] == "share_cloud_cache":
                    result = await asyncio.to_thread(
                        self.share_cloud_cache.prepare, int(task["payload"]["share_id"]),
                        lambda value, text: self.database.update_task(task_id, value, text),
                        lambda: self.database.is_task_cancelled(task_id),
                        str(task["payload"].get("revision") or ""),
                        task["payload"].get("repair_version"),
                    )
                    message = f"云缓存已准备 {result['ready']} 个视频"
                    if result["missing"]:
                        message += f"，{result['missing']} 个视频未缓存，请检查原件、空间和分享范围后刷新"
                elif task["type"] == "share_watermark_batch":
                    from app.services.watermark_delivery import plan_batch

                    copies, following = await asyncio.to_thread(plan_batch, self.database, self.settings, task["payload"])
                    # Render each bounded page before scheduling the next. Existing
                    # customer requests for the same recipe join these tasks.
                    for copy in copies:
                        if self.database.is_task_cancelled(task_id):
                            raise InterruptedError
                        await self.submit_unique("share_watermark", copy, priority=4, user_id=task.get("user_id"))
                    if following and not self.database.is_task_cancelled(task_id):
                        await self.submit("share_watermark_batch", following, priority=3, user_id=task.get("user_id"))
                    message = f"已安排 {len(copies)} 个文件水印任务"
                elif task["type"] == "share_watermark":
                    from app.services.share_watermarks import prepare_share_watermark

                    payload = task["payload"]
                    await asyncio.to_thread(
                        prepare_share_watermark, self.database, self.settings,
                        int(payload["share_id"]), int(payload["version_id"]), payload["key"],
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    message = "带水印的分享文件已准备"
                elif task["type"] == "collect_project_inbox":
                    payload = task["payload"]
                    library = self.database.fetchone("SELECT id FROM libraries WHERE path = ?", (str(self.settings.upload_root),))
                    lock = self.scan_locks.setdefault(int(library["id"]) if library else -1, asyncio.Lock())
                    async with lock:
                        result = await asyncio.to_thread(
                            collect_project_inbox,
                            self.database,
                            self.settings,
                            int(payload["project_id"]),
                            payload.get("user_id"),
                            lambda value, text: self.database.update_task(task_id, value, text),
                            lambda: self.database.is_task_cancelled(task_id),
                            eagle_upload=payload.get("eagle_upload"),
                            eagle_version_id=payload.get("eagle_version_id"),
                            source_revision=payload.get("source_revision"),
                            folder_id=payload.get("folder_id"),
                        )
                    index_message = await self._index_file_ids(
                        task_id,
                        result["pending_file_ids"],
                        start_progress=0.4,
                    )
                    message = (
                        f"入库 {result['files']:,} 个文件，解包 {result['packages_extracted']:,} 个素材包，"
                        f"新增 {result['assets_added']:,} 个素材；"
                        f"{index_message}"
                    )
                elif task["type"] == "generate_artifact":
                    artifact_id = int(task["payload"]["artifact_id"])
                    artifact = self.database.fetchone(
                        "SELECT status FROM artifacts WHERE id = ?", (artifact_id,)
                    )
                    if artifact and artifact["status"] == "ready":
                        version = self.database.fetchone(
                            """SELECT version_number FROM artifact_versions
                               WHERE artifact_id = ? ORDER BY version_number DESC LIMIT 1""",
                            (artifact_id,),
                        )
                        message = f"成果版本 V{int((version or {}).get('version_number') or 1)} 已生成"
                    else:
                        self.database.update_task(task_id, 0.1, "正在整理资料并生成成果")
                        try:
                            version = await asyncio.to_thread(
                                self.productivity.generate_artifact_version,
                                artifact_id,
                                str(task["payload"]["prompt"]),
                                [int(value) for value in task["payload"].get("file_ids", [])],
                                int(task["payload"]["user_id"]),
                            )
                        except Exception:
                            self.productivity.fail_artifact(artifact_id)
                            raise
                        message = f"成果版本 V{version['version_number']} 已生成"
                elif task["type"] == "agent_run":
                    run = await asyncio.to_thread(
                        self.productivity.execute_agent_run, int(task["payload"]["run_id"])
                    )
                    message = f"AI 任务 {run['id']} 已执行，共 {len(run['actions'])} 个动作"
                elif task["type"] == "automation_run":
                    result = await asyncio.to_thread(
                        self.productivity.execute_automation_run,
                        int(task["payload"]["automation_run_id"]),
                    )
                    message = f"自动化已完成，关联 AI 任务 {result['agent_run_id']}"
                else:
                    raise ValueError(f"未知任务类型：{task['type']}")
                if self.database.is_task_cancelled(task_id):
                    self.database.mark_task_cancelled(task_id)
                else:
                    if task["type"] in {"index_files", "index_pending", "repair_index", "upgrade_captions"}:
                        self._memory_floor_mb = 0
                        self._memory_probe_used = False
                    self.database.finish_task_with_notification(
                        task_id,
                        int(task["user_id"]) if task.get("user_id") is not None else None,
                        message,
                    )
                    if task['type'] not in {'scan_only','scan_library'}:
                        self.external_notifications.enqueue(f'task:{task_id}:completed','task.completed','处理任务已完成',message)
            except ModelMemoryPressure as exc:
                try:
                    exhausted = (isinstance(exc, arm_photos.DeferredPhotos) and resume
                                 and resume["attempts"] >= 5 and len(exc.files) >= len(ids))
                    await self._pause_for_memory(task_id, queue_priority, exc, can_resume=not exhausted)
                except Exception:
                    # Exceptions inside this handler bypass the worker's outer
                    # exception branches. Never lose the only ARM worker.
                    logger.exception("任务 %s 保存暂停进度失败", task_id)
                    try:
                        current = self.database.get_task(task_id)
                        if current and current["status"] == "running":
                            if current["cancel_requested"]:
                                self.database.mark_task_cancelled(task_id)
                            else:
                                self.database.fail_task_with_notification(
                                    task_id, current.get("user_id"), "未能保存暂停进度，请检查数据库后重试",
                                )
                    except Exception:
                        logger.exception("任务 %s 暂时无法写入状态，服务重启后将恢复未完成的任务", task_id)
            except InterruptedError:
                self.database.mark_task_cancelled(task_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                if task is None or not task_started:
                    logger.exception("任务 %s 启动前数据库不可用，稍后自动重试", task_id)
                    await queue.put((queue_priority, task_id))
                    await asyncio.sleep(0.25)
                else:
                    try:
                        self.external_notifications.enqueue(f'task:{task_id}:failed','task.failed','处理任务失败','请在任务中心查看详情并重试')
                        self.database.fail_task_with_notification(
                            task_id,
                            int(task["user_id"]) if task.get("user_id") is not None else None,
                            error,
                        )
                    except Exception:
                        logger.exception("记录任务 %s 失败状态时数据库不可用", task_id)
            finally:
                if task_started:self.running_workers -= 1
                self.completed_since_prune += 1
                if self.completed_since_prune >= 100:
                    self.completed_since_prune = 0
                    try:
                        await asyncio.to_thread(
                            self.database.prune_tasks,
                            self.settings.task_retention_count,
                            self.settings.task_retention_days,
                        )
                    except Exception:
                        logger.exception("清理历史任务时数据库不可用，稍后继续处理队列")
                queue.task_done()

    @staticmethod
    def _scan_warning(result: dict[str, Any]) -> str:
        errors = result.get("errors") or 0
        return f"，跳过 {errors:,} 个无法读取的项目，已保留旧索引" if errors else ""

    async def _scan_and_index(self, task_id: int, library_id: int) -> str:
        result = await self._scan(task_id, library_id)
        self.database.update_task(task_id, 0.1, f"扫描 {result['scanned']:,} 个文件，开始本地索引")
        message = await self._index_pending(task_id, library_id, start_progress=0.1)
        return f"扫描 {result['scanned']:,} 个文件{self._scan_warning(result)}；{message}"

    async def _restore_file(self, task_id: int, library_id: int, path: str) -> str:
        result = await self._scan(task_id, library_id)
        file = self.database.fetchone("SELECT id FROM files WHERE path = ?", (path,))
        if not file:
            raise FileNotFoundError("恢复后的文件未被媒体库扫描发现")
        self.database.update_task(task_id, 0.15, f"已恢复 {result['changed']:,} 个文件，开始重建索引")
        indexed = await self._index_file_ids(task_id, [int(file["id"])], start_progress=0.15)
        return f"文件已恢复；{indexed}"

    async def _scan_only(self, task_id: int, library_id: int) -> str:
        result = await self._scan(task_id, library_id)
        if result["changed"] or result["removed"]:
            await self._queue_album_refresh()
        return (
            f"扫描 {result['scanned']:,} 个文件，新增或变化 {result['changed']:,}，"
            f"移除 {result['removed']:,}{self._scan_warning(result)}"
        )

    async def _scan(self, task_id: int, library_id: int) -> dict[str, Any]:
        lock = self.scan_locks.setdefault(library_id, asyncio.Lock())
        async with lock:
            library = self.database.get_library(library_id)
            if not library:
                raise ValueError("媒体库不存在")

            def progress(value: float, message: str) -> None:
                self.database.update_task(task_id, value, message)

            result = await asyncio.to_thread(
                scan_library,
                self.database,
                library,
                progress,
                lambda: self.database.is_task_cancelled(task_id),
            )
            if result.get("errors"):
                self.database.execute("UPDATE tasks SET scan_errors=? WHERE id=?", (result["errors"], task_id))
            result["project_imports"] = {}
            for binding in self.database.fetchall(
                "SELECT project_id,library_id,directory FROM project_nas_settings WHERE library_id=? AND directory<>''",
                (library_id,),
            ):
                if Path(binding["directory"]).is_dir():
                    imported, _ = await asyncio.to_thread(
                        self.workspaces.import_nas_files, binding["project_id"], binding,
                        lambda: self.database.is_task_cancelled(task_id),
                    )
                    result["project_imports"][binding["project_id"]] = imported
            automation_run_ids = self.productivity.create_file_arrival_runs(
                self.database.allowed_index_files([int(value) for value in result.get("changed_file_ids", [])])
            )
            for automation_run_id in automation_run_ids:
                await self.submit(
                    "automation_run", {"automation_run_id": automation_run_id}, priority=3
                )
            try:
                await asyncio.to_thread(self.vectors.delete_files, result.get("removed_file_ids", []))
            except Exception as exc:
                logger.warning(
                    "扫描后向量清理失败（%d 个文件）：%s",
                    len(result.get("removed_file_ids", [])),
                    exc,
                )
            return result

    async def _index_pending(
        self,
        task_id: int,
        library_id: int | None,
        start_progress: float = 0.0,
        limit: int | None = None,
        kind: str = "",
        order: str = "balanced",
        enabled_only: bool = False,
    ) -> str:
        file_ids = self.database.pending_file_ids(
            int(library_id) if library_id is not None else None,
            int(limit) if limit is not None else None,
            kind,
            order,
            enabled_only=enabled_only,
        )
        return await self._index_file_ids(task_id, file_ids, start_progress)

    def _manual_changed(self, file: dict[str, Any]) -> bool:
        if file.get("kind") not in {"image", "video", "audio"}:
            return False
        current = self.database.fetchone(
            "SELECT manual_caption,manual_transcript FROM files WHERE id=?", (file["id"],)
        )
        return not current or any(current[k] != file.get(k, "") for k in ("manual_caption", "manual_transcript"))

    async def _index_file_ids(self, task_id: int, file_ids: list[int], start_progress: float = 0.0) -> str:
        file_ids = self.database.allowed_index_files(file_ids)
        total = len(file_ids)
        if not total:
            self.database.update_task(task_id, 1, "没有需要索引的文件")
            return "没有需要索引的文件"
        self.database.update_task(task_id, start_progress, f"准备处理 {total:,} 个文件", 0, total)

        plan = detect_hardware().plan
        max_workers = self.settings.index_workers or plan.index_workers
        max_workers = max(1, min(max_workers, total))
        checkpoint = (arm_photos.enabled() and max_workers == 1
                      and (self.database.get_task(task_id) or {}).get("type") in arm_photos.INDEX_TASKS)
        # A mixed batch can also hit pressure on a document or a manually captioned
        # photo. Preserve these IDs alongside the remaining automatic photos.
        if checkpoint:
            checkpoint = any(self.database.fetchone(
                f"SELECT 1 FROM files WHERE kind='image' AND id IN ({','.join('?' for _ in batch)}) LIMIT 1",
                batch,
            ) for batch in (file_ids[i:i+800] for i in range(0, total, 800)))
        waiting = []
        required_mb = 0
        indexed = 0
        partial = 0
        failed = 0
        skipped = 0
        pressure_lock = threading.Lock()
        low_memory_lock = threading.Lock()
        pressure_notice_at = 0.0
        paused = threading.Event()

        def wait_for_resources(target: int, message: str) -> bool:
            nonlocal pressure_notice_at
            while not paused.is_set() and not self.stopping and not self.database.is_task_cancelled(task_id):
                memory = memory_runtime()
                available = memory["available_bytes"]
                swap_free = max(0, memory["swap_total_bytes"] - memory["swap_used_bytes"])
                memory_ready = not target or not available or available >= target
                swap_ready = (
                    not self.settings.min_free_swap_bytes
                    or not memory["swap_total_bytes"]
                    or swap_free >= self.settings.min_free_swap_bytes
                )
                if memory_ready and swap_ready:
                    return True
                now = time.monotonic()
                with pressure_lock:
                    if now - pressure_notice_at >= 10:
                        pressure_notice_at = now
                        self.database.update_task(
                            task_id,
                            start_progress + (1 - start_progress) * (indexed + partial + failed + skipped) / total,
                            (
                                f"Swap 仅剩 {swap_free / 1024**2:.0f} MB，等待系统释放资源"
                                if not swap_ready
                                else f"可用内存仅 {available / 1024**2:.0f} MB，{message}"
                            ),
                        )
                paused.wait(0.5)
            return False

        def index_one(
            file_id: int, defer: bool, staged: _PendingImage | None,
        ) -> tuple[int, str, str] | _PendingImage:
            with self._file_locks[file_id % len(self._file_locks)]:
                if paused.is_set() or self.stopping or self.database.is_task_cancelled(task_id):
                    return file_id, "cancelled", "cancelled"
                return index_locked(file_id, defer, staged)

        def index_locked(
            file_id: int, defer: bool, staged: _PendingImage | None,
        ) -> tuple[int, str, str] | _PendingImage:
            nonlocal required_mb
            if self.database.ai_excluded(file_id):
                return file_id, "cancelled", "excluded"
            file = self.database.get_file(file_id)
            if not file:
                return file_id, "error", "missing"
            resumable = checkpoint and file["kind"] == "image" and not file.get("manual_caption")
            guard = staged or (_PendingImage(file, {}, []) if checkpoint else None)
            result = {}
            try:
                if staged is not None:
                    if not staged.matches(file):
                        return file_id, "cancelled", "changed"
                    result, chunks = staged.result, staged.chunks
                    embed_index_chunks(result, chunks, self.settings, self.ai)
                elif resumable:
                    result, chunks = index_file(file, self.settings, self.ai, defer_embedding=True,
                                                checkpoint_photo=True, skip_vision_mb=required_mb)
                    if defer and chunks:
                        return _PendingImage(file, result, chunks)
                    embed_index_chunks(result, chunks, self.settings, self.ai)
                elif defer and file["kind"] == "image" and not file.get("manual_caption"):
                    result, chunks = index_file(file, self.settings, self.ai, defer_embedding=True)
                    if chunks:
                        return _PendingImage(file, result, chunks)
                else:
                    result, chunks = index_file(file, self.settings, self.ai)
                if paused.is_set() or self.stopping or self.database.is_task_cancelled(task_id):
                    return file_id, "cancelled", "cancelled"
                if (self._manual_changed(file)
                        or guard is not None and not guard.matches(self.database.get_file(file_id))):
                    return file_id, "cancelled", "changed"
                if self.database.ai_excluded(file_id):
                    return file_id, "cancelled", "excluded"
                stages = result.get("stages") or {}
                incomplete = any(
                    str((stages.get(name) or {}).get("status") or "") in {"error", "missing", "blocked"}
                    for name in ("vision", "transcription", "embedding")
                )
                previous_content = bool(
                    str(file.get("ai_caption") or file.get("extracted_text") or "").strip()
                    and self.database.fetchone(
                        "SELECT 1 AS found FROM content_chunks WHERE file_id = ? LIMIT 1", (file_id,)
                    )
                )
                if incomplete and previous_content:
                    errors = [
                        str((stages.get(name) or {}).get("error") or "")
                        for name in ("vision", "transcription", "embedding")
                    ]
                    error = "；".join(value for value in errors if value) or "新版索引不完整"
                    self.database.fail_file_index(
                        file_id,
                        f"新索引未提交，继续使用旧版：{error}",
                        self.settings.index_retry_max_attempts,
                        self.settings.index_retry_base_seconds,
                    )
                    return file_id, "partial", error
                embedded = any(chunk.get("embedding") for chunk in chunks)
                previous_points = self.vectors.file_points(file_id) if previous_content and embedded else []
                new_ids = self.vectors.stage_file(file, chunks) if embedded else []
                try:
                    if (paused.is_set() or self.stopping or self.database.is_task_cancelled(task_id)
                            or self.database.ai_excluded(file_id) or self._manual_changed(file)
                            or guard is not None and not guard.matches(self.database.get_file(file_id))):
                        raise _IndexSuperseded()
                    final_status = self.database.finish_file_index(
                        file_id,
                        result,
                        chunks,
                        self.settings.index_retry_max_attempts,
                        self.settings.index_retry_base_seconds,
                    )
                except Exception:
                    if previous_points:
                        self.vectors.restore_points(previous_points)
                        previous_ids = {int(point["id"]) for point in previous_points}
                        self.vectors.delete_points([point_id for point_id in new_ids if point_id not in previous_ids])
                    else:
                        self.vectors.delete_points(new_ids)
                    raise
                if embedded:
                    new_id_set = set(new_ids)
                    try:
                        self.vectors.delete_points([
                            int(point["id"]) for point in previous_points if int(point["id"]) not in new_id_set
                        ])
                    except Exception:
                        logger.warning("Failed to remove stale index vectors for file %s", file_id, exc_info=True)
                return file_id, final_status, ""
            except ModelMemoryPressure as exc:
                if checkpoint:
                    if (self.stopping or self.database.is_task_cancelled(task_id)
                            or self.database.ai_excluded(file_id)
                            or not _PendingImage(file, {}, []).matches(self.database.get_file(file_id))):
                        return file_id, "cancelled", "changed"
                    ready = getattr(exc, "photo_result", result)
                    if resumable:
                        arm_photos.checkpoint(self.database, task_id, file, ready)
                    required_mb = max(required_mb, exc.required_mb)
                    waiting.append((file_id, file["size"], file["mtime_ns"], file["inode"],
                                    file["status"], file.get("indexed_at"), file["path"],
                                    arm_photos.edit_signature(file)))
                    return file_id, "waiting", ""
                paused.set()
                raise
            except _IndexSuperseded:
                return file_id, "cancelled", "changed"
            except Exception as exc:
                if paused.is_set() or self._manual_changed(file):
                    return file_id, "cancelled", "changed"
                self.database.fail_file_index(
                    file_id,
                    f"{type(exc).__name__}: {exc}",
                    self.settings.index_retry_max_attempts,
                    self.settings.index_retry_base_seconds,
                )
                return file_id, "error", str(exc)

        def process(
            file_id: int, *, defer: bool = False, staged: _PendingImage | None = None,
        ) -> tuple[int, str, str] | _PendingImage:
            if self.stopping or self.database.is_task_cancelled(task_id):
                return file_id, "cancelled", "cancelled"
            minimum = self.settings.min_available_memory_bytes
            available = memory_runtime()["available_bytes"]
            if minimum and available and available < minimum:
                emergency = max(256 * 1024 * 1024, minimum // 2)
                with low_memory_lock:
                    if not wait_for_resources(emergency, "进入低内存单路模式"):
                        return file_id, "cancelled", "cancelled"
                    return index_one(file_id, defer, staged)
            if not wait_for_resources(minimum, "等待系统释放资源"):
                return file_id, "cancelled", "cancelled"
            return index_one(file_id, defer, staged)

        loop = asyncio.get_running_loop()

        def record(outcome: tuple[int, str, str]) -> None:
            nonlocal indexed, partial, failed, skipped
            _, final_status, _ = outcome
            if final_status == "waiting":
                return
            if final_status == "cancelled":
                if self.stopping or self.database.is_task_cancelled(task_id):
                    return
                skipped += 1
            indexed += int(final_status == "ready")
            partial += int(final_status == "partial")
            failed += int(final_status not in {"ready", "partial", "cancelled"})
            done = indexed + partial + failed + skipped
            if done and (done % 10 == 0 or done == total):
                progress = start_progress + (1 - start_progress) * done / total
                self.database.update_task(
                    task_id, progress,
                    f"已处理 {done:,}/{total:,}，完整 {indexed:,}，部分完成 {partial:,}，失败 {failed:,}"
                    + (f"，跳过 {skipped:,}" if skipped else ""),
                    done, total,
                )

        def run_serial() -> None:
            # On a shared single-worker endpoint, alternate VV EE instead of
            # VE VE. Never wait for a future task or hold multiple decoded images.
            i = 0
            while i < total and not self.stopping and not self.database.is_task_cancelled(task_id):
                file_id = file_ids[i]
                i += 1
                pair = bool(
                    i < total and file_ids[i] != file_id
                    and self.database.fetchone(
                        "SELECT 1 FROM files WHERE id = ? AND kind = 'image' AND manual_caption = ''",
                        (file_ids[i],),
                    )
                    and self._background_resource_state()["mode"] != "blocked"
                )
                first = process(file_id, defer=pair)
                if not isinstance(first, _PendingImage):
                    record(first)
                    continue
                if self._background_resource_state()["mode"] == "blocked":
                    record(process(file_id, staged=first))
                    continue
                second_id = file_ids[i]
                i += 1
                second = process(second_id, defer=True)
                record(process(file_id, staged=first))
                record(process(second_id, staged=second) if isinstance(second, _PendingImage) else second)

        def run_pool() -> tuple[int, int, int]:
            if (total > 1 and max_workers == 1 and self.settings.vision_base_url
                    and self.settings.embedding_base_url == self.settings.vision_base_url
                    and self.settings.vision_model and self.settings.embedding_model):
                run_serial()
                return indexed, partial, failed
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="index") as executor:
                iterator = iter(file_ids)
                pending = set()
                for _ in range(max_workers * 2):
                    try:
                        pending.add(executor.submit(process, next(iterator)))
                    except StopIteration:
                        break
                while pending:
                    if self.database.is_task_cancelled(task_id):
                        for item in pending:
                            item.cancel()
                        break
                    completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in completed:
                        record(future.result())
                        try:
                            pending.add(executor.submit(process, next(iterator)))
                        except StopIteration:
                            pass
            return indexed, partial, failed

        try:
            await loop.run_in_executor(None, run_pool)
            if waiting:
                raise arm_photos.DeferredPhotos(required_mb, waiting)
        except ModelMemoryPressure:
            done = indexed + partial + failed + skipped
            self.database.update_task(
                task_id, start_progress + (1 - start_progress) * done / total,
                "内存不足，已暂停本批", done, total,
            )
            raise
        if indexed:
            await self._queue_album_refresh()
        remaining = int(self.database.pending_summary()["total"])
        return (
            f"本批完整索引 {indexed:,} 个，部分完成 {partial:,}，失败 {failed:,}，"
            + (f"跳过 {skipped:,}，" if skipped else "")
            + f"全库待处理 {remaining:,}，待修复 {self.database.repair_count():,}"
        )

    def _background_resource_state(self, memory: dict[str, int] | None = None) -> dict[str, Any]:
        values = memory or memory_runtime()
        available = int(values.get("available_bytes") or 0)
        swap_total = int(values.get("swap_total_bytes") or 0)
        swap_free = max(0, swap_total - int(values.get("swap_used_bytes") or 0))
        minimum = self.settings.min_available_memory_bytes
        floor = min(minimum, self.settings.background_memory_floor_bytes) if minimum else 0
        swap_ready = not self.settings.min_free_swap_bytes or not swap_total or swap_free >= self.settings.min_free_swap_bytes
        if not swap_ready:
            mode = "blocked"
            reason = f"Swap 仅剩 {swap_free / 1024**2:.0f} MB"
        elif not minimum or not available or available >= minimum:
            mode = "ready"
            reason = "资源充足"
        elif not floor or available >= floor:
            mode = "constrained"
            reason = f"可用内存 {available / 1024**2:.0f} MB，使用受限单批模式"
        else:
            mode = "blocked"
            reason = f"可用内存仅 {available / 1024**2:.0f} MB"
        return {
            "mode": mode,
            "reason": reason,
            "available_memory_bytes": available,
            "free_swap_bytes": swap_free,
            "minimum_memory_bytes": minimum,
            "memory_floor_bytes": floor,
            "minimum_free_swap_bytes": self.settings.min_free_swap_bytes,
        }

    def scheduler_status(self) -> dict[str, Any]:
        return dict(self.scheduler_state)

    def internal_controller_status(self) -> dict[str, Any]:
        """Report this process's live scheduler. No external report is needed for a UPK."""
        policy = self.index_policy()
        snapshot = self.scheduler_status()
        heartbeat = snapshot.get("checked_at")
        age = None
        if heartbeat:
            try:
                age = max(0, round(time.time() - datetime.fromisoformat(heartbeat).timestamp()))
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        running = self.scheduler is not None and not self.scheduler.done() and not self.stopping
        stale = not running or age is None or age > 180
        state = snapshot["state"]
        message = snapshot["reason"]
        if stale:
            state = "error"
            message = "内置调度器心跳超时" if running else "内置调度器已停止"
        elif state == "error":
            message = "内置调度器检查失败，请查看应用日志"
        elif not policy["enabled"]:
            state, message = "manual", "手动模式 · 自动索引已关闭"
        elif state in {"starting", "disabled"}:
            state, message = "starting", "内置调度器正在读取策略"
        else:
            start, end = policy["start_hour"], policy["end_hour"]
            window = "全天" if start == end else f"每日 {start:02d}:00–{end:02d}:00"
            message = f"内置调度器 · {window} · {message}"
        return {"source": "internal", "state": state, "message": message,
                "reported_at": heartbeat, "stale": stale, "age_seconds": age}

    async def _upgrade_captions(self, task_id: int, file_ids: list[int]) -> str:
        file_ids = self.database.allowed_index_files(file_ids)
        total = len(file_ids)
        if not total:
            self.database.update_task(task_id, 1, "没有需要升级的图片")
            return "没有需要升级的图片"
        self.database.update_task(task_id, 0, f"准备无损升级 {total:,} 张图片", 0, total)
        upgraded = 0
        preserved = 0
        consecutive_service_errors = 0
        transient_markers = (
            "503 Service Unavailable", "Connection refused", "Connection reset",
            "Server disconnected", "No address associated", "无法解析模型服务地址",
        )
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        resource = self._background_resource_state()
        max_workers = max(1, min(self.settings.caption_upgrade_workers, total))
        if resource["mode"] == "blocked":
            max_workers = 1
        stage_totals = {"prepare": 0.0, "vision": 0.0, "embedding": 0.0, "commit": 0.0}
        input_bytes = 0

        paused = threading.Event()

        def check_cancelled():
            if paused.is_set() or self.stopping or self.database.is_task_cancelled(task_id):
                raise InterruptedError()

        def retry_stage(callback: Any) -> Any:
            last_error: Exception | None = None
            for attempt, delay in enumerate((0, 5, 15), 1):
                for _ in range(2 * delay):
                    check_cancelled()
                    time.sleep(0.5)
                check_cancelled()
                try:
                    return callback()
                except ModelMemoryPressure:
                    paused.set()
                    raise
                except Exception as exc:
                    last_error = exc
                    text = f"{type(exc).__name__}: {exc}"
                    if not any(marker in text for marker in transient_markers) or attempt == 3:
                        raise
            if last_error:
                raise last_error
            raise RuntimeError("模型阶段未完成")

        def upgrade_one(file_id: int) -> tuple[bool, str, dict[str, float | int]]:
            with self._file_locks[file_id % len(self._file_locks)]:
                return upgrade_locked(file_id)

        def upgrade_locked(file_id: int) -> tuple[bool, str, dict[str, float | int]]:
            metrics: dict[str, float | int] = {
                "prepare": 0.0, "vision": 0.0, "embedding": 0.0, "commit": 0.0, "input_bytes": 0,
            }
            file = self.database.get_file(file_id)
            if not file:
                return False, "文件记录不存在", metrics
            last_error = ""
            try:
                prepare_started = time.monotonic()
                with prepare_caption_upgrade_image(file, self.settings) as prepared_path:
                    metrics["prepare"] = time.monotonic() - prepare_started
                    metrics["input_bytes"] = prepared_path.stat().st_size
                    vision_started = time.monotonic()
                    caption, metadata, chunks = retry_stage(
                        lambda: caption_upgrade_content(file, self.ai, prepared_path)
                    )
                    metrics["vision"] = time.monotonic() - vision_started
                embedding_started = time.monotonic()
                retry_stage(lambda: embed_caption_upgrade(chunks, self.ai))
                metrics["embedding"] = time.monotonic() - embedding_started
                check_cancelled()
                if self._manual_changed(file) or self.database.ai_excluded(file_id):
                    return False, "素材已更新", metrics
                commit_started = time.monotonic()
                previous_points = self.vectors.file_points(file_id)
                previous_ids = [int(point["id"]) for point in previous_points]
                new_ids = self.vectors.stage_file(file, chunks)
                try:
                    check_cancelled()
                    if self._manual_changed(file) or self.database.ai_excluded(file_id):
                        raise _IndexSuperseded()
                    self.database.apply_caption_upgrade(file_id, caption, metadata, chunks)
                except Exception:
                    if previous_points:
                        self.vectors.restore_points(previous_points)
                        previous_id_set = set(previous_ids)
                        self.vectors.delete_points([
                            point_id for point_id in new_ids if point_id not in previous_id_set
                        ])
                    else:
                        self.vectors.delete_points(new_ids)
                    raise
                stale_ids = [point_id for point_id in previous_ids if point_id not in set(new_ids)]
                try:
                    self.vectors.delete_points(stale_ids)
                except Exception:
                    logger.warning("Failed to remove stale caption vectors for file %s", file_id, exc_info=True)
                metrics["commit"] = time.monotonic() - commit_started
                return True, "", metrics
            except ModelMemoryPressure:
                paused.set()
                raise
            except (_IndexSuperseded, InterruptedError):
                return False, "处理已暂停或素材已更新", metrics
            except Exception as exc:
                if paused.is_set() or self._manual_changed(file):
                    return False, "处理已暂停或素材已更新", metrics
                last_error = f"{type(exc).__name__}: {exc}"
            self.database.record_caption_upgrade_failure(
                file_id,
                last_error,
                self.settings.index_retry_max_attempts,
                self.settings.index_retry_base_seconds,
            )
            return False, last_error, metrics

        def run_pool() -> int:
            nonlocal upgraded, preserved, consecutive_service_errors, input_bytes
            processed = 0
            abort = False
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="caption-upgrade") as executor:
                iterator = iter(file_ids)
                pending = set()
                for _ in range(max_workers):
                    try:
                        pending.add(executor.submit(upgrade_one, next(iterator)))
                    except StopIteration:
                        break
                while pending:
                    if self.stopping or self.database.is_task_cancelled(task_id):
                        abort = True
                    completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in completed:
                        ok, error, metrics = future.result()
                        processed += 1
                        input_bytes += int(metrics["input_bytes"])
                        for name in stage_totals:
                            stage_totals[name] += float(metrics[name])
                        if ok:
                            upgraded += 1
                            consecutive_service_errors = 0
                        else:
                            preserved += 1
                            if any(marker in error for marker in transient_markers):
                                consecutive_service_errors += 1
                            else:
                                consecutive_service_errors = 0
                        self.database.update_task(
                            task_id,
                            processed / total,
                            f"已处理 {processed:,}/{total:,}，升级 {upgraded:,}，保留旧版 {preserved:,}",
                            processed,
                            total,
                        )
                        abort = abort or paused.is_set() or consecutive_service_errors >= 3
                        if not abort:
                            try:
                                pending.add(executor.submit(upgrade_one, next(iterator)))
                            except StopIteration:
                                pass
            return processed

        processed = await loop.run_in_executor(None, run_pool)
        elapsed = max(0.001, time.monotonic() - started)
        rate = upgraded / elapsed * 3600 if upgraded else 0.0
        runtime = {
            "processed": processed,
            "upgraded": upgraded,
            "preserved": preserved,
            "elapsed_seconds": round(elapsed, 3),
            "images_per_hour": round(rate, 2),
            "workers": max_workers,
            "input_bytes": input_bytes,
            "average_stage_seconds": {
                name: round(value / processed, 3) if processed else 0.0
                for name, value in stage_totals.items()
            },
            "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.database.set_setting("caption_upgrade_runtime", runtime)
        if consecutive_service_errors >= 3:
            raise RuntimeError("视觉服务连续不可用，已停止本批；旧描述和旧向量均已保留")
        return (
            f"无损升级 {upgraded:,} 张，保留旧版等待重试 {preserved:,} 张，"
            f"吞吐 {rate:.1f} 张/小时"
        )

    async def _queue_album_refresh(self) -> None:
        # 相册分析是全库重算，每批索引完成都刷代价太高：距上次排队不足
        # album_refresh_interval_seconds 且任务队列未排空时跳过（submit_unique 本身已保证
        # 队列中已有刷新任务时不重复排队）；队列排空后允许立即补刷，保证相册最终仍会更新。
        now = time.monotonic()
        if (
            now - self._last_album_refresh_at < self.settings.album_refresh_interval_seconds
            and not self.queue.empty()
        ):
            return
        _, places_existed = await self.submit_unique("analyze_places", {"source": "automatic"}, priority=0)
        _, events_existed = await self.submit_unique("analyze_events", {"source": "automatic"}, priority=0)
        if not (places_existed and events_existed):
            self._last_album_refresh_at = now

    def index_policy(self) -> dict[str, Any]:
        defaults = {
            "enabled": self.settings.auto_index_enabled,
            "start_hour": self.settings.auto_index_start_hour,
            "end_hour": self.settings.auto_index_end_hour,
            "batch_size": self.settings.auto_index_batch_size,
            "library_id": None,
            "kind": "",
            "order": "balanced",
        }
        saved = self.database.get_setting("index_policy", {})
        if isinstance(saved, dict):
            defaults.update(saved)
        return defaults

    def set_index_policy(self, policy: dict[str, Any]) -> dict[str, Any]:
        normalized = {
            "enabled": bool(policy.get("enabled")),
            "start_hour": max(0, min(23, int(policy.get("start_hour", 0)))),
            "end_hour": max(0, min(23, int(policy.get("end_hour", 7)))),
            "batch_size": max(1, min(10000, int(policy.get("batch_size", self.settings.index_batch_size)))),
            "library_id": int(policy["library_id"]) if policy.get("library_id") is not None else None,
            "kind": str(policy.get("kind") or ""),
            "order": str(policy.get("order") or "balanced"),
        }
        self.database.set_setting("index_policy", normalized)
        # The policy endpoint runs in a FastAPI thread. Only the scheduler's
        # own event loop may wake its pending asyncio.Event waiter.
        if self.settings.internal_index_controller and not self.stopping and self.scheduler and not self.scheduler.done():
            self.scheduler.get_loop().call_soon_threadsafe(self.index_policy_changed.set)
        return normalized

    SCHEDULED_INDEX_TYPES = ("index_pending", "repair_index", "upgrade_captions", "project_colors")

    def _batch_allowed(self, task: dict[str, Any], policy: dict[str, Any], hour: int) -> bool:
        payload = task["payload"]
        return bool(
            policy["enabled"] and self._within_window(hour, policy["start_hour"], policy["end_hour"])
            and payload.get("library_id") == policy["library_id"]
            and payload.get("kind", "") == policy["kind"]
            and (task["type"] != "index_pending" or payload.get("order", "balanced") == policy["order"])
            and (payload.get("limit") or 0) <= policy["batch_size"]
        )

    def _stop_outdated_batches(self, policy: dict[str, Any], hour: int) -> None:
        # Use the normal cancellation checkpoints. Pending files remain eligible
        # next window; never interrupt an explicitly submitted manual batch.
        for kind in self.SCHEDULED_INDEX_TYPES:
            for task in self.database.active_tasks(kind):
                if task["payload"].get("source") == "schedule" and not self._batch_allowed(task, policy, hour):
                    self.database.cancel_task(task["id"])

    @staticmethod
    def _within_window(hour: int, start: int, end: int) -> bool:
        if start == end:
            return True
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end

    def maintenance_status(self) -> dict[str, Any]:
        return dict(self.maintenance_state)

    def backup_schedule(self) -> BackupSchedule:
        return BackupSchedule.model_validate(self.database.get_setting('backup_schedule', {}))

    def backup_schedule_status(self):
        plan = self.backup_schedule()
        upcoming = plan.next_after(datetime.now(timezone.utc))
        return {'plan': plan.model_dump(), 'next_at': upcoming.isoformat() if upcoming else None,
                'installation_enabled': self.settings.automatic_backup_enabled,
                'installation_interval_hours': self.settings.automatic_backup_interval_hours,
                'last_run': self.database.get_setting('backup_schedule_last_run', {}),
                'error': self.maintenance_state.get('backup_error', '')}

    def _due_backups(self, slot):
        interval = self.settings.automatic_backup_interval_hours * 3600
        points = database_points(self.settings.data_dir / 'backups')
        bundles = self.recovery.list() if self.settings.multimodal_enabled else []
        if slot is None:
            db_due = not points or time.time() - points[0]['mtime'] >= interval
            media_due = not bundles or bundles[0]['age_seconds'] >= interval
        else:
            key = slot.isoformat()
            done = self.database.get_setting('backup_schedule_last_run', {})
            def covered(kind, items):
                if done.get(kind, {}).get('slot') == key:
                    return True
                # An already-published snapshot also covers a process exit before progress was recorded.
                return any(slot.timestamp() <= p['mtime'] < slot.timestamp() + 60 for p in items)
            db_due = not covered('database', points)
            media_due = not covered('recovery', bundles)
        return db_due, self.settings.multimodal_enabled and media_due

    def _record_backup(self, kind, point, slot):
        done = self.database.get_setting('backup_schedule_last_run', {})
        done[kind] = {'name': point['name'], 'slot': slot.isoformat() if slot else None,
                      'created_at': utc_now()}
        self.database.set_setting('backup_schedule_last_run', done)
        self.maintenance_state['last_backup' if kind == 'database' else 'last_recovery'] = point['name']

    async def _run_automatic_backup(self, plan):
        if plan.mode == 'off' or plan.mode == 'installation' and not self.settings.automatic_backup_enabled:
            return
        slot = plan.slot_at(datetime.now(timezone.utc))
        if plan.mode == 'calendar' and slot is None:
            return
        if not any(await asyncio.to_thread(self._due_backups, slot)):
            return
        async with self.quiesce():
            if self.backup_schedule() != plan:
                return
            if slot:
                ready = datetime.now(timezone.utc).astimezone(slot.tzinfo)
                if (ready.date() != slot.date() or ready.fold or
                        plan.repeat_minutes and ready.strftime('%H:%M') > plan.end):
                    return
            db_due, media_due = await asyncio.to_thread(self._due_backups, slot)
            if db_due:
                point = await asyncio.to_thread(create_database_backup, self.database, self.settings)
                self._record_backup('database', point, slot)
                self.database.audit('backup.automatic', 'system', target_type='backup',
                                    target_id=point['name'], detail={'bytes': point['bytes']})
            if media_due:
                result = await asyncio.to_thread(self.recovery.create)
                self._record_backup('recovery', result, slot)
                self.external_notifications.enqueue('backup:'+result['name'], 'backup.completed',
                    '完整索引备份已完成', '元数据及双索引恢复包已校验')
            self.maintenance_state['backup_error'] = ''

    async def _backup_loop(self):
        plan = self.backup_schedule()
        delay = 0 if plan.mode == 'calendar' else 60
        while not self.stopping:
            if delay:
                try:
                    await asyncio.wait_for(self.backup_changed.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            self.backup_changed.clear()
            try:
                plan = self.backup_schedule()
                await self._run_automatic_backup(plan)
                delay = 3600
                if plan.mode == 'calendar':
                    now = datetime.now(timezone.utc)
                    upcoming = plan.next_after(now)
                    if upcoming:
                        # Sleep until a due time or a settings change; recheck the wall clock at least hourly.
                        delay = min(delay, max(0.05, upcoming.timestamp() - now.timestamp() + 0.05))
            except Exception as exc:
                self.maintenance_state['backup_error'] = f'{type(exc).__name__}: {exc}'[:1000]
                logger.exception('Automatic backup failed')
                delay = 15 if plan.mode == 'calendar' else 3600

    async def _maintenance_loop(self) -> None:
        await asyncio.sleep(60)
        while not self.stopping:
            await asyncio.to_thread(self.runtime_history.record)
            try:
                pruned = await asyncio.to_thread(
                    self.database.prune_tasks,
                    self.settings.task_retention_count,
                    self.settings.task_retention_days,
                )
                self.maintenance_state["last_pruned"] = pruned
                if self.settings.multimodal_enabled:
                    mm=self.recovery.multimodal.status()
                    if mm.get('total_media') and not mm.get('pending_files'):
                        self.external_notifications.enqueue('mm:complete:'+str(mm['total_media']),'index.completed','素材语义索引已完成',f"已处理 {mm['indexed_files']} 个媒体文件")
                    if mm.get('terminal_errors'):
                        self.external_notifications.enqueue('mm:errors:'+str(mm['terminal_errors']),'index.failed','素材索引需要人工检查',f"{mm['terminal_errors']} 个素材已停止无效重试")
                await asyncio.to_thread(self.external_notifications.flush)
                await asyncio.to_thread(self.share_cloud_cache.purge)
                self.maintenance_state["last_run_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                self.maintenance_state["last_error"] = ""
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.maintenance_state["last_error"] = f"{type(exc).__name__}: {exc}"[:1000]
                logger.exception("Maintenance scheduler failed")
            await asyncio.sleep(3600)

    async def _auto_index_once(self, now: datetime | None = None) -> dict[str, Any]:
        checked = now or datetime.now()
        checked_at = checked.astimezone().isoformat(timespec="seconds")
        policy = self.index_policy()
        internal = self.settings.internal_index_controller
        scope = {"library_id": policy["library_id"], "kind": policy["kind"]}
        in_window = self._within_window(checked.hour, policy["start_hour"], policy["end_hour"])
        if internal:
            self._stop_outdated_batches(policy, checked.hour)
            # Outside the allowed window avoid a whole-library scan. None
            # distinguishes an unsampled queue from a verified zero count.
            pending_count = repair_count = caption_count = None
        else:
            repair_count = self.database.repair_count()
            pending_count = int(self.database.pending_summary()["total"])
            caption_count = self.database.caption_upgrade_count()
        for automation_run_id in self.productivity.create_due_schedule_runs():
            await self.submit("automation_run", {"automation_run_id": automation_run_id}, priority=2)
        resource = self._background_resource_state()

        def update(state: str, reason: str, **extra: Any) -> dict[str, Any]:
            self.scheduler_state.update({
                "state": state,
                "reason": reason,
                "resource_mode": resource["mode"],
                "checked_at": checked_at,
                "pending": pending_count,
                "repairable": repair_count,
                "caption_pending": caption_count,
                "resources": resource,
                **extra,
            })
            return self.scheduler_status()

        if not policy["enabled"]:
            return update("disabled", "自动深度处理未启用")
        if not in_window:
            return update("scheduled", "等待指定处理时段")
        if self.quiescing or self.database.active_task_count() > 0:
            return update("busy", "已有后台任务运行")
        if internal:
            pending_count, repair_count, caption_count = await asyncio.to_thread(
                self.database.scheduled_index_counts, **scope
            )
            if self.stopping or self.quiescing or self.index_policy_changed.is_set() or self.database.active_task_count():
                return update("busy", "等待后台任务或策略更新")
        if not (pending_count or repair_count or caption_count):
            if resource["mode"] == "ready":
                project = project_colors.scheduled_project(self.database, **scope, enabled_only=internal)
                if project:
                    task_id, _ = await self.submit_unique("project_colors", {
                        **project, **scope, "limit": policy["batch_size"],
                        **({"source": "schedule"} if internal else {}),
                    }, priority=1)
                    return update("submitted", "正在补充项目素材颜色", last_task_id=task_id)
            return update("idle", "没有待处理项目")

        if self._memory_floor_mb:
            if self._memory_probe_used:
                return update("waiting_resources", "模型仍缺少内存，请在内存恢复后从任务中心重试")
            if time.monotonic() < self._memory_retry_at or resource["available_memory_bytes"] < self._memory_floor_mb << 20:
                return update("waiting_resources", f"模型等待至少 {self._memory_floor_mb} MiB 可用内存")

        if repair_count or pending_count:
            if resource["mode"] != "ready":
                return update("waiting_resources", resource["reason"])
            if repair_count:
                task_id, _ = await self.submit_unique(
                    "repair_index",
                    {"limit": min(50, policy["batch_size"]), "source": "schedule",
                     **(scope if internal else {})},
                    priority=2,
                )
            else:
                task_id, _ = await self.submit_unique(
                    "index_pending",
                    {
                        "limit": policy["batch_size"],
                        "library_id": policy["library_id"],
                        "kind": policy["kind"],
                        "order": policy["order"],
                        "source": "schedule",
                    },
                    priority=1,
                )
        else:
            if resource["mode"] == "blocked":
                return update("waiting_resources", resource["reason"])
            limit = min(50 if resource["mode"] == "ready" else 25, policy["batch_size"])
            task_id, _ = await self.submit_unique(
                "upgrade_captions",
                {"limit": limit, "source": "schedule", "resource_mode": resource["mode"],
                 **(scope if internal else {})},
                priority=1,
            )
        if self._memory_floor_mb:
            self._memory_probe_used = True
        submitted_at = datetime.now().astimezone().isoformat(timespec="seconds")
        return update(
            "submitted",
            "已提交受限探测批次" if resource["mode"] == "constrained" else "已提交后台处理批次",
            last_submitted_at=submitted_at,
            last_task_id=task_id,
        )

    async def _auto_index_loop(self) -> None:
        internal = self.settings.internal_index_controller
        delay = 15.0
        if internal:
            # The UPK starts in manual mode unless an owner saved an opt-in.
            # Report the actual loop startup even during the initial grace period.
            self.scheduler_state["checked_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            try:
                if not self.index_policy()["enabled"]:
                    delay = 0
            except sqlite3.Error:
                # Retry inside the loop and report persistent database errors.
                delay = 0
        while not self.stopping:
            if delay:
                try:
                    await asyncio.wait_for(self.index_policy_changed.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            self.index_policy_changed.clear()
            try:
                await self._auto_index_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.scheduler_state.update({
                    "state": "error",
                    "reason": f"{type(exc).__name__}: {exc}"[:500],
                    "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                })
                logger.exception("Automatic index scheduler failed")
            delay = 60.0
            if internal:
                # Sample at each hour boundary so running automatic batches can
                # stop at their next checkpoint when the window closes.
                now = datetime.now()
                delay = min(delay, (60 - now.minute) * 60 - now.second - now.microsecond / 1e6 + 0.05)
