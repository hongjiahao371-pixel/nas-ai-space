"""Prepare file watermarks in small batches and report the current delivery scope."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

from app.config import Settings
from app.database import Database
from app.services.share_watermarks import active_watermark_share, watermark_ready, watermark_request
from app.services.workspaces import WorkspaceService, shared_versions


BATCH_SIZE = 24


def delivery_page(workspaces: WorkspaceService, settings: Settings, share: dict, offset: int, limit: int):
    """Read only the version fields needed for delivery, without loading comments or metadata."""
    page = workspaces.list_assets(
        share["project_id"], **workspaces.share_asset_filters(share), limit=limit, offset=offset, sort="name",
    )
    assets = {item["id"]: {**item, "versions": []} for item in page["items"]}
    if not assets:
        return {}, None
    rows = workspaces.database.fetchall(
        f"""SELECT av.id, av.asset_id, av.version_number, av.kind, av.proxy_path, av.file_id, f.path, f.status, f.size, f.mtime_ns
            FROM asset_versions av LEFT JOIN files f ON f.id=av.file_id
            WHERE av.archived_at IS NULL AND av.asset_id IN ({','.join('?' for _ in assets)})
            ORDER BY av.asset_id, COALESCE(av.sort_order,av.version_number) DESC,av.version_number DESC""",
        list(assets),
    )
    for row in rows:
        assets[row["asset_id"]]["versions"].append(row)
    next_offset = offset + len(assets)
    return assets, next_offset if next_offset < page["total"] else None


def _page(workspaces, settings, share, offset, limit):
    assets, next_offset = delivery_page(workspaces, settings, share, offset, limit)
    return _entries(workspaces, settings, share, assets), next_offset


def _entries(workspaces: WorkspaceService, settings: Settings, share: dict, assets: dict) -> Iterator[dict]:
    logo = workspaces.share_logo(share["id"]) if share["options"].get("watermark_logo") else ""
    for asset in assets.values():
        for version in shared_versions(asset, share):
            copy, key = None, ""
            if version["path"]:
                copy, key = watermark_request(workspaces.database, settings, share, version,
                                              Path(version["path"]), logo)
            yield {"asset_id": asset["id"], "title": asset["title"], "version_id": version["id"],
                   "version_number": version["version_number"], "ready": watermark_ready(copy), "key": key}


def plan_batch(database: Database, settings: Settings, payload: dict) -> tuple[list[dict], dict | None]:
    """Bound the queue even if a single asset has hundreds of historic versions."""
    workspaces = WorkspaceService(database)
    share_id = payload["share_id"]
    share = workspaces.share(share_id, with_options=True)
    if not share:
        return [], None
    if not active_watermark_share(share):
        return [], None
    offset = payload.get("offset", 0)
    entries, next_offset = _page(workspaces, settings, share, offset, BATCH_SIZE)
    pending = []
    for index, entry in enumerate(entries):
        if index < payload.get("skip", 0) or entry["ready"] or not entry["key"]:
            continue
        if len(pending) == BATCH_SIZE:
            return pending, {"share_id": share_id, "offset": offset, "skip": index}
        pending.append({"share_id": share_id, "version_id": entry["version_id"], "key": entry["key"]})
    return pending, {"share_id": share_id, "offset": next_offset} if next_offset is not None else None


def watermark_progress(database: Database, settings: Settings, share: dict) -> dict:
    workspaces = WorkspaceService(database)
    tasks = database.fetchall(
        """SELECT id,type,status,json_extract(payload_json,'$.version_id') AS version_id,
                  json_extract(payload_json,'$.key') AS recipe
           FROM tasks WHERE type IN ('share_watermark','share_watermark_batch')
             AND json_extract(payload_json,'$.share_id')=? ORDER BY id DESC""",
        (share["id"],),
    )
    active = next((t for t in tasks if t["status"] in {"pending", "running"}), None)
    statuses = {}
    for task in tasks:
        if task["type"] == "share_watermark":
            statuses.setdefault((task["version_id"], task["recipe"]), task["status"])
    report = {"total": 0, "ready": 0, "failed": 0, "unavailable": 0, "pending": 0,
              "active": bool(active), "task_id": (active or (tasks[0] if tasks else {})).get("id"),
              "failures": []}
    offset = 0
    while offset is not None:
        entries, offset = _page(workspaces, settings, share, offset, 200)
        for item in entries:
            report["total"] += 1
            key = item.pop("key")
            if item.pop("ready"):
                report["ready"] += 1
            elif not key:
                report["unavailable"] += 1
                if len(report["failures"]) < 10:
                    report["failures"].append({**item, "reason": "原文件离线或格式不支持文件水印"})
            elif statuses.get((item["version_id"], key)) in {"error", "failed", "cancelled"}:
                report["failed"] += 1
                if len(report["failures"]) < 10:
                    report["failures"].append({**item, "reason": "生成失败或已取消，请检查原件和可用空间后重试"})
            else:
                report["pending"] += 1
    return report
