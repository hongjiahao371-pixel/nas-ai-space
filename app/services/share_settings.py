"""Manager-only delivery inspection and deliberately narrow edits for an existing link."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

from app.database import Database, utc_now
from app.services.share_cloud_cache import cache_limits
from app.services.workspaces import WorkspaceService, _share_token_digest, share_expires_in_ms, share_folder_paths, share_is_active


def stamp_digest(image: str) -> str:
    return hashlib.sha256(image.encode()).hexdigest() if image else ""


class VisitorPermissions(BaseModel, extra="forbid"):
    can_comment: StrictBool
    can_download: StrictBool
    visible_fields: list[Literal["description", "status", "rating", "tags", "metadata"]] = Field(max_length=5)
    editable_fields: list[Literal["description", "status", "rating"]] = Field(max_length=3)


class ShareSettingsPatch(BaseModel, extra="forbid"):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    layout: Literal["list", "grid"] | None = None
    sort: Literal["updated", "name"] | None = None
    permissions: VisitorPermissions | None = None
    file_watermark: StrictBool | None = None
    confirm_unprotected: StrictBool | None = None
    watermark_scale: int | None = Field(default=None, ge=12, le=70, strict=True)
    watermark_resolution: Literal["auto", "480p", "720p", "1080p"] | None = None
    watermark_graphic: Literal["brand", "none", "workspace"] | None = None
    stamp_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    watermark_text: str | None = Field(default=None, max_length=100)
    watermark_position: Literal["auto", "tl", "tc", "tr", "cl", "cc", "cr", "bl", "bc", "br"] | None = None


class ShareRemoval(BaseModel, extra="forbid"):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: StrictBool


class ShareVerification(BaseModel, extra="forbid"):
    token: str = Field(min_length=1, max_length=160)
    share_origin: str = Field(min_length=1, max_length=512)


def _snapshot(conn: sqlite3.Connection, project_id: int, share_id: int, revision: str | None = None) -> dict:
    row = conn.execute(
        """SELECT s.id, s.project_id, s.asset_id, s.token_hash, s.name, s.enabled, s.expires_at,
                  s.can_view_versions, s.can_download, s.can_comment, s.watermark_text,
                  s.access_code_hash<>'' AS access_code_required, so.options_json
           FROM share_links s LEFT JOIN share_options so ON so.share_id=s.id
           WHERE s.id=? AND s.project_id=?""", (share_id, project_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "分享不存在")
    # Include the identity of the link, never last_access_at. Even a restored
    # database with a reused ID cannot accept a different link's old form.
    current = hashlib.sha256(json.dumps(list(row), ensure_ascii=False).encode()).hexdigest()
    if revision is not None and not hmac.compare_digest(revision, current):
        raise HTTPException(409, "分享设置已变化，请刷新后重新确认")
    share = dict(row)
    del share["token_hash"]
    share["revision"] = current
    share["options"] = json.loads(share.pop("options_json") or "{}")
    return share


def verify_share_link(db: Database, project_id: int, share_id: int, token: object) -> None:
    # Do not go through share_by_token: verification is not a visitor access.
    row = db.fetchone(
        "SELECT enabled,expires_at,token_hash FROM share_links WHERE id=? AND project_id=?", (share_id, project_id),
    )
    if not share_is_active(row):
        raise HTTPException(409, "链接已关闭或已过期")
    if not isinstance(token, str) or not 1 <= len(token) <= 160 or not token.isascii() or not hmac.compare_digest(
        row["token_hash"], _share_token_digest(token),
    ):
        raise HTTPException(400, "所填链接与这条分享不匹配")


def _scope(conn: sqlite3.Connection, share: dict) -> tuple[str, str]:
    project = share["project_id"]
    if share["asset_id"] is not None:
        row = conn.execute("SELECT title FROM assets WHERE project_id=? AND id=?", (project, share["asset_id"])).fetchone()
        return "asset", "单个素材 · " + (row["title"] if row else "已移除")
    options = share["options"]
    scope = options.get("scope", "project")
    selected = len(set(options.get("asset_ids", [])))
    if scope == "selection":
        return scope, f"指定素材 · 已选 {selected} 项"
    if scope == "smart":
        row = conn.execute("SELECT name FROM project_smart_folders WHERE project_id=? AND id=?",
                           (project, options["smart_folder_id"])).fetchone()
        return scope, "智能文件夹 · " + (row["name"] if row else "已移除")
    if scope in ("folder", "folders"):
        paths = share_folder_paths({r["id"]: r for r in conn.execute(
            "SELECT id,parent_id,name FROM project_folders WHERE project_id=?", (project,),
        )})

        roots = [options["folder_id"]] if scope == "folder" else options["folder_ids"]
        label = "文件夹及子目录 · " + "、".join(
            paths.get(fid) or "文件夹已移除或不可用" for fid in dict.fromkeys(roots)
        )
        if selected:
            label += f" · 另选 {selected} 项素材"
        return scope, label
    return (scope, "整个项目") if scope == "project" else ("unknown", "分享范围不可用")


def share_settings(workspaces: WorkspaceService, project_id: int, share_id: int) -> dict:
    with workspaces.database.connect() as conn:
        conn.execute("BEGIN")
        share = _snapshot(conn, project_id, share_id)
        scope, label = _scope(conn, share)
        options = share["options"]
        pinned = options.get("version_id")
        version = conn.execute(
            """SELECT v.version_number FROM asset_versions v JOIN assets a ON a.id=v.asset_id
               WHERE a.project_id=? AND v.asset_id=? AND v.id=?""",
            (project_id, share["asset_id"], pinned),
        ).fetchone() if pinned is not None else None
    count = workspaces.list_assets(project_id, **workspaces.share_asset_filters(share), limit=1)["total"]
    remaining = share_expires_in_ms(share["expires_at"])
    return {
        "id": share_id, "project_id": project_id, "name": share["name"], "revision": share["revision"],
        "enabled": bool(share["enabled"]), "active": share["enabled"] == 1 and remaining != 0,
        "expired": remaining == 0, "expires_at": share["expires_at"], "expires_in_ms": remaining,
        "scope": scope, "scope_label": label, "asset_count": count,
        "version_id": pinned, "version_number": version["version_number"] if version else None,
        "can_view_versions": bool(share["can_view_versions"]), "can_download": bool(share["can_download"]),
        "can_comment": bool(share["can_comment"]), "access_code_required": bool(share["access_code_required"]),
        "visible_fields": options.get("visible_fields", ["description", "rating", "status", "metadata"]),
        "editable_fields": options.get("editable_fields", []), "layout": options.get("layout", "list"),
        "sort": options.get("sort", "updated"), "file_watermark": bool(options.get("file_watermark")),
        "watermark_text": share["watermark_text"], "watermark_position": options.get("watermark_position", "auto"),
        "watermark_scale": options.get("watermark_scale", 55),
        "stamp_digest": stamp_digest(options.get("stamp_image", "")),
        "has_brand_logo": bool(workspaces.share_logo(share_id)),
        "watermark_resolution": options.get("watermark_resolution", "auto"),
        "watermark_logo": bool(options.get("watermark_logo")), "cloud_quality": options.get("cloud_quality", ""),
    }


def _unlink_cache(conn: sqlite3.Connection, share_id: int) -> None:
    # Keep the objects for other shares and for the existing retention policy.
    conn.execute("DELETE FROM cloud_cache_links WHERE share_id=?", (share_id,))
    conn.execute("UPDATE share_video_cache SET expires_at=? WHERE share_id=?", (utc_now(), share_id))


def _stamp_changes(conn, share, fields):
    """Resolve an explicit manager edit against one frozen link and its workspace image."""
    old = share["options"]
    protected = bool(old.get("file_watermark"))
    enabled = fields.get("file_watermark", protected)
    if protected and not enabled:
        if not fields.get("confirm_unprotected") or set(fields) - {"file_watermark", "confirm_unprotected"}:
            raise HTTPException(422, "请单独确认停止保护，访客将能看到未加印的预览")
        return {"file_watermark": False, "watermark_text": "", "watermark_position": "auto",
                "watermark_scale": 55, "watermark_resolution": "auto", "watermark_logo": False, "stamp_image": ""}
    if "confirm_unprotected" in fields:
        raise HTTPException(422, "请核对水印选项")
    content = {
        "file_watermark": protected, "watermark_text": share["watermark_text"],
        "watermark_position": old.get("watermark_position", "auto"),
        "watermark_scale": old.get("watermark_scale", 55), "watermark_resolution": old.get("watermark_resolution", "auto"),
        "watermark_logo": bool(old.get("watermark_logo")), "stamp_image": old.get("stamp_image", ""),
    }
    updated = {key: fields.get(key, value) for key, value in content.items()}
    updated["watermark_text"] = updated["watermark_text"].strip()
    graphic = fields.get("watermark_graphic")
    if ("stamp_digest" in fields) != (graphic == "workspace"):
        raise HTTPException(422, "请确认工作台水印图")
    if graphic:
        updated.update(watermark_logo=graphic == "brand", stamp_image="")
        if graphic == "workspace":
            row = conn.execute("SELECT value_json FROM app_settings WHERE key='workspace_branding'").fetchone()
            image = json.loads(row[0]).get("stamp_image", "") if row else ""
            if stamp_digest(image) != fields["stamp_digest"]:
                raise HTTPException(409, "工作台水印图已变化，请刷新后重新确认")
            updated["stamp_image"] = image
    if updated == content:
        return None
    if not enabled:
        raise HTTPException(409, "修改前请启用文件水印")
    if updated["watermark_logo"] and not conn.execute(
        "SELECT 1 FROM share_logos WHERE share_id=? AND image<>''", (share["id"],),
    ).fetchone():
        raise HTTPException(422, "该链接没有品牌标识")
    if not (updated["watermark_text"] or updated["stamp_image"] or updated["watermark_logo"]):
        raise HTTPException(422, "请保留水印文字或水印图")
    if old.get("cloud_quality") == "720p" and updated["watermark_resolution"] == "480p":
        raise HTTPException(409, "请先把此链接的云缓存降至 480p 或关闭")
    return updated


def change_share_settings(workspaces: WorkspaceService, project_id: int, share_id: int,
                          payload: ShareSettingsPatch, cloud_configured: bool) -> tuple[bool, str]:
    fields = payload.model_dump(exclude_unset=True, exclude={"revision"})
    if not fields or None in fields.values():
        raise HTTPException(422, "请提供有效的分享设置")
    with workspaces.database.transaction() as conn:
        share = _snapshot(conn, project_id, share_id, payload.revision)
        options = share["options"]
        name = fields.get("name", share["name"]).strip()
        if not name:
            raise HTTPException(422, "请填写分享名称")
        style = _stamp_changes(conn, share, fields)
        changing = style is not None
        text = share["watermark_text"]
        cloud_revision = ""
        if changing:
            if not share_is_active(share):
                raise HTTPException(409, "只能调整生效中链接的文件水印")
            if conn.execute(
                """SELECT 1 FROM tasks WHERE status IN ('pending','running')
                   AND type IN ('share_cloud_cache','share_watermark_batch','share_watermark')
                   AND json_valid(payload_json) AND json_extract(payload_json,'$.share_id')=? LIMIT 1""", (share_id,),
            ).fetchone():
                raise HTTPException(409, "水印或云缓存正在处理，请完成后再调整水印")
            if options.get("cloud_quality"):
                if not cloud_configured or not 0 < workspaces.list_assets(
                    project_id, **workspaces.share_asset_filters(share), limit=1,
                )["total"] <= cache_limits(workspaces.database)["max_assets"]:
                    raise HTTPException(409, "当前无法同步更新云缓存，请先关闭此链接的云缓存")
                cloud_revision = options["cloud_revision"] = secrets.token_hex(12)
                _unlink_cache(conn, share_id)
            text = style.pop("watermark_text")
            options.update(style, watermark_revision=secrets.token_hex(16))
            if options["watermark_resolution"] == "auto":
                options.pop("watermark_resolution")
            if not options["file_watermark"]:
                # Permission to download a marked derivative never grants an original.
                conn.execute("UPDATE share_links SET can_download=0 WHERE id=?", (share_id,))
                options["permission_revision"] = secrets.token_hex(16)
        for key in ("layout", "sort"):
            if key in fields:
                options[key] = fields[key]
        rights = payload.permissions
        if rights:
            if not share_is_active(share):
                raise HTTPException(409, "仅可调整生效中链接的访客权限")
            visible, editable = set(rights.visible_fields), set(rights.editable_fields)
            if (len(visible) != len(rights.visible_fields) or len(editable) != len(rights.editable_fields)
                    or not editable <= visible):
                raise HTTPException(422, "字段不能重复，可编辑字段必须对访客可见")
            # Legacy shares expose additional metadata. A comment-only change
            # must not silently alter the presentation of those links.
            previous = set(options.get("visible_fields", ["description", "rating", "status", "metadata"]))
            if (visible != previous or editable != set(options.get("editable_fields", []))
                    or rights.can_comment != share["can_comment"] or rights.can_download != share["can_download"]):
                options["permission_revision"] = secrets.token_hex(16)
                if visible != previous:
                    options["visible_fields"] = rights.visible_fields
                options["editable_fields"] = rights.editable_fields
                conn.execute("UPDATE share_links SET can_comment=?,can_download=? WHERE id=?",
                             (rights.can_comment, rights.can_download, share_id))
        conn.execute("UPDATE share_links SET name=?,watermark_text=? WHERE id=?", (name, text, share_id))
        conn.execute(
            """INSERT INTO share_options(share_id, options_json) VALUES (?,?)
               ON CONFLICT(share_id) DO UPDATE SET options_json=excluded.options_json""",
            (share_id, json.dumps(options, ensure_ascii=False)),
        )
    return changing, cloud_revision


def remove_share(db: Database, project_id: int, share_id: int, payload: ShareRemoval) -> None:
    if not payload.confirm:
        raise HTTPException(422, "请明确确认删除这条分享")
    with db.transaction() as conn:
        share = _snapshot(conn, project_id, share_id, payload.revision)
        if share["enabled"]:
            raise HTTPException(409, "请先关闭链接，确认客户不再使用后再删除")
        _unlink_cache(conn, share_id)
        # ON DELETE CASCADE removes only this link's settings and logo. Comments
        # and media belong to assets. AUTOINCREMENT keeps old task IDs detached.
        conn.execute("DELETE FROM share_links WHERE id=? AND project_id=? AND enabled=0", (share_id, project_id))
