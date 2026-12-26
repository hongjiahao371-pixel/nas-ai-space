from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.config import mount_path, settings
from app.database import Database, utc_now
from app.security import token_digest
from app.services.eagle_import import EagleAsset
from app.services.project_colors import CURRENT_COVER, CURRENT_PALETTE
from app.services.project_file_filters import ProjectFileFilters
from app.services.scanner import readable_library_root


def version_metadata(raw: str | None) -> dict:
    """An incomplete legacy scan must not prevent opening the version."""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _version_rate(version: dict) -> float | None:
    metadata = version_metadata(version.pop("metadata_json", None))
    for value in (metadata.get("frame_rate"), version.get("paired_fps")):
        if isinstance(value, bool) or value is None:
            continue
        try:
            rate = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(rate) and rate > 0:
            return rate
    return None


PROJECT_ROLES = {"owner", "manager", "editor", "reviewer", "viewer"}
EDIT_ROLES = {"owner", "manager", "editor"}
COMMENT_ROLES = {"owner", "manager", "editor", "reviewer"}
MANAGE_ROLES = {"owner", "manager"}


def share_expiry_utc(value: object) -> datetime | None:
    """Only NULL and the legacy empty string mean unlimited. Never infer a NAS timezone."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
        r"(?:Z|[+-][0-9]{2}:[0-5][0-9])", value,
    ):
        raise ValueError("分享过期时间需要明确时区")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("分享过期时间无效") from None


def share_expires_in_ms(value: object, now: datetime | None = None) -> int | None:
    try:
        deadline = share_expiry_utc(value)
    except ValueError:
        return 0
    if deadline is None:
        return None
    remaining = deadline - (now or datetime.now(timezone.utc))
    # Round positive fractions up so the last microsecond is still usable.
    return max(0, (remaining + timedelta(microseconds=999)) // timedelta(milliseconds=1))


def share_is_active(share: dict[str, Any] | None) -> bool:
    return bool(share and share["enabled"] == 1 and share_expires_in_ms(share["expires_at"]) != 0)


def _check_guest_write(connection: sqlite3.Connection, share: dict | None, fields: dict | None = None) -> None:
    """Recheck guest rights inside the same write transaction, including slow uploads."""
    if share is None:
        return
    row = connection.execute(
        """SELECT s.enabled, s.expires_at, s.can_comment, o.options_json
           FROM share_links s LEFT JOIN share_options o ON o.share_id=s.id
           WHERE s.id=? AND s.token_hash=? AND s.project_id=?""",
        (share["id"], share["token_hash"], share["project_id"]),
    ).fetchone()
    if not share_is_active(row):
        raise ValueError("分享不存在、已关闭或已过期")
    options = json.loads(row["options_json"] or "{}")
    permitted = row["can_comment"] if fields is None else fields.keys() <= set(options.get("editable_fields", []))
    if not permitted or options.get("permission_revision") != share["options"].get("permission_revision"):
        raise ValueError("访客权限已变更，请刷新分享页面")


def share_folder_paths(folders: dict) -> dict[int, str]:
    """Build labels once per project. Only chains reaching a real root are valid."""
    children: dict[int | None, list[int]] = {}
    for fid, folder in folders.items():
        children.setdefault(folder["parent_id"], []).append(fid)
    # A stored name may itself contain " / ". Compare full paths before
    # adding suffixes, so a parent's disambiguator never leaks into a child.
    matches: dict[str, list[int]] = {}
    stack = [(fid, "") for fid in children.get(None, ())]
    while stack:
        fid, prefix = stack.pop()
        name = folders[fid]["name"]
        path = f"{prefix} / {name}" if prefix else name
        matches.setdefault(path, []).append(fid)
        stack.extend((child, path) for child in children.get(fid, ()))
    return {fid: f"{path} · #{fid}" if len(ids) > 1 else path
            for path, ids in matches.items() for fid in ids}


def share_folder_path(folders: dict, folder_id: int) -> str | None:
    return share_folder_paths(folders).get(folder_id)


def shared_versions(asset: dict[str, Any], share: dict[str, Any]) -> list[dict[str, Any]]:
    versions = asset["versions"]
    pinned = share["options"].get("version_id")
    if pinned is not None:
        return [version for version in versions if version["id"] == pinned]
    if not versions or share["can_view_versions"]:
        return versions
    return [next((version for version in versions if version["id"] == asset["cover_version_id"]), versions[0])]


def _share_token_digest(token: str) -> str:
    digest = token_digest(token)
    # Older servers only match a plain hex digest. They cannot enforce a resolution cap.
    return "v2:" + digest if token.startswith("v2.") else digest


def normalize_project_tags(names: list[str]) -> dict[str, str]:
    tags = {}
    for value in names:
        name = " ".join(value.split())
        if not name or len(name) > 40 or "," in name or "，" in name:
            raise ValueError("项目标签须为 1–40 个字符，且不能包含逗号")
        tags.setdefault(name.casefold(), name)
    return tags


class WorkspaceService:
    def __init__(self, database: Database):
        self.database = database

    @staticmethod
    def _loads(value: str, default: Any) -> Any:
        try:
            return json.loads(value or "")
        except (TypeError, json.JSONDecodeError):
            return default

    def access_role(self, project_id: int, user_id: int | None, admin: bool = False) -> str:
        if admin:
            return "owner"
        if user_id is None:
            return ""
        row = self.database.fetchone(
            """SELECT CASE WHEN p.owner_id = ? THEN 'owner'
                          ELSE COALESCE(pm.role, CASE WHEN ns.all_members=1 THEN 'viewer' END) END AS role
               FROM projects p LEFT JOIN project_members pm
               ON pm.project_id = p.id AND pm.user_id = ?
               LEFT JOIN project_nas_settings ns ON ns.project_id=p.id
               WHERE p.id = ?""",
            (user_id, user_id, project_id),
        )
        return str(row["role"] or "") if row else ""

    def get_project(self, project_id: int) -> dict[str, Any] | None:
        row = self.database.fetchone(
            """SELECT p.*, u.display_name AS owner_name,
               (SELECT COUNT(*) FROM assets a WHERE a.project_id = p.id) AS asset_count,
               (SELECT COUNT(*) FROM project_members pm WHERE pm.project_id = p.id) AS member_count,
               (SELECT COUNT(*) FROM review_comments rc JOIN assets a ON a.id = rc.asset_id
                WHERE a.project_id = p.id AND rc.resolved = 0 AND rc.parent_id IS NULL) AS open_comment_count
               FROM projects p LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?""",
            (project_id,),
        )
        return row

    def list_projects(self, user_id: int | None, admin: bool = False) -> list[dict[str, Any]]:
        if not admin and user_id is None:
            return []
        membership = "" if admin else "LEFT JOIN project_members mine ON mine.project_id = p.id AND mine.user_id = ?"
        visibility = "" if admin else "WHERE (mine.user_id IS NOT NULL OR ns.all_members=1)"
        params: list[Any] = [] if admin else [user_id]
        rows = self.database.fetchall(
            f"""SELECT p.*, u.display_name AS owner_name, COALESCE(ns.exclude_ai,0) AS exclude_ai,
                {("'owner'" if admin else "COALESCE(mine.role, 'viewer')")} AS access_role,
                COUNT(DISTINCT a.id) AS asset_count,
                COUNT(DISTINCT pm.user_id) AS member_count,
                COUNT(DISTINCT CASE WHEN rc.resolved = 0 AND rc.parent_id IS NULL THEN rc.id END) AS open_comment_count,
                MAX(MAX(COALESCE(a.updated_at, p.updated_at), p.updated_at)) AS activity_at
                FROM projects p {membership}
                LEFT JOIN project_nas_settings ns ON ns.project_id=p.id
                LEFT JOIN users u ON u.id = p.owner_id
                LEFT JOIN assets a ON a.project_id = p.id
                LEFT JOIN project_members pm ON pm.project_id = p.id
                LEFT JOIN review_comments rc ON rc.asset_id = a.id
                {visibility} GROUP BY p.id ORDER BY activity_at DESC, p.id DESC""",
            params,
        )
        return rows

    def user_project_access(
        self, user_id: int, *, admin: bool, query: str = "", limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        # Keep this overview independent of asset/comment joins: permissions do not
        # require reading the project's contents, even for very large projects.
        source = """FROM projects p
            LEFT JOIN project_members pm ON pm.project_id=p.id AND pm.user_id=?
            LEFT JOIN project_nas_settings ns ON ns.project_id=p.id
            WHERE (? OR p.owner_id=? OR pm.user_id IS NOT NULL OR ns.all_members=1)
              AND instr(lower(p.name), lower(?)) > 0"""
        params = (user_id, int(admin), user_id, query)
        total = self.database.fetchone("SELECT COUNT(*) AS total " + source, params)["total"]
        rows = self.database.fetchall(
            """SELECT p.id, p.name,
                CASE WHEN ? OR p.owner_id=? THEN 'owner'
                     ELSE COALESCE(pm.role, 'viewer') END AS access_role,
                CASE WHEN ? THEN 'system_admin' WHEN p.owner_id=? THEN 'project_owner'
                     WHEN pm.user_id IS NOT NULL THEN 'membership' ELSE 'all_members' END AS access_source
            """ + source + " ORDER BY p.updated_at DESC, p.id DESC LIMIT ? OFFSET ?",
            (int(admin), user_id, int(admin), user_id, *params, limit, offset),
        )
        return {"items": rows, "total": total, "limit": limit, "offset": offset}

    def set_visibility(self, project_id: int, all_members: bool) -> None:
        with self.database.transaction() as connection:
            if not all_members:
                self._unassign_team_viewers(connection, project_id)
            connection.execute(
                """INSERT INTO project_nas_settings(project_id, all_members) VALUES (?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET all_members=excluded.all_members""",
                (project_id, int(all_members)),
            )

    @staticmethod
    def _unassign_team_viewers(connection, project_id: int) -> None:
        # Called before switching off team access. Users with another access
        # path keep their assignments. Editing unrelated NAS options is a no-op.
        connection.execute(
            """UPDATE assets SET assignee_id=NULL
               WHERE project_id=:project AND assignee_id IS NOT NULL
               AND EXISTS (SELECT 1 FROM project_nas_settings WHERE project_id=:project AND all_members=1)
               AND EXISTS (SELECT 1 FROM users WHERE id=assets.assignee_id AND role='member')
               AND NOT EXISTS (SELECT 1 FROM projects WHERE id=:project AND owner_id=assets.assignee_id)
               AND NOT EXISTS (SELECT 1 FROM project_members WHERE project_id=:project AND user_id=assets.assignee_id)""",
            {"project": project_id},
        )

    def ingest_policy(self, project_id):
        policy = self.database.fetchone("SELECT auto_sync,playback,editing FROM project_ingest WHERE project_id=?",
                                      (project_id,)) or {"auto_sync": 0, "playback": "", "editing": ""}

        if self.database.fetchone("SELECT 1 FROM project_proxy_exports WHERE project_id=?", (project_id,)):
            policy["sidecar"] = True
        return policy

    @staticmethod
    def _save_ingest(conn, project_id, policy, directory):
        conn.execute("DELETE FROM project_proxy_exports WHERE project_id=? AND directory<>?",
                     (project_id, str(directory or "")))
        if policy is None:
            if not directory:
                conn.execute("UPDATE project_ingest SET auto_sync=0 WHERE project_id=?", (project_id,))
            return
        if policy.auto_sync and not directory:
            raise ValueError("自动同步需要先关联 NAS 目录")
        conn.execute("""INSERT INTO project_ingest(project_id,auto_sync,playback,editing) VALUES(?,?,?,?)
            ON CONFLICT(project_id) DO UPDATE SET auto_sync=excluded.auto_sync,playback=excluded.playback,
            editing=excluded.editing,next_sync=0""", (project_id, policy.auto_sync, policy.playback, policy.editing))
        if policy.sidecar:
            if not directory or not policy.editing:
                raise ValueError("请选择可写目录和剪辑档位")
            # Do not retroactively export versions queued before explicit opt-in.
            conn.execute("""INSERT INTO project_proxy_exports(project_id,directory,profile,after_version)
                VALUES(?,?,?,(SELECT coalesce(max(id),0) FROM asset_versions))
                ON CONFLICT(project_id) DO UPDATE SET profile=excluded.profile,after_version=excluded.after_version
                WHERE profile<>excluded.profile""", (project_id, str(directory), policy.editing))
        else:
            conn.execute("DELETE FROM project_proxy_exports WHERE project_id=?", (project_id,))
        if not policy.playback and not policy.editing:
            conn.execute("DELETE FROM ingest_proxy_queue WHERE project_id=?", (project_id,))

    def nas_settings(self, project_id: int) -> dict[str, Any]:
        return self.database.fetchone(
            "SELECT all_members, exclude_ai, library_id, directory FROM project_nas_settings WHERE project_id=?",
            (project_id,),
        ) or {"all_members": 0, "exclude_ai": 0, "library_id": None, "directory": ""}

    @staticmethod
    def _project_library(connection, directory: Path) -> tuple[int, Path]:
        """Reuse the closest enclosing library or register a new, non-overlapping root."""
        libraries = connection.execute("SELECT id,path,enabled FROM libraries").fetchall()
        candidates = [row for row in libraries if directory.is_relative_to(Path(row["path"]))]
        if candidates:
            picked = max(candidates, key=lambda row: len(Path(row["path"]).parts))
            if not picked["enabled"]:
                raise ValueError("所选目录的媒体库已停用")
            return picked["id"], Path(picked["path"])
        if any(Path(row["path"]).is_relative_to(directory) for row in libraries):
            raise ValueError("请选中已有媒体库或它的子目录")
        library_id = connection.execute(
            "INSERT INTO libraries(name,path,created_at) VALUES(?,?,?)",
            (directory.name or "项目目录", str(directory), utc_now()),
        ).lastrowid
        return library_id, directory

    def update_nas_settings(
        self, project_id: int, directory: Path | None, all_members: bool, exclude_ai: bool,
        *, expected_exclude_ai: bool | None = None, ingest=None,
    ) -> int:
        relocated = 0
        with self.database.transaction() as connection:
            if expected_exclude_ai is not None:
                prior = connection.execute("SELECT exclude_ai FROM project_nas_settings WHERE project_id=?",
                                           (project_id,)).fetchone()
                if bool(prior and prior[0]) != expected_exclude_ai:
                    raise ValueError("项目的 AI 索引范围已改变，请刷新后重试")
            if not all_members:
                self._unassign_team_viewers(connection, project_id)
            previous = connection.execute(
                "SELECT library_id,directory FROM project_nas_settings WHERE project_id=?", (project_id,),
            ).fetchone()
            library_id = None
            if directory is not None:
                library_id, library_root = self._project_library(connection, directory)
                old = Path(previous["directory"]) if previous and previous["directory"] else None
                if old and previous["library_id"] and old != directory and not old.exists():
                    prefix = str(old).rstrip("/") + "/"
                    records = connection.execute(
                        "SELECT id,path,size,mtime_ns,inode FROM files WHERE library_id=? AND substr(path,1,length(?))=?",
                        (previous["library_id"], prefix, prefix),
                    ).fetchall()
                    for file in records:
                        target = directory / Path(file["path"]).relative_to(old)
                        if not target.is_file() or target.resolve() != target:
                            continue
                        info = target.stat()
                        if (info.st_size, info.st_mtime_ns, info.st_ino) != (file["size"], file["mtime_ns"], file["inode"]):
                            continue
                        duplicate = connection.execute(
                            "SELECT id FROM files WHERE path=? AND id<>?", (str(target), file["id"]),
                        ).fetchone()
                        if duplicate:
                            self._drop_rediscovered_file(connection, duplicate["id"])
                        relative = target.relative_to(library_root)
                        connection.execute(
                            "UPDATE files SET path=?, relative_path=?, library_id=?, status='pending', scan_token='' WHERE id=?",
                            (str(target), str(relative), library_id, file["id"]),
                        )
                        relocated += 1
            connection.execute(
                """INSERT INTO project_nas_settings(project_id,all_members,exclude_ai,library_id,directory) VALUES(?,?,?,?,?)
                   ON CONFLICT(project_id) DO UPDATE SET all_members=excluded.all_members, exclude_ai=excluded.exclude_ai,
                     library_id=excluded.library_id, directory=excluded.directory""",
                (project_id, int(all_members), int(exclude_ai), library_id, str(directory) if directory else ""),
            )
            self._save_ingest(connection, project_id, ingest, directory)
        return relocated

    @staticmethod
    def _drop_rediscovered_file(connection, file_id: int) -> None:
        # A scan can discover the moved file first. Keep both records if users have edited the new one.
        references = (
            ("asset_versions", "file_id"), ("comment_attachments", "file_id"), ("knowledge_space_files", "file_id"),
            ("favorites", "file_id"), ("file_tags", "file_id"), ("file_feedback", "file_id"),
            ("clip_exports", "file_id"), ("video_moment_annotations", "file_id"),
            ("places", "cover_file_id"), ("events", "cover_file_id"),
        )
        if connection.execute(
            "SELECT 1 FROM files WHERE id=? AND (manual_caption<>'' OR manual_transcript<>'')", (file_id,),
        ).fetchone() or any(connection.execute(
            f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (file_id,),
        ).fetchone() for table, column in references):
            raise ValueError("目标文件已产生新的素材关联或人工编辑，暂时无法自动合并")
        connection.execute("DELETE FROM files_fts WHERE rowid=?", (file_id,))
        connection.execute("DELETE FROM files WHERE id=?", (file_id,))

    def import_nas_files(self, project_id: int, settings: dict[str, Any],
                         cancelled: Callable[[], bool]) -> tuple[int, list[int]]:
        prefix = settings["directory"].rstrip("/") + "/"
        rows = self.database.fetchall(
            """SELECT f.* FROM files f WHERE library_id=? AND status<>'missing'
               AND substr(path,1,length(?))=? AND NOT EXISTS(
                   SELECT 1 FROM asset_versions av JOIN assets a ON av.asset_id=a.id
                   WHERE av.file_id=f.id AND a.project_id=?) ORDER BY relative_path""",
            (settings["library_id"], prefix, prefix, project_id),
        )
        # Match only unique, unchanged files inside this binding. Do not follow
        # moves across project boundaries or overwrite a manually assigned title.
        moved = {}
        if rows and self.ingest_policy(project_id)["auto_sync"]:
            from collections import Counter
            def identity(row):
                return row["inode"], row["size"], row["mtime_ns"], row["kind"]
            old = self.database.fetchall("""SELECT f.*,a.id aid,a.title,v.id vid FROM files f
                JOIN asset_versions v ON v.file_id=f.id JOIN assets a ON a.cover_version_id=v.id AND a.id=v.asset_id
                WHERE a.project_id=? AND f.library_id=? AND f.status='missing' AND f.inode>0
                AND substr(f.path,1,length(?))=? AND v.archived_at IS NULL""",
                (project_id, settings["library_id"], prefix, prefix))
            counts = Counter(map(identity, old))
            counts.update(map(identity, rows))
            moved = {identity(r): r for r in old if counts[identity(r)] == 2}
        imported = 0
        file_ids = []
        for row in rows:
            if cancelled():
                raise InterruptedError
            relative = Path(row["path"]).relative_to(settings["directory"])
            prior = moved.get(identity(row)) if moved else None
            if prior:
                try:
                    source = Path(row["path"])
                    info = source.stat()
                    if info.st_nlink != 1:
                        prior = None
                    if (source.resolve() != source or
                            (info.st_ino, info.st_size, info.st_mtime_ns) != identity(row)[:3]):
                        continue
                except (OSError, RuntimeError):
                    continue
            if prior and not Path(prior["path"]).exists():
                with self.database.transaction() as conn:
                    changed = conn.execute("""UPDATE asset_versions SET file_id=?,file_name=?
                        WHERE id=? AND file_id=? AND archived_at IS NULL AND EXISTS(
                        SELECT 1 FROM assets a JOIN project_nas_settings n ON n.project_id=a.project_id
                        WHERE a.id=? AND a.cover_version_id=? AND n.project_id=? AND n.directory=?)
                        AND NOT EXISTS (SELECT 1 FROM asset_versions sibling JOIN assets owner
                            ON owner.id=sibling.asset_id WHERE owner.project_id=? AND sibling.file_id=?)""",
                        (row["id"], row["name"], prior["vid"], prior["id"], prior["aid"], prior["vid"],
                         project_id, settings["directory"], project_id, row["id"])).rowcount
                    if changed:
                        folder = self._import_folder(conn, project_id, {(): None}, relative.parts[:-1], utc_now())
                        conn.execute("""UPDATE assets SET folder_id=?,title=CASE WHEN title=? THEN ? ELSE title END,
                            updated_at=? WHERE id=?""", (folder, prior["name"], row["name"], utc_now(), prior["aid"]))
                        continue
            if self.import_asset(project_id, row, None, row["name"], folder_paths=[tuple(relative.parts[:-1])]):
                imported += 1
                file_ids.append(row["id"])
        return imported, file_ids

    @staticmethod
    def _source_files(connection, library_id: int, folder: Path):
        library = connection.execute(
            "SELECT path, enabled, last_scan_at FROM libraries WHERE id=?", (library_id,),
        ).fetchone()
        if not library or not library["enabled"] or not library["last_scan_at"]:
            raise ValueError("请选择已扫描且可用的资料来源")
        if not folder.is_relative_to(mount_path(Path(library["path"]))) or not readable_library_root(folder):
            raise ValueError("文件夹已变化，请重新选择")
        prefix = str(folder).rstrip("/") + "/"
        # Use the existing binary path index for subfolders. "0" immediately follows "/".
        upper = prefix[:-1] + "0"
        return connection.execute(
            """SELECT id, path, name, mime_type, kind, size, duration, width, height, mtime_ns, inode
               FROM files WHERE library_id=? AND status<>'missing' AND path>=? AND path<?
               ORDER BY path""", (library_id, prefix, upper),
        )

    @staticmethod
    def _snapshot_revision(digest, row):
        # Metadata about the selected files only. AI classification changes are harmless.
        digest.update(json.dumps([row["id"], row["path"], row["size"], row["mtime_ns"], row["inode"]]).encode())

    def project_source(self, library_id: int, folder: Path, *, verify_files: bool = False) -> dict:
        """Preview a folder without rescanning. Check disk metadata outside the write lock on submit."""
        digest = hashlib.sha256()
        total = 0
        with self.database.connect() as connection:
            for row in self._source_files(connection, library_id, folder):
                self._snapshot_revision(digest, row)
                total += 1
                if verify_files:
                    path = Path(row["path"])
                    try:
                        info = path.lstat()
                    except OSError as exc:
                        raise ValueError("文件已变更或不可读，请检查权限并重新扫描资料来源") from exc
                    if (path.resolve() != path or not stat.S_ISREG(info.st_mode) or not os.access(path, os.R_OK)
                            or info.st_size != row["size"] or info.st_mtime_ns != row["mtime_ns"]
                            or (row["inode"] and info.st_ino != row["inode"])):
                        raise ValueError("文件已变更或不可读，请检查权限并重新扫描资料来源")
        return {"total": total, "revision": digest.hexdigest()}

    def create_project(
        self,
        name: str,
        description: str,
        color: str,
        user_id: int | None,
        *, all_members: bool = False, directory: Path | None = None, exclude_ai: bool = False, ingest=None,
        import_once: tuple[int, Path, str] | None = None,
    ) -> dict[str, Any]:
        if import_once:
            source_id, source, expected = import_once
            if directory or (ingest and (ingest.auto_sync or ingest.sidecar)):
                raise ValueError("一次性导入不能同时绑定 NAS 目录、定期同步或自动写入代理")
            scope = self.project_source(source_id, source, verify_files=True)
            if not scope["total"] or scope["revision"] != expected:
                raise ValueError("文件清单已变化或为空，请重新核对导入范围")
        now = utc_now()
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """INSERT INTO projects(name, description, color, owner_id, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (name.strip(), description.strip(), color, user_id, user_id, now, now),
            )
            project_id = int(cursor.lastrowid)
            self._save_ingest(connection, project_id, ingest, directory)
            if directory is not None or all_members or exclude_ai:
                library_id = None
                if directory is not None:
                    if not directory.is_dir() or directory.resolve() != directory:
                        raise ValueError("目录已变更，请重新选择项目目录")
                    library_id, _ = self._project_library(connection, directory)
                connection.execute(
                    """INSERT INTO project_nas_settings(project_id,all_members,exclude_ai,library_id,directory)
                       VALUES (?,?,?,?,?)""",
                    (project_id, int(all_members), int(exclude_ai), library_id, str(directory) if directory else ""),
                )
            if user_id is not None:
                connection.execute(
                    """INSERT INTO project_members(project_id, user_id, role, created_at)
                       VALUES (?, ?, 'owner', ?)""",
                    (project_id, user_id, now),
                )
            connection.executemany(
                """INSERT INTO project_statuses(project_id, key, name, color, sort_order, is_terminal)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (project_id, "draft", "待整理", "#7f8997", 10, 0),
                    (project_id, "in_progress", "制作中", "#7c8cff", 20, 0),
                    (project_id, "review", "待审阅", "#efb65c", 30, 0),
                    (project_id, "approved", "已通过", "#55d6a7", 40, 0),
                    (project_id, "delivered", "已交付", "#5be0c0", 50, 1),
                ],
            )
            if import_once:
                # The creation and all references commit together. A later scan never appends
                # unrelated files to this project because no directory binding is recorded.
                folders = {(): None}
                digest = hashlib.sha256()
                for row in self._source_files(connection, source_id, source):
                    self._snapshot_revision(digest, row)
                    relative = Path(row["path"]).relative_to(source)
                    folder_id = self._import_folder(connection, project_id, folders, relative.parts[:-1], now)
                    self._insert_asset(connection, project_id, dict(row), folder_id, row["name"], user_id, now)
                if digest.hexdigest() != expected:
                    raise ValueError("文件清单已变化，请重新核对导入范围")
        return self.get_project(project_id) or {}

    def update_project(
        self,
        project_id: int,
        name: str,
        description: str,
        color: str,
        status: str,
        *, expected: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if not name.strip():
            raise ValueError("请填写项目名称")
        with self.database.transaction() as connection:
            if expected is not None:
                row = connection.execute(
                    "SELECT name, description, color, status FROM projects WHERE id=?", (project_id,),
                ).fetchone()
                if not row or dict(row) != expected:
                    raise ValueError("项目信息已变更，请刷新后重试")
            connection.execute(
                """UPDATE projects SET name = ?, description = ?, color = ?, status = ?, updated_at = ?
                   WHERE id = ?""",
                (name.strip(), description.strip(), color, status, utc_now(), project_id),
            )
        return self.get_project(project_id) or {}

    def delete_project(self, project_id: int) -> None:
        self.database.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def list_members(self, project_id: int) -> list[dict[str, Any]]:
        return self.database.fetchall(
            """SELECT u.id, u.username, u.display_name, u.enabled, pm.role, pm.created_at
               FROM project_members pm JOIN users u ON u.id = pm.user_id
               WHERE pm.project_id = ? ORDER BY
               CASE pm.role WHEN 'owner' THEN 0 WHEN 'manager' THEN 1 WHEN 'editor' THEN 2
                    WHEN 'reviewer' THEN 3 ELSE 4 END, u.display_name COLLATE NOCASE""",
            (project_id,),
        )

    def member_management(
        self, project_id: int, query: str = "", limit: int = 100, offset: int = 0,
    ) -> dict[str, Any]:
        members = self.database.fetchall(
            """SELECT u.id, u.username, u.display_name, u.enabled,
                CASE WHEN u.role IN ('owner', 'admin') OR p.owner_id=u.id THEN 'owner'
                     ELSE pm.role END AS role,
                CASE WHEN u.role IN ('owner', 'admin') THEN 'system_admin'
                     WHEN p.owner_id=u.id THEN 'project_owner' ELSE 'membership' END AS access_source
                FROM projects p JOIN users u
                LEFT JOIN project_members pm ON pm.project_id=p.id AND pm.user_id=u.id
                WHERE p.id=? AND (u.role IN ('owner', 'admin') OR p.owner_id=u.id OR pm.user_id IS NOT NULL)
                ORDER BY CASE WHEN p.owner_id=u.id THEN 0 WHEN u.role IN ('owner', 'admin') THEN 1 ELSE 2 END,
                         u.display_name COLLATE NOCASE, u.id""",
            (project_id,),
        )
        source = """FROM users u JOIN projects p ON p.id=?
            WHERE u.enabled=1 AND u.role='member' AND (p.owner_id IS NULL OR u.id<>p.owner_id)
              AND (instr(lower(u.username), lower(?))>0 OR instr(lower(u.display_name), lower(?))>0)"""
        params = (project_id, query, query)
        total = self.database.fetchone("SELECT COUNT(*) AS total " + source, params)["total"]
        candidates = self.database.fetchall(
            "SELECT u.id, u.username, u.display_name " + source
            + " ORDER BY u.display_name COLLATE NOCASE, u.id LIMIT ? OFFSET ?", (*params, limit, offset),
        )
        return {"members": members, "candidates": candidates, "total": total, "limit": limit, "offset": offset,
                "all_members": bool(self.nas_settings(project_id)["all_members"])}

    def set_member(self, project_id: int, user_id: int, role: str) -> None:
        if role not in PROJECT_ROLES:
            raise ValueError("不支持的项目角色")
        project = self.database.fetchone("SELECT owner_id FROM projects WHERE id = ?", (project_id,))
        if not project:
            raise ValueError("项目不存在")
        if int(project["owner_id"] or 0) == int(user_id):
            if role != "owner":
                raise ValueError("不能修改项目所有者的角色")
        elif role == "owner":
            raise ValueError("不能通过成员角色转移项目所有权")
        now = utc_now()
        self.database.execute(
            """INSERT INTO project_members(project_id, user_id, role, created_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(project_id, user_id) DO UPDATE SET role = excluded.role""",
            (project_id, user_id, role, now),
        )

    def remove_member(self, project_id: int, user_id: int) -> None:
        with self.database.transaction() as connection:
            grant = connection.execute(
                """SELECT p.owner_id, ns.all_members, u.role AS system_role
                   FROM projects p LEFT JOIN project_nas_settings ns ON ns.project_id=p.id
                   JOIN users u ON u.id=? WHERE p.id=?""",
                (user_id, project_id),
            ).fetchone()
            if not grant:
                return
            if grant["owner_id"] == user_id:
                raise ValueError("不能移除项目所有者")
            removed = connection.execute(
                "DELETE FROM project_members WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).rowcount
            # Preserve assignments when another access path remains. Do not change
            # asset timestamps or the membership of date-based smart folders.
            if removed and not grant["all_members"] and grant["system_role"] == "member":
                connection.execute(
                    "UPDATE assets SET assignee_id=NULL WHERE project_id=? AND assignee_id=?",
                    (project_id, user_id),
                )

    def list_folders(self, project_id: int) -> list[dict[str, Any]]:
        return self.database.fetchall(
            """SELECT f.*, COUNT(a.id) AS asset_count FROM project_folders f
               LEFT JOIN assets a ON a.folder_id = f.id WHERE f.project_id = ?
               GROUP BY f.id ORDER BY f.parent_id, f.sort_order, f.name COLLATE NOCASE""",
            (project_id,),
        )

    def create_folder(self, project_id: int, name: str, parent_id: int | None) -> dict[str, Any]:
        now = utc_now()
        name = name.strip()
        if not name:
            raise ValueError("请填写文件夹名称")
        with self.database.transaction() as connection:
            if parent_id is not None and not connection.execute(
                "SELECT id FROM project_folders WHERE id=? AND project_id=?", (parent_id, project_id)
            ).fetchone():
                raise ValueError("上级文件夹不存在")
            if connection.execute(
                "SELECT 1 FROM project_folders WHERE project_id=? AND parent_id IS ? AND name=? COLLATE NOCASE",
                (project_id, parent_id, name),
            ).fetchone():
                raise ValueError("同级文件夹名称已存在")
            folder_id = connection.execute(
                """INSERT INTO project_folders(project_id, parent_id, name, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)""", (project_id, parent_id, name, now, now),
            ).lastrowid
            return dict(connection.execute("SELECT * FROM project_folders WHERE id=?", (folder_id,)).fetchone())

    @staticmethod
    def _folder_share_roots(connection, project_id: int) -> set[int]:
        # Paused links can be re-enabled. Preserve their scope as well.
        roots = set()
        for row in connection.execute(
            """SELECT o.options_json FROM share_links s JOIN share_options o ON o.share_id=s.id
               WHERE s.project_id=? AND s.asset_id IS NULL""", (project_id,),
        ):
            options = json.loads(row["options_json"])
            if options.get("scope") == "folder":
                roots.add(options["folder_id"])
            elif options.get("scope") == "folders":
                roots.update(options["folder_ids"])
        return roots

    @staticmethod
    def _check_folder(connection, project_id, folder_id, expected_name, expected_parent_id):
        row = connection.execute(
            "SELECT * FROM project_folders WHERE id=? AND project_id=?", (folder_id, project_id),
        ).fetchone()
        if not row:
            raise ValueError("项目文件夹不存在")
        if expected_name is not None and (row["name"], row["parent_id"]) != (expected_name, expected_parent_id):
            raise ValueError("文件夹已被其他成员修改，请刷新后重试")
        return row

    def update_folder(self, project_id: int, folder_id: int, name: str, parent_id: int | None,
                      expected_name: str, expected_parent_id: int | None) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("请填写文件夹名称")
        with self.database.transaction() as connection:
            row = self._check_folder(connection, project_id, folder_id, expected_name, expected_parent_id)
            if row["parent_id"] != parent_id:
                parents = dict(connection.execute(
                    "SELECT id, parent_id FROM project_folders WHERE project_id=?", (project_id,),
                ))

                def ancestors(start):
                    seen = set()
                    while start is not None:
                        if start == folder_id or start in seen:
                            raise ValueError("不能将文件夹移到自身或子目录内")
                        if start not in parents:
                            raise ValueError("上级文件夹不存在")
                        seen.add(start)
                        start = parents[start]
                    return seen

                changed = ancestors(row["parent_id"]) ^ ancestors(parent_id)
                if changed & self._folder_share_roots(connection, project_id):
                    raise ValueError("移动会改变客户链接的分享范围，请保留原位置")
            if connection.execute(
                """SELECT 1 FROM project_folders WHERE project_id=? AND parent_id IS ?
                   AND id<>? AND name=? COLLATE NOCASE""", (project_id, parent_id, folder_id, name),
            ).fetchone():
                raise ValueError("同级文件夹名称已存在")
            connection.execute(
                "UPDATE project_folders SET name=?, parent_id=?, updated_at=? WHERE project_id=? AND id=?",
                (name, parent_id, utc_now(), project_id, folder_id),
            )
            return dict(connection.execute("SELECT * FROM project_folders WHERE id=?", (folder_id,)).fetchone())

    def delete_folder(self, project_id: int, folder_id: int, expected_name: str | None = None,
                      expected_parent_id: int | None = None) -> None:
        with self.database.transaction() as connection:
            self._check_folder(connection, project_id, folder_id, expected_name, expected_parent_id)
            if connection.execute(
                """SELECT 1 WHERE EXISTS (SELECT 1 FROM project_folders WHERE parent_id=?)
                   OR EXISTS (SELECT 1 FROM assets WHERE folder_id=?)""", (folder_id, folder_id),
            ).fetchone():
                raise ValueError("只能删除空文件夹，请先移出素材和子目录")
            if connection.execute("SELECT 1 FROM project_eagle_imports WHERE folder_id=?", (folder_id,)).fetchone():
                raise ValueError("文件夹已关联 Eagle 导入，不能删除")
            if folder_id in self._folder_share_roots(connection, project_id):
                raise ValueError("客户链接仍在使用此文件夹，不能删除")
            if connection.execute(
                "SELECT 1 FROM project_smart_folders WHERE project_id=? AND json_extract(filters_json,'$.folder_id')=?",
                (project_id, folder_id),
            ).fetchone():
                raise ValueError("智能文件夹仍在使用此文件夹，不能删除")
            connection.execute(
                "DELETE FROM project_folders WHERE id = ? AND project_id = ?",
                (folder_id, project_id),
            )

    def list_statuses(self, project_id: int) -> list[dict[str, Any]]:
        return self.database.fetchall(
            "SELECT * FROM project_statuses WHERE project_id = ? ORDER BY sort_order, id",
            (project_id,),
        )

    def set_statuses(
        self, project_id: int, values: list[dict[str, Any]], replacement: str | None = None,
    ) -> list[dict[str, Any]]:
        normalized: list[tuple[int, str, str, str, int, int]] = []
        keys: set[str] = set()
        for index, value in enumerate(values[:20]):
            key = str(value.get("key") or "").strip().lower().replace(" ", "_")[:40]
            name = str(value.get("name") or "").strip()[:50]
            color = str(value.get("color") or "#7f8997")
            if not key or not name or key in keys:
                raise ValueError("每个状态都需要唯一标识和名称")
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("请选择有效的状态颜色")
            keys.add(key)
            normalized.append((
                project_id, key, name, color, index * 10, int(bool(value.get("is_terminal"))),
            ))
        if not normalized:
            raise ValueError("至少保留一个有效状态")
        if replacement is not None and replacement not in keys:
            raise ValueError("替代状态必须是继续保留的状态")
        with self.database.transaction() as connection:
            placeholders = ",".join("?" for _ in keys)
            selection = (project_id, *sorted(keys))
            removed_in_use = connection.execute(
                f"SELECT 1 FROM assets WHERE project_id = ? AND status <> '' AND status NOT IN ({placeholders}) LIMIT 1",
                selection,
            ).fetchone()
            if removed_in_use and not replacement:
                raise ValueError("被移除的状态仍有素材使用，请先选择替代状态")
            connection.execute("DELETE FROM project_statuses WHERE project_id = ?", (project_id,))
            connection.executemany(
                """INSERT INTO project_statuses(project_id, key, name, color, sort_order, is_terminal)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                normalized,
            )
            if replacement:
                connection.execute(
                    f"""UPDATE assets SET status = ?, updated_at = ? WHERE project_id = ?
                        AND status <> '' AND status NOT IN ({placeholders})""",
                    (replacement, utc_now(), *selection),
                )
        return self.list_statuses(project_id)

    @staticmethod
    def _version_snapshot(file: dict[str, Any]) -> tuple[Any, ...]:
        return (
            int(file["id"]),
            str(file.get("name") or ""),
            str(file.get("mime_type") or ""),
            str(file.get("kind") or "other"),
            int(file.get("size") or 0),
            file.get("duration"),
            file.get("width"),
            file.get("height"),
        )

    def create_asset(
        self,
        project_id: int,
        file: dict[str, Any],
        folder_id: int | None,
        title: str,
        user_id: int | None,
    ) -> dict[str, Any]:
        if folder_id is not None and not self.database.fetchone(
            "SELECT id FROM project_folders WHERE id = ? AND project_id = ?",
            (folder_id, project_id),
        ):
            raise ValueError("项目文件夹不存在")
        now = utc_now()
        with self.database.transaction() as connection:
            asset_id = self._insert_asset(connection, project_id, file, folder_id, title, user_id, now)
        return self.asset_detail(asset_id) or {}

    def _insert_asset(self, connection, project_id, file, folder_id, title, user_id, now,
                      *, description="", rating=0, tags=None) -> int:
        initial = connection.execute(
            "SELECT key FROM project_statuses WHERE project_id = ? ORDER BY sort_order, id LIMIT 1", (project_id,),
        ).fetchone()
        cursor = connection.execute(
            """INSERT INTO assets(project_id, folder_id, title, description, rating, status, created_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (project_id, folder_id, title.strip()[:240] or file["name"], description[:4000], rating,
             initial["key"] if initial else "draft", user_id, now, now),
        )
        asset_id = int(cursor.lastrowid)
        version = connection.execute(
            """INSERT INTO asset_versions(
               asset_id, file_id, version_number, label, file_name, mime_type, kind, size,
               duration, width, height, created_by, created_at)
               VALUES (?, ?, 1, '初始版本', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (asset_id, *self._version_snapshot(file), user_id, now),
        )
        connection.execute("UPDATE assets SET cover_version_id = ? WHERE id = ?", (version.lastrowid, asset_id))
        if tags:
            connection.executemany(
                "INSERT INTO project_asset_tags(asset_id, tag_key, name) VALUES (?, ?, ?)",
                ((asset_id, key, name) for key, name in tags.items()),
            )
        return asset_id

    def import_asset(
        self, project_id: int, file: dict[str, Any], user_id: int | None, title: str,
        *, folder_paths: list[tuple[str, ...]] | None = None, description: str = "", rating: int = 0,
        tags: list[str] | None = None, colors: list[str] | None = None, base_folder_id: int | None = None,
    ) -> list[int]:
        now = utc_now()
        normalized = normalize_project_tags(tags or [])
        with self.database.transaction() as connection:
            if base_folder_id is not None and not connection.execute(
                "SELECT id FROM project_folders WHERE id = ? AND project_id = ?", (base_folder_id, project_id),
            ).fetchone():
                raise ValueError("目标文件夹不存在或不属于当前项目")
            if connection.execute(
                """SELECT 1 FROM asset_versions av JOIN assets a ON a.id = av.asset_id
                   WHERE a.project_id = ? AND av.file_id = ? LIMIT 1""",
                (project_id, file["id"]),
            ).fetchone():
                return []
            return self._insert_imported_asset(connection, project_id, file, user_id, title, now,
                                               folder_paths or [()], {(): base_folder_id},
                                               description, rating, normalized, colors)

    @staticmethod
    def _import_folder(connection, project_id, folders, path, now):
        for length in range(1, len(path) + 1):
            part = path[:length]
            if part in folders:
                continue
            parent = folders[part[:-1]]
            row = connection.execute(
                "SELECT id FROM project_folders WHERE project_id=? AND parent_id IS ? AND name=?",
                (project_id, parent, part[-1]),
            ).fetchone()
            folders[part] = row["id"] if row else connection.execute(
                "INSERT INTO project_folders(project_id,parent_id,name,created_at,updated_at) VALUES (?,?,?,?,?)",
                (project_id, parent, part[-1], now, now),
            ).lastrowid
        return folders[path]

    def _insert_imported_asset(self, connection, project_id, file, user_id, title, now, paths,
                               folders, description, rating, tags, colors):
        added = []
        for path in dict.fromkeys(paths):
            folder_id = self._import_folder(connection, project_id, folders, path, now)
            asset_id = self._insert_asset(connection, project_id, file, folder_id, title, user_id, now,
                                          description=description, rating=rating, tags=tags)
            if colors:
                connection.execute("INSERT INTO asset_palettes(asset_id, colors_json) VALUES (?,?)",
                                   (asset_id, json.dumps(colors)))
            added.append(asset_id)
        return added

    def import_eagle_package(
        self, project_id: int, user_id: int | None, parent_id: int | None, source_key: str,
        name: str, declared: list[tuple[str, ...]], items: list[tuple[dict, EagleAsset | None]],
        cancelled: Callable[[], bool],
    ) -> int:
        if not items:
            raise ValueError("Eagle 素材包中没有可导入的原件")
        now = utc_now()
        with self.database.transaction() as connection:
            if user_id is not None:
                user = self.database.get_user(user_id)
                if not user or not user["enabled"] or self.access_role(
                    project_id, user_id, user["role"] in {"admin", "owner"}
                ) not in EDIT_ROLES:
                    raise PermissionError("需要项目编辑权限")
            if parent_id is not None and not connection.execute(
                "SELECT id FROM project_folders WHERE id=? AND project_id=?", (parent_id, project_id),
            ).fetchone():
                raise ValueError("导入目标文件夹已移除")
            existing = {row[0] for row in connection.execute(
                """SELECT DISTINCT v.file_id FROM asset_versions v JOIN assets a ON a.id=v.asset_id
                   WHERE a.project_id=? AND v.file_id IS NOT NULL""", (project_id,),
            )}
            owned = connection.execute(
                """SELECT f.id, f.parent_id FROM project_eagle_imports e
                   JOIN project_folders f ON f.id=e.folder_id WHERE e.project_id=? AND e.source_key=?""",
                (project_id, source_key),
            ).fetchone()
            # Old imports put assets directly in the chosen folder. Leave that layout intact on retry.
            legacy = not owned and any(file["id"] in existing for file, _ in items)
            if all(file["id"] in existing for file, _ in items):
                return 0
            if owned:
                if owned["parent_id"] != parent_id:
                    raise ValueError("已导入的素材包文件夹已移动，请检查目标位置")
                root = owned["id"]
            elif legacy:
                root = parent_id
            else:
                if connection.execute(
                    "SELECT 1 FROM project_folders WHERE project_id=? AND parent_id IS ? AND name=? COLLATE NOCASE",
                    (project_id, parent_id, name),
                ).fetchone():
                    raise ValueError("目标位置已有同名文件夹，请更换导入位置或给素材包改名")
                root = connection.execute(
                    "INSERT INTO project_folders(project_id,parent_id,name,created_at,updated_at) VALUES (?,?,?,?,?)",
                    (project_id, parent_id, name, now, now),
                ).lastrowid
                connection.execute("INSERT INTO project_eagle_imports(project_id, source_key, folder_id) VALUES (?,?,?)",
                                   (project_id, source_key, root))
            folders = {(): root}
            if not legacy:
                roots = {path[0] for path in declared if path}
                if len(roots) == 1:
                    exported_root = roots.pop()
                    if exported_root.casefold() == name.casefold():
                        folders[(exported_root,)] = root
                for path in declared:
                    if cancelled():
                        raise InterruptedError
                    self._import_folder(connection, project_id, folders, path, now)
            added = 0
            for file, entry in items:
                if cancelled():
                    raise InterruptedError
                if file["id"] in existing:
                    continue
                added += len(self._insert_imported_asset(
                    connection, project_id, file, user_id, entry.title if entry else file["name"], now,
                    entry.folder_paths if entry else [()], folders, entry.description if entry else "",
                    entry.rating if entry else 0, normalize_project_tags(entry.tags) if entry else {},
                    entry.colors if entry else None,
                ))
            if cancelled():
                raise InterruptedError
            return added

    def add_version(
        self,
        asset_id: int,
        file: dict[str, Any],
        label: str,
        notes: str,
        user_id: int | None,
        request_key: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.database.transaction() as connection:
            asset = connection.execute("SELECT project_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("素材不存在")
            if request_key:
                payload = json.dumps([file["id"], label.strip(), notes.strip(), user_id])
                payload_hash = hashlib.sha256(payload.encode()).digest()
                saved = connection.execute(
                    "SELECT version_id, payload_hash FROM asset_version_submissions WHERE asset_id = ? AND request_key = ?",
                    (asset_id, request_key),
                ).fetchone()
                if saved:
                    if saved["payload_hash"] != payload_hash:
                        raise ValueError("上一次添加已完成，请在版本列表核对后再编辑或添加")
                    return {**self.version(saved["version_id"]), "replayed": True}
            current = connection.execute(
                "SELECT COALESCE(MAX(version_number), 0) AS number FROM asset_versions WHERE asset_id = ?",
                (asset_id,),
            ).fetchone()
            version_number = int(current["number"] or 0) + 1
            cursor = connection.execute(
                """INSERT INTO asset_versions(
                   asset_id, file_id, version_number, label, notes, file_name, mime_type, kind, size,
                   duration, width, height, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    asset_id,
                    *self._version_snapshot(file)[:1],
                    version_number,
                    label.strip() or f"版本 {version_number}",
                    notes.strip(),
                    *self._version_snapshot(file)[1:],
                    user_id,
                    now,
                ),
            )
            version_id = int(cursor.lastrowid)
            if request_key:
                connection.execute(
                    "INSERT INTO asset_version_submissions(asset_id, request_key, payload_hash, version_id) VALUES (?, ?, ?, ?)",
                    (asset_id, request_key, payload_hash, version_id),
                )
            connection.execute(
                "UPDATE assets SET cover_version_id = ?, updated_at = ? WHERE id = ?",
                (version_id, now, asset_id),
            )
            connection.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (now, int(asset["project_id"])),
            )
        return self.version(version_id) or {}

    def version(self, version_id: int) -> dict[str, Any] | None:
        version = self.database.fetchone(
            """SELECT av.*, cp.fps AS paired_fps, cp.frames AS paired_frames, substr(cp.proxy_path,-28,24) AS pair_key, f.library_id, f.relative_path, f.status AS index_status, f.metadata_json,
               COALESCE(NULLIF(f.manual_caption, ''), f.ai_caption, '') AS caption
               FROM asset_versions av LEFT JOIN files f ON f.id = av.file_id LEFT JOIN camera_review_pairs cp ON cp.version_id=av.id AND cp.proxy_path=av.proxy_path WHERE av.id = ?""",
            (version_id,),
        )
        if not version:
            return None
        version["frame_rate"] = _version_rate(version)
        return version

    def update_version(self, version_id: int, changes: dict[str, Any]) -> None:
        with self.database.transaction() as connection:
            version = connection.execute("SELECT * FROM asset_versions WHERE id = ?", (version_id,)).fetchone()
            if not version:
                raise ValueError("版本不存在")
            asset_id = version["asset_id"]
            if changes.get("archived") is True and not version["archived_at"]:
                alternative = connection.execute(
                    """SELECT id FROM asset_versions WHERE asset_id = ? AND archived_at IS NULL AND id != ?
                       ORDER BY COALESCE(sort_order, version_number) DESC LIMIT 1""",
                    (asset_id, version_id),
                ).fetchone()
                if not alternative:
                    raise ValueError("请至少保留一个可用版本")
                pinned = connection.execute(
                    """SELECT sl.expires_at FROM share_links sl JOIN share_options so ON so.share_id = sl.id
                       WHERE sl.asset_id = ? AND sl.enabled = 1 AND json_extract(so.options_json, '$.version_id') = ?""",
                    (asset_id, version_id),
                )
                now = datetime.now(timezone.utc)
                if any(share_expires_in_ms(row["expires_at"], now) != 0 for row in pinned):
                    raise ValueError("这个版本有生效中的交付链接，请先关闭链接")
                connection.execute(
                    "UPDATE assets SET cover_version_id = ? WHERE id = ? AND cover_version_id = ?",
                    (alternative["id"], asset_id, version_id),
                )
            label = changes.get("label", version["label"])
            notes = changes.get("notes", version["notes"])
            archived = version["archived_at"]
            if "archived" in changes:
                archived = (archived or utc_now()) if changes["archived"] else None
            connection.execute(
                "UPDATE asset_versions SET label = ?, notes = ?, archived_at = ? WHERE id = ?",
                (label, notes, archived, version_id),
            )
            if changes.get("make_current"):
                if archived:
                    raise ValueError("请先恢复这个版本")
                connection.execute("UPDATE assets SET cover_version_id = ? WHERE id = ?", (version_id, asset_id))
            connection.execute("UPDATE assets SET updated_at = ? WHERE id = ?", (utc_now(), asset_id))

    def reorder_versions(self, asset_id: int, ordered_ids: list[int], expected_order: list[int] | None = None) -> None:
        with self.database.transaction() as connection:
            versions = connection.execute(
                """SELECT id FROM asset_versions WHERE asset_id = ? AND archived_at IS NULL
                   ORDER BY COALESCE(sort_order, version_number) DESC, version_number DESC""", (asset_id,),
            ).fetchall()
            current = [v["id"] for v in versions]
            if expected_order is not None and expected_order != current:
                raise ValueError("其他成员已调整版本，请刷新后重新排序")
            if len(current) != len(ordered_ids) or set(current) != set(ordered_ids):
                raise ValueError("版本列表已有变动，请刷新后重新排序")
            connection.executemany(
                "UPDATE asset_versions SET sort_order = ? WHERE id = ?",
                ((len(ordered_ids) - index, version_id) for index, version_id in enumerate(ordered_ids)),
            )

    def list_assets(
        self,
        project_id: int,
        folder_id: int | None = None,
        status: str = "",
        query: str = "",
        limit: int = 100,
        offset: int = 0,
        *,
        kind: str = "",
        min_rating: int | None = None,
        min_short_edge: int | None = None,
        min_duration: float | None = None,
        max_duration: float | None = None,
        tags: list[str] | None = None,
        sort: str = "updated",
        include_tags: bool = False,
        asset_ids: list[int] | None = None,
        recursive_folder: bool = False,
        folder_selection: tuple[list[int], list[int]] | None = None,
        file_filters: ProjectFileFilters | None = None,
        external_comments_only: bool = False,
        reviewer_vote: tuple[int, str] | None = None,
        pick: str = "",
        loaded_ids: list[int] | None = None,
        selection_only: bool = False,
    ) -> dict[str, Any]:
        clauses = ["a.project_id = ?"]
        params: list[Any] = [project_id]
        if asset_ids is not None:
            if not asset_ids:
                return {"total": 0, "items": []}
            clauses.append(f"a.id IN ({','.join('?' for _ in asset_ids)})")
            params.extend(asset_ids)
        if folder_id is not None and recursive_folder:
            folder_selection = ([folder_id], [])
        if folder_selection is not None:
            roots, separate_assets = folder_selection
            if not roots:
                return {"total": 0, "items": []}
            slots = ",".join("?" for _ in roots)
            in_folders = f"""a.folder_id IN (
                WITH RECURSIVE tree(id) AS (
                    SELECT id FROM project_folders WHERE project_id = ? AND id IN ({slots})
                    UNION SELECT f.id FROM project_folders f JOIN tree t ON f.parent_id = t.id WHERE f.project_id = ?
                ) SELECT id FROM tree
            )"""
            params.extend([project_id, *roots, project_id])
            if separate_assets:
                slots = ",".join("?" for _ in separate_assets)
                in_folders = f"({in_folders} OR a.id IN ({slots}))"
                params.extend(separate_assets)
            clauses.append(in_folders)
        elif folder_id is not None:
            clauses.append("a.folder_id = ?")
            params.append(folder_id)
        if status:
            clauses.append("a.status = ?")
            params.append(status)
        if query.strip():
            clauses.append(
                """(a.title LIKE ? ESCAPE '\\' OR a.description LIKE ? ESCAPE '\\'
                   OR av.file_name LIKE ? ESCAPE '\\' OR (f.id NOT IN (SELECT file_id FROM excluded_project_files) AND COALESCE(f.ai_caption, '') LIKE ? ESCAPE '\\')
                   OR COALESCE(f.manual_caption, '') LIKE ? ESCAPE '\\')"""
            )
            escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.extend([f"%{escaped}%"] * 5)
        if kind:
            clauses.append("av.kind = ?")
            params.append(kind)
        if min_rating is not None:
            if file_filters and file_filters.max_rating is not None and min_rating > file_filters.max_rating:
                raise ValueError("最低评级不能高于最高评级")
            clauses.append("a.rating >= ?")
            params.append(min_rating)
        duration_sql = "COALESCE(NULLIF(av.duration, 0), f.duration)"
        if min_short_edge is not None:
            clauses.append("MIN(COALESCE(NULLIF(av.width, 0), f.width), COALESCE(NULLIF(av.height, 0), f.height)) >= ?")
            params.append(min_short_edge)
        if min_duration is not None:
            clauses.append(f"{duration_sql} >= ?")
            params.append(min_duration)
        if max_duration is not None:
            clauses.append(f"{duration_sql} <= ?")
            params.append(max_duration)
        if file_filters is not None:
            file_filters.normalized().apply(clauses, params, external_comments_only=external_comments_only)
        for key in normalize_project_tags(tags or []):
            clauses.append("EXISTS (SELECT 1 FROM project_asset_tags t WHERE t.asset_id = a.id AND t.tag_key = ?)")
            params.append(key)
        where = " AND ".join(clauses)
        source = f"""FROM assets a
                LEFT JOIN asset_versions av ON {CURRENT_COVER}
                LEFT JOIN files f ON f.id = av.file_id"""
        order_by = {"name": "a.title COLLATE NOCASE, a.id",
                    "rating": "a.rating DESC, a.id", "rating_asc": "a.rating, a.id",
                    }.get(sort, "a.updated_at DESC, a.id DESC")
        with self.database.connect() as connection:
            # Keep totals, the page and its tags on one read snapshot.
            connection.execute("BEGIN")
            progress = {}
            if reviewer_vote:
                # Derive counts from exactly the same share/smart-folder scope as this page.
                # Never expose a different visitor's rating or the project's team score.
                source += """ LEFT JOIN reviewer_votes mine ON mine.asset_id=a.id
                              AND mine.share_id=? AND mine.reviewer=?"""
                params = [*reviewer_vote, *params]
                counts = [0] * 6
                for value, count in connection.execute(
                    f"SELECT COALESCE(mine.rating,0), count(*) {source} WHERE {where} GROUP BY 1", params
                ):
                    counts[value] = count
                progress = {"pick_counts": counts}
                if pick:
                    where += " AND " + {"unrated": "COALESCE(mine.rating,0)=0",
                                        "rated": "mine.rating>0", "4": "mine.rating>=4",
                                        "5": "mine.rating=5"}[pick]
                    if loaded_ids:
                        where += " AND a.id NOT IN (SELECT value FROM json_each(?))"
                        params.append(json.dumps(loaded_ids))
            total = connection.execute(f"SELECT COUNT(*) {source} WHERE {where}", params).fetchone()[0]
            if selection_only:
                # Take the whole selection in one snapshot. Never act on a truncated page.
                if total > 500:
                    raise ValueError("一次最多选择 500 项素材，请缩小筛选范围")
                ids = [row[0] for row in connection.execute(
                    f"SELECT a.id {source} WHERE {where} ORDER BY {order_by}", params,
                )]
                return {"total": total, "asset_ids": ids}
            rows = [dict(row) for row in connection.execute(
                f"""SELECT a.*, av.id AS version_id, av.version_number, av.file_id, av.file_name,
                av.mime_type, av.kind, av.size, {duration_sql} AS duration,
                COALESCE(NULLIF(av.width, 0), f.width) AS width,
                COALESCE(NULLIF(av.height, 0), f.height) AS height, av.proxy_status,
                f.library_id, f.relative_path, f.mtime_ns, f.status AS index_status,
                COALESCE(NULLIF(f.manual_caption, ''), f.ai_caption, '') AS caption,
                u.display_name AS assignee_name,
                (SELECT COUNT(*) FROM asset_versions allv WHERE allv.asset_id = a.id AND allv.archived_at IS NULL) AS version_count,
                (SELECT COUNT(*) FROM review_comments rc WHERE rc.asset_id = a.id AND rc.resolved = 0
                 AND rc.parent_id IS NULL) AS open_comment_count
                {source}
                LEFT JOIN users u ON u.id = a.assignee_id
                WHERE {where} ORDER BY {order_by} LIMIT ? OFFSET ?""",
                [*params, max(1, min(200, limit)), max(0, offset)],
            )]
            if include_tags and rows:
                by_id = {row["id"]: row for row in rows}
                for row in rows:
                    row["tags"] = []
                slots = ",".join("?" for _ in by_id)
                for tag in connection.execute(
                    f"SELECT asset_id, name FROM project_asset_tags WHERE asset_id IN ({slots}) ORDER BY tag_key",
                    tuple(by_id),
                ):
                    by_id[tag["asset_id"]]["tags"].append(tag["name"])
        return {"total": total, "items": rows, **progress}

    def asset_creators(self, project_id: int) -> list[dict[str, Any]]:
        return self.database.fetchall(
            """SELECT DISTINCT COALESCE(a.created_by, 0) AS id,
                   COALESCE(NULLIF(u.display_name, ''), u.username, '未署名') AS name
               FROM assets a LEFT JOIN users u ON u.id = a.created_by
               WHERE a.project_id = ? ORDER BY name, id""", (project_id,),
        )

    def asset_status_counts(self, project_id: int) -> dict[str, int]:
        rows = self.database.fetchall(
            "SELECT status, COUNT(*) AS count FROM assets WHERE project_id = ? GROUP BY status", (project_id,),
        )
        return {row["status"]: row["count"] for row in rows}

    def asset_tag_options(self, project_id: int, asset_id: int, query: str, after: str, limit: int) -> dict[str, Any]:
        term = " ".join(query.split())
        key = term.casefold()
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            assigned = [dict(row) for row in connection.execute(
                "SELECT tag_key, name FROM project_asset_tags WHERE asset_id=? ORDER BY tag_key", (asset_id,),
            )]
            rows = [dict(row) for row in connection.execute(
                """SELECT tag_key, name FROM project_tags WHERE project_id=? AND tag_key>?
                   AND instr(tag_key, ?)>0 ORDER BY tag_key LIMIT ?""", (project_id, after, key, limit + 1),
            )]
            new_name = None
            if term and len(term) <= 40 and "," not in term and "，" not in term:
                if not connection.execute("SELECT 1 FROM project_tags WHERE project_id=? AND tag_key=?",
                                          (project_id, key)).fetchone():
                    new_name = term
        return {"assigned": assigned, "items": rows[:limit], "new_name": new_name,
                "next_cursor": rows[limit - 1]["tag_key"] if len(rows) > limit else None}

    def smart_folders(self, project_id: int) -> list[dict[str, Any]]:
        rows = self.database.fetchall(
            "SELECT id, name, filters_json FROM project_smart_folders WHERE project_id = ? ORDER BY name, id", (project_id,),
        )
        return [{"id": row["id"], "name": row["name"], "filters": json.loads(row["filters_json"])} for row in rows]

    def smart_folder(self, project_id: int, folder_id: int) -> dict[str, Any] | None:
        row = self.database.fetchone(
            "SELECT filters_json FROM project_smart_folders WHERE project_id = ? AND id = ?", (project_id, folder_id),
        )
        if not row:
            return None
        rules = json.loads(row["filters_json"])
        media = {key: rules.pop(key) for key in ProjectFileFilters.model_fields if key in rules}
        if media:
            rules["file_filters"] = ProjectFileFilters.model_validate(media)
        return rules

    def batch_update_assets(
        self, project_id: int, asset_ids: list[int], status: str | None, names: list[str],
        *, rating: int | None = None, remove_tags: list[str] | None = None, move: bool = False,
        folder_id: int | None = None, assign: bool = False, assignee_id: int | None = None,
    ) -> int:
        asset_ids = list(dict.fromkeys(asset_ids))
        tags = normalize_project_tags(names)
        removed = normalize_project_tags(remove_tags or [])
        if rating is not None and not 0 <= rating <= 5:
            raise ValueError("评分必须在 0 到 5 之间")
        if not move and not assign and status is None and rating is None and not tags and not removed:
            raise ValueError("请填写至少一项素材修改")
        if tags.keys() & removed.keys():
            raise ValueError("同一个标签不能同时添加和移除")
        slots = ",".join("?" for _ in asset_ids)
        now = utc_now()
        updated = 0
        with self.database.transaction() as connection:
            rows = connection.execute(
                f"SELECT id, status, rating, folder_id, assignee_id FROM assets WHERE project_id = ? AND id IN ({slots})",
                [project_id, *asset_ids],
            ).fetchall()
            if len(rows) != len(asset_ids):
                raise ValueError("部分素材已移除或不属于当前项目，请刷新后重选")
            if assign and assignee_id is not None and not connection.execute(
                """SELECT 1 FROM project_members pm JOIN users u ON u.id = pm.user_id
                   WHERE pm.project_id = ? AND pm.user_id = ? AND u.enabled = 1""", (project_id, assignee_id),
            ).fetchone():
                raise ValueError("负责人不是可用的项目成员，请刷新后重选")
            if status and not connection.execute(
                "SELECT 1 FROM project_statuses WHERE project_id = ? AND key = ?", (project_id, status),
            ).fetchone():
                raise ValueError("素材状态不存在")
            if move and folder_id is not None and not connection.execute(
                "SELECT 1 FROM project_folders WHERE id = ? AND project_id = ?", (folder_id, project_id),
            ).fetchone():
                raise ValueError("目标文件夹不属于当前项目")
            for row in rows:
                asset_id = row["id"]
                added = connection.executemany(
                    """INSERT INTO project_asset_tags(asset_id, tag_key, name) VALUES (?, ?, ?)
                       ON CONFLICT(asset_id, tag_key) DO NOTHING""",
                    ((asset_id, key, name) for key, name in tags.items()),
                ).rowcount if tags else 0
                deleted = connection.executemany(
                    "DELETE FROM project_asset_tags WHERE asset_id = ? AND tag_key = ?",
                    ((asset_id, key) for key in removed),
                ).rowcount if removed else 0
                target = status if status is not None else row["status"]
                target_folder = folder_id if move else row["folder_id"]
                target_rating = row["rating"] if rating is None else rating
                owner = assignee_id if assign else row["assignee_id"]
                fields = (target, target_rating, target_folder, owner)
                if added or deleted or fields != (row["status"], row["rating"], row["folder_id"], row["assignee_id"]):
                    connection.execute(
                        "UPDATE assets SET status = ?, rating = ?, folder_id = ?, assignee_id = ?, updated_at = ? WHERE id = ?",
                        (*fields, now, asset_id),
                    )
                    updated += 1
        return updated

    def asset_detail(self, asset_id: int) -> dict[str, Any] | None:
        asset = self.database.fetchone(
            """SELECT a.*, p.name AS project_name, u.display_name AS assignee_name,
               creator.display_name AS creator_name
               FROM assets a JOIN projects p ON p.id = a.project_id
               LEFT JOIN users u ON u.id = a.assignee_id
               LEFT JOIN users creator ON creator.id = a.created_by WHERE a.id = ?""",
            (asset_id,),
        )
        if not asset:
            return None
        versions = self.database.fetchall(
            """SELECT av.*, cp.fps AS paired_fps, cp.frames AS paired_frames, substr(cp.proxy_path,-28,24) AS pair_key, f.library_id, f.relative_path, f.status AS index_status,
               f.metadata_json,
               COALESCE(NULLIF(f.manual_caption, ''), f.ai_caption, '') AS caption
               FROM asset_versions av LEFT JOIN files f ON f.id = av.file_id LEFT JOIN camera_review_pairs cp ON cp.version_id=av.id AND cp.proxy_path=av.proxy_path
               WHERE av.asset_id = ? AND av.archived_at IS NULL
               ORDER BY COALESCE(av.sort_order, av.version_number) DESC, av.version_number DESC""",
            (asset_id,),
        )
        for version in versions:
            version["frame_rate"] = _version_rate(version)
        comments = self.database.fetchall(
            """SELECT rc.*, u.display_name, u.username FROM review_comments rc
               LEFT JOIN users u ON u.id = rc.user_id WHERE rc.asset_id = ?
               ORDER BY rc.created_at, rc.id""",
            (asset_id,),
        )
        self._with_attachments(comments)
        for comment in comments:
            comment["drawing"] = self._loads(comment.pop("drawing_json", "[]"), [])
        asset["versions"] = versions
        # An Eagle import describes the asset; measured swatches follow the current cover.
        palette = self.database.fetchone(f"""SELECT ap.colors_json AS imported, pc.palette_json AS measured
            FROM assets a LEFT JOIN asset_palettes ap ON ap.asset_id = a.id
            LEFT JOIN asset_versions av ON {CURRENT_COVER} LEFT JOIN files f ON f.id = av.file_id
            LEFT JOIN file_colors pc ON {CURRENT_PALETTE} AND f.status <> 'missing'
            WHERE a.id = ?""", (asset_id,)) or {}
        asset["imported_colors"] = self._loads(palette.get("imported"), [])
        asset["cover_colors"] = list(self._loads(palette.get("measured"), {}).values())
        asset["colors"] = asset["imported_colors"] or asset["cover_colors"]
        asset["archived_versions"] = self.database.fetchall(
            """SELECT id, version_number, label, file_name, archived_at FROM asset_versions
               WHERE asset_id = ? AND archived_at IS NOT NULL ORDER BY archived_at DESC, id DESC""",
            (asset_id,),
        )
        asset["comments"] = comments
        return asset

    def _with_attachments(self, comments: list[dict[str, Any]]) -> None:
        comment_ids = [int(comment["id"]) for comment in comments]
        if not comment_ids:
            return
        placeholders = ",".join("?" for _ in comment_ids)
        rows = self.database.fetchall(
            f"""SELECT comment_id, name, original_name, mime, size_bytes, created_at, upload_key AS upload_id
                FROM comment_attachments WHERE comment_id IN ({placeholders})
                ORDER BY created_at, name""",
            comment_ids,
        )
        grouped: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(int(row["comment_id"]), []).append(row)
        for comment in comments:
            comment["attachments"] = grouped.get(int(comment["id"]), [])

    def add_comment_attachment(
        self,
        comment_id: int,
        name: str,
        original_name: str,
        mime: str,
        size_bytes: int,
        upload_key: str | None = None,
        content_hash: str | None = None,
        *, guest_share: dict | None = None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            _check_guest_write(connection, guest_share)
            if upload_key:
                previous = connection.execute(
                    """SELECT name, original_name, mime, size_bytes, content_hash FROM comment_attachments
                       WHERE comment_id = ? AND upload_key = ?""", (comment_id, upload_key),
                ).fetchone()
                if previous:
                    if previous["original_name"] != original_name[:240] or previous["content_hash"] != content_hash:
                        raise ValueError("此上传记录已用于另一份附件")
                    return {"comment_id": comment_id, "name": previous["name"], "original_name": original_name,
                            "mime": previous["mime"], "size_bytes": previous["size_bytes"]}
            count = connection.execute(
                "SELECT COUNT(*) FROM comment_attachments WHERE comment_id = ?", (comment_id,),
            ).fetchone()[0]
            if count >= settings.comment_attachment_max_per_comment:
                raise ValueError(f"单条评论最多允许 {settings.comment_attachment_max_per_comment} 个附件")
            connection.execute(
                """INSERT INTO comment_attachments(comment_id, name, original_name, mime, size_bytes,
                                                   upload_key, content_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (comment_id, name, original_name[:240], mime, size_bytes, upload_key, content_hash, utc_now()),
            )
        return {
            "comment_id": comment_id,
            "name": name,
            "original_name": original_name,
            "mime": mime,
            "size_bytes": int(size_bytes),
        }

    def project_attachment_names(self, project_id: int) -> list[str]:
        rows = self.database.fetchall(
            """SELECT ca.name FROM comment_attachments ca
               JOIN review_comments rc ON rc.id = ca.comment_id
               JOIN assets a ON a.id = rc.asset_id WHERE a.project_id = ?""",
            (project_id,),
        )
        return [str(row["name"]) for row in rows]

    def delete_comment(self, comment_id: int) -> list[str]:
        with self.database.transaction() as connection:
            if connection.execute("SELECT 1 FROM review_comments WHERE parent_id = ?", (comment_id,)).fetchone():
                raise ValueError("已有回复的审阅意见可标记解决")
            rows = connection.execute("SELECT name FROM comment_attachments WHERE comment_id = ?", (comment_id,)).fetchall()
            connection.execute("DELETE FROM review_comments WHERE id = ?", (comment_id,))
            return [str(row["name"]) for row in rows]

    def update_asset(self, asset_id: int, values: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
        allowed = {
            "title": str(values.get("title") or "").strip()[:240],
            "description": str(values.get("description") or "").strip()[:4000],
            "status": str(values.get("status", "draft"))[:40],
            "rating": max(0, min(5, int(values.get("rating") or 0))),
            "folder_id": int(values["folder_id"]) if values.get("folder_id") is not None else None,
            "assignee_id": int(values["assignee_id"]) if values.get("assignee_id") is not None else None,
        }
        if partial:
            allowed = {key: value for key, value in allowed.items() if key in values}
            if not allowed or ("title" in allowed and not allowed["title"]):
                raise ValueError("请填写需要修改的素材信息")

        with self.database.transaction() as connection:
            asset = connection.execute("SELECT project_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("素材不存在")
            project = asset["project_id"]
            if allowed.get("folder_id") is not None and not connection.execute(
                "SELECT 1 FROM project_folders WHERE id = ? AND project_id = ?", (allowed["folder_id"], project),
            ).fetchone():
                raise ValueError("项目文件夹不存在")
            if allowed.get("status") and not connection.execute(
                "SELECT 1 FROM project_statuses WHERE project_id = ? AND key = ?", (project, allowed["status"]),
            ).fetchone():
                raise ValueError("素材状态不存在")
            if allowed.get("assignee_id") is not None:
                member = connection.execute(
                    """SELECT u.enabled FROM project_members pm JOIN users u ON u.id = pm.user_id
                       WHERE pm.project_id = ? AND pm.user_id = ?""",
                    (project, allowed["assignee_id"]),
                ).fetchone()
                if not member:
                    raise ValueError("负责人不是项目成员")
                if not member["enabled"]:
                    raise ValueError("负责人账号已停用，请刷新后重选")
            columns = ", ".join(f"{key} = ?" for key in allowed)
            connection.execute(f"UPDATE assets SET {columns}, updated_at = ? WHERE id = ?",
                               (*allowed.values(), utc_now(), asset_id))
        return self.asset_detail(asset_id) or {}

    def delete_asset(self, asset_id: int) -> None:
        self.database.execute("DELETE FROM assets WHERE id = ?", (asset_id,))

    def edit_published_fields(self, project_id: int, asset_id: int, values: dict[str, Any],
                              *, guest_share: dict | None = None, reviewer="", reviewer_name="") -> None:
        with self.database.transaction() as connection:
            _check_guest_write(connection, guest_share, values)
            asset = connection.execute(
                "SELECT description, status, rating FROM assets WHERE id = ? AND project_id = ?", (asset_id, project_id),
            ).fetchone()
            if not asset:
                raise ValueError("素材已移出分享")
            changes = dict(asset) | values
            if guest_share and reviewer and "rating" in values:
                sid = guest_share["id"]
                connection.execute("""INSERT INTO reviewer_votes VALUES(?,?,?,?,?,?)
                    ON CONFLICT(share_id,asset_id,reviewer) DO UPDATE SET rating=excluded.rating,
                    display_name=excluded.display_name,updated_at=excluded.updated_at""",
                    (sid, asset_id, reviewer, reviewer_name or "访客", values["rating"], utc_now()))
                changes["rating"] = connection.execute("""SELECT coalesce(cast(round(avg(rating)) as integer),0)
                    FROM reviewer_votes WHERE share_id=? AND asset_id=? AND rating>0""", (sid, asset_id)).fetchone()[0]
            if values.get("status") and not connection.execute(
                "SELECT 1 FROM project_statuses WHERE project_id = ? AND key = ?", (project_id, changes["status"]),
            ).fetchone():
                raise ValueError("素材状态不存在")
            connection.execute(
                "UPDATE assets SET description = ?, status = ?, rating = ?, updated_at = ? WHERE id = ?",
                (changes["description"], changes["status"], changes["rating"], utc_now(), asset_id),
            )

            if guest_share is not None and not reviewer and "rating" in values:
                connection.execute(
                    """INSERT INTO share_ratings(share_id,asset_id,rating,updated_at) VALUES(?,?,?,?)
                       ON CONFLICT(share_id,asset_id) DO UPDATE
                       SET rating=excluded.rating,updated_at=excluded.updated_at""",
                    (guest_share["id"], asset_id, values["rating"], utc_now()),
                )

    def share_ratings(self, project_id, share_id, minimum, maximum, limit, offset, *,
                      by_asset=False, minimum_votes=1, minimum_average=0, asset_id=None):
        source = """FROM (
            SELECT asset_id,share_id,rating,updated_at,display_name||' · '||substr(reviewer,1,6) voter
                FROM reviewer_votes WHERE share_id=?
            UNION ALL SELECT asset_id,share_id,rating,updated_at,'旧版共用' FROM share_ratings WHERE share_id=?
            ) r JOIN assets a ON a.id=r.asset_id
            JOIN share_links s ON s.id=r.share_id AND s.project_id=a.project_id
            WHERE a.project_id=? AND r.share_id=?"""
        params = (share_id, share_id, project_id, share_id)
        with self.database.connect() as conn:
            conn.execute("BEGIN")
            if by_asset:
                # Apply thresholds after counting every current, non-cleared vote.
                # Filtering individual votes first would artificially inflate the average.
                grouped = """SELECT a.id, a.title, a.rating AS project_rating,
                    max(r.updated_at) AS updated_at, count(*) AS votes, avg(r.rating) AS mean,
                    sum(r.rating=5) AS stars5, sum(r.rating=4) AS stars4, sum(r.rating=3) AS stars3,
                    sum(r.rating=2) AS stars2, sum(r.rating=1) AS stars1 """ + source + """
                    AND r.rating>0 GROUP BY a.id
                    HAVING count(*)>=? AND avg(r.rating)>=?"""
                params += (minimum_votes, minimum_average)
                rows = [dict(row) for row in conn.execute(
                    "SELECT *, round(mean, 2) AS average, count(*) OVER () AS total FROM (" + grouped +
                    ") ORDER BY mean DESC, votes DESC, id LIMIT ? OFFSET ?", (*params, limit, offset))]
                total = rows[0]["total"] if rows else 0
                if offset and not rows:
                    total = conn.execute("SELECT count(*) FROM (" + grouped + ")", params).fetchone()[0]
                for row in rows:
                    row.pop("total")
                    row.pop("mean")
                return {"total": total, "items": rows}
            source += " AND r.rating BETWEEN ? AND ?"
            params += (minimum, maximum)
            if asset_id is not None:
                source += " AND a.id=?"
                params += (asset_id,)
            total = conn.execute("SELECT count(*) " + source, params).fetchone()[0]
            rows = conn.execute("""SELECT a.id, a.title, a.rating AS project_rating, r.rating, r.updated_at, r.voter,
                count(nullif(r.rating,0)) OVER (PARTITION BY a.id) AS votes,
                round(avg(nullif(r.rating,0)) OVER (PARTITION BY a.id),2) AS average """
                                + source + " ORDER BY r.rating DESC, r.updated_at DESC, a.id, r.voter LIMIT ? OFFSET ?",
                                (*params, limit, offset))
            return {"total": total, "items": [dict(row) for row in rows]}

    def create_review_session(
        self,
        project_id: int,
        name: str,
        user_id: int | None,
    ) -> dict[str, Any]:
        session_id = self.database.execute(
            """INSERT INTO review_sessions(project_id, name, created_by, created_at)
               VALUES (?, ?, ?, ?)""",
            (project_id, name.strip(), user_id, utc_now()),
        )
        return self.database.fetchone("SELECT * FROM review_sessions WHERE id = ?", (session_id,)) or {}

    def list_review_sessions(self, project_id: int) -> list[dict[str, Any]]:
        return self.database.fetchall(
            """SELECT rs.*, u.display_name AS creator_name,
               (SELECT COUNT(*) FROM review_comments rc WHERE rc.review_session_id = rs.id) AS comment_count
               FROM review_sessions rs LEFT JOIN users u ON u.id = rs.created_by
               WHERE rs.project_id = ? ORDER BY rs.id DESC""",
            (project_id,),
        )

    def close_review_session(self, session_id: int) -> None:
        self.database.execute(
            "UPDATE review_sessions SET status = 'closed', closed_at = ? WHERE id = ?",
            (utc_now(), session_id),
        )

    def add_comment(
        self,
        asset_id: int,
        version_id: int | None,
        body: str,
        comment_type: str,
        time_start: float | None,
        time_end: float | None,
        x: float | None,
        y: float | None,
        drawing: list[dict[str, Any]],
        visibility: str,
        user_id: int | None,
        guest_name: str = "",
        review_session_id: int | None = None,
        parent_id: int | None = None,
        *, guest_share: dict | None = None,
    ) -> dict[str, Any]:
        body = body.strip()
        if not body:
            raise ValueError("请输入审阅意见")
        asset = self.database.fetchone("SELECT project_id, title FROM assets WHERE id = ?", (asset_id,))
        if not asset:
            raise ValueError("素材不存在")
        if version_id is not None and not self.database.fetchone(
            "SELECT id FROM asset_versions WHERE id = ? AND asset_id = ?",
            (version_id, asset_id),
        ):
            raise ValueError("素材版本不存在")
        if review_session_id is not None and not self.database.fetchone(
            "SELECT id FROM review_sessions WHERE id = ? AND project_id = ?",
            (review_session_id, asset["project_id"]),
        ):
            raise ValueError("审阅会话不存在")
        now = utc_now()
        with self.database.transaction() as connection:
            _check_guest_write(connection, guest_share)
            if parent_id is not None:
                parent = connection.execute(
                    """SELECT version_id, review_session_id FROM review_comments
                       WHERE id = ? AND asset_id = ? AND parent_id IS NULL AND visibility = ?""",
                    (parent_id, asset_id, visibility),
                ).fetchone()
                if not parent or (parent["version_id"] is not None and parent["version_id"] != version_id):
                    raise ValueError("找不到此版本中的可回复意见")
                version_id, review_session_id = parent["version_id"], parent["review_session_id"]
                comment_type = "text"
                time_start = time_end = x = y = None
                drawing = []
            comment_id = connection.execute(
                """INSERT INTO review_comments(
                   asset_id, version_id, review_session_id, user_id, guest_name, body, comment_type,
                   time_start, time_end, x, y, drawing_json, visibility, created_at, updated_at, parent_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (asset_id, version_id, review_session_id, user_id, guest_name.strip()[:80], body, comment_type,
                 time_start, time_end, x, y, json.dumps(drawing[:200], ensure_ascii=False), visibility, now, now, parent_id),
            ).lastrowid
            connection.execute("UPDATE assets SET updated_at = ? WHERE id = ?", (now, asset_id))
            connection.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, asset["project_id"]))
            if user_id is not None:
                actor = connection.execute("SELECT display_name FROM users WHERE id = ?", (user_id,)).fetchone()
                actor_name = actor["display_name"] if actor else "成员"
            else:
                actor_name = guest_name.strip()[:80] or "外部访客"
            action = "回复了" if parent_id is not None else "评论了"
            title = f"{actor_name} {action} {asset['title']}"
            connection.execute(
                """INSERT INTO notifications(user_id, type, title, body, target_type, target_id, comment_id, created_at)
                   SELECT user_id, 'review.comment', ?, ?, 'asset', ?, ?, ?
                   FROM project_members WHERE project_id = ? AND user_id IS NOT ?""",
                (title, body[:240], str(asset_id), comment_id, now, asset["project_id"], user_id),
            )
        return self.comment(comment_id) or {}

    def comment(self, comment_id: int) -> dict[str, Any] | None:
        row = self.database.fetchone(
            """SELECT rc.*, u.display_name, u.username FROM review_comments rc
               LEFT JOIN users u ON u.id = rc.user_id WHERE rc.id = ?""",
            (comment_id,),
        )
        if row:
            self._with_attachments([row])
            row["drawing"] = self._loads(row.pop("drawing_json", "[]"), [])
        return row

    def resolve_comment(self, comment_id: int, user_id: int | None, resolved: bool) -> dict[str, Any]:
        self.database.execute(
            """UPDATE review_comments SET resolved = ?, resolved_by = ?, resolved_at = ?, updated_at = ?
               WHERE id = ?""",
            (
                int(resolved),
                user_id if resolved else None,
                utc_now() if resolved else None,
                utc_now(),
                comment_id,
            ),
        )
        return self.comment(comment_id) or {}

    def create_share(
        self,
        project_id: int,
        asset_id: int | None,
        name: str,
        access_code_hash: str,
        expires_at: str | None,
        can_download: bool,
        can_comment: bool,
        can_view_versions: bool,
        watermark_text: str,
        brand_name: str,
        user_id: int | None,
        options: dict[str, Any] | None = None,
        *,
        brand_logo: str = "",
    ) -> tuple[dict[str, Any], str]:
        if asset_id is not None and not self.database.fetchone(
            "SELECT id FROM assets WHERE id = ? AND project_id = ?",
            (asset_id, project_id),
        ):
            raise ValueError("分享素材不属于该项目")
        token = secrets.token_urlsafe(32)
        if (options or {}).get("watermark_resolution"):
            token = "v2." + token
        with self.database.transaction() as connection:
            pinned = (options or {}).get("version_id")
            if pinned is not None and not connection.execute(
                "SELECT id FROM asset_versions WHERE id = ? AND asset_id = ? AND archived_at IS NULL", (pinned, asset_id),
            ).fetchone():
                raise ValueError("指定的版本不属于所选素材")
            share_id = connection.execute(
                """INSERT INTO share_links(
                   project_id, asset_id, token_hash, name, access_code_hash, expires_at,
                   can_download, can_comment, can_view_versions, watermark_text, brand_name,
                   created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project_id, asset_id, _share_token_digest(token), name.strip(), access_code_hash, expires_at,
                    int(can_download), int(can_comment), int(can_view_versions), watermark_text.strip()[:100],
                    brand_name.strip()[:100] or "NAS AI Space", user_id, utc_now(),
                ),
            ).lastrowid
            if options is not None:
                connection.execute("INSERT INTO share_options VALUES (?, ?)", (share_id, json.dumps(options)))
            if brand_logo:
                connection.execute("INSERT INTO share_logos VALUES (?, ?)", (share_id, brand_logo))
        return self.share(share_id) or {}, token

    def share_options(self, share_id: int) -> dict[str, Any]:
        row = self.database.fetchone("SELECT options_json FROM share_options WHERE share_id = ?", (share_id,))
        return json.loads(row["options_json"]) if row else {}

    def share_logo(self, share_id: int) -> str:
        row = self.database.fetchone("SELECT image FROM share_logos WHERE share_id = ?", (share_id,))
        return row["image"] if row else ""

    def share_asset_filters(self, share: dict[str, Any]) -> dict[str, Any]:
        options = share["options"]
        if share["asset_id"]:
            return {"asset_ids": [share["asset_id"]]}
        match options.get("scope", "project"):
            case "project":
                return {}
            case "selection":
                return {"asset_ids": options.get("asset_ids", [])}
            case "folder":
                return {"folder_id": options["folder_id"], "recursive_folder": True}
            case "folders":
                return {"folder_selection": (options.get("folder_ids", []), options.get("asset_ids", []))}
            case "smart":
                rules = self.smart_folder(share["project_id"], options["smart_folder_id"])
                return (rules | {"external_comments_only": True}) if rules else {"asset_ids": []}
        return {"asset_ids": []}

    def share_allows_asset(self, share: dict[str, Any], asset_id: int) -> bool:
        filters = self.share_asset_filters(share)
        if "asset_ids" in filters and asset_id not in filters["asset_ids"]:
            return False
        return bool(self.list_assets(share["project_id"], **(filters | {"asset_ids": [asset_id]}), limit=1)["total"])

    def share_allows_version(self, share: dict[str, Any], asset_id: int, version_id: int) -> bool:
        """Recheck a ticket against the same active versions and ordering as shared_versions."""
        pinned = share["options"].get("version_id")
        if pinned is not None and pinned != version_id:
            return False
        # A current-only share follows cover changes. Old projects without a
        # cover fall back to the first visible version in the reviewer's order.
        current_only = pinned is None and not share["can_view_versions"]
        row = self.database.fetchone(
            """SELECT av.id FROM asset_versions av JOIN assets a ON a.id = av.asset_id
               WHERE a.project_id = ? AND a.id = ? AND av.archived_at IS NULL
                 AND (? OR av.id = ?)
               ORDER BY (av.id = a.cover_version_id) DESC,
                        COALESCE(av.sort_order, av.version_number) DESC, av.version_number DESC LIMIT 1""",
            (share["project_id"], asset_id, current_only, version_id),
        )
        return bool(row and row["id"] == version_id)

    def share(self, share_id: int, *, with_options: bool = False) -> dict[str, Any] | None:
        row = self.database.fetchone(
            """SELECT sl.id, sl.project_id, sl.asset_id, sl.name, sl.expires_at,
               sl.can_download, sl.can_comment, sl.can_view_versions, sl.watermark_text,
               sl.brand_name, sl.enabled, sl.created_by, sl.created_at, sl.last_access_at,
               p.name AS project_name, a.title AS asset_title, so.options_json,
               CASE WHEN sl.access_code_hash != '' THEN 1 ELSE 0 END AS access_code_required
               FROM share_links sl JOIN projects p ON p.id = sl.project_id
               LEFT JOIN share_options so ON so.share_id=sl.id
               LEFT JOIN assets a ON a.id = sl.asset_id WHERE sl.id = ?""",
            (share_id,),
        )
        if row:
            options = row.pop("options_json")
            if with_options:
                row["options"] = json.loads(options or "{}")
        return row

    def list_shares(self, project_id: int) -> list[dict[str, Any]]:
        rows = self.database.fetchall(
            """SELECT sl.id, sl.project_id, sl.asset_id, sl.name, sl.expires_at,
               sl.can_download, sl.can_comment, sl.can_view_versions, sl.watermark_text,
               sl.brand_name, sl.enabled, sl.created_by, sl.created_at, sl.last_access_at,
               a.title AS asset_title,
               COALESCE(json_extract(so.options_json, '$.scope'), 'project') AS scope,
               COALESCE(json_array_length(so.options_json, '$.folder_ids'), 0) AS folder_count,
               COALESCE(json_array_length(so.options_json, '$.asset_ids'), 0) AS selected_asset_count,
               pf.id AS scope_folder_id, sf.name AS smart_folder_name,
               COALESCE(json_extract(so.options_json, '$.cloud_quality'), '') AS cloud_quality,
               COALESCE(json_extract(so.options_json, '$.file_watermark'), 0) AS file_watermark,
               json_extract(so.options_json, '$.watermark_resolution') AS watermark_resolution,
               (SELECT count(*) FROM cloud_cache_links l JOIN cloud_cache_objects o USING(object_key)
                WHERE l.share_id=sl.id AND o.ready=1 AND julianday(l.expires_at)>julianday('now')) AS cloud_ready,
               CASE WHEN sl.access_code_hash != '' THEN 1 ELSE 0 END AS access_code_required
               FROM share_links sl LEFT JOIN assets a ON a.id = sl.asset_id
               LEFT JOIN share_options so ON so.share_id = sl.id
               LEFT JOIN project_folders pf ON pf.id=json_extract(so.options_json, '$.folder_id') AND pf.project_id=sl.project_id
               LEFT JOIN project_smart_folders sf ON sf.id=json_extract(so.options_json, '$.smart_folder_id') AND sf.project_id=sl.project_id
               WHERE sl.project_id = ? ORDER BY sl.id DESC""",
            (project_id,),
        )
        paths = {}
        if any(row["scope_folder_id"] is not None for row in rows):
            paths = share_folder_paths({item["id"]: item for item in self.database.fetchall(
                "SELECT id,parent_id,name FROM project_folders WHERE project_id=?", (project_id,),
            )})
        now = datetime.now(timezone.utc)
        for row in rows:
            folder_id = row.pop("scope_folder_id")
            row["folder_name"] = paths.get(folder_id)
            remaining = share_expires_in_ms(row["expires_at"], now)
            row.update(expired=remaining == 0, active=row["enabled"] == 1 and remaining != 0, expires_in_ms=remaining)
        return rows

    def share_by_token(self, token: str) -> dict[str, Any] | None:
        # Read scope and protection in the same snapshot. A concurrent delete
        # must never turn a disappearing options row into a whole-project link.
        row = self.database.fetchone(
            """SELECT sl.*, p.name AS project_name, p.description AS project_description,
               a.title AS asset_title, so.options_json FROM share_links sl JOIN projects p ON p.id = sl.project_id
               LEFT JOIN share_options so ON so.share_id=sl.id
               LEFT JOIN assets a ON a.id = sl.asset_id
               WHERE sl.token_hash = ? AND sl.enabled = 1""",
            (_share_token_digest(token),),
        )
        if not share_is_active(row):
            return None
        row["options"] = json.loads(row.pop("options_json") or "{}")
        self.database.execute(
            "UPDATE share_links SET last_access_at = ? WHERE id = ? AND token_hash=? AND enabled=1",
            (utc_now(), row["id"], row["token_hash"]),
        )
        return row

    def set_share_enabled(self, share_id: int, enabled: bool) -> None:
        with self.database.transaction() as connection:
            if enabled:
                row = connection.execute("SELECT expires_at FROM share_links WHERE id=?", (share_id,)).fetchone()
                if not row or share_expires_in_ms(row["expires_at"]) == 0:
                    raise ValueError("分享已过期或有效期无效，请新建分享链接")
            if enabled and connection.execute(
                """SELECT 1 FROM share_options so JOIN asset_versions av
                   ON av.id = json_extract(so.options_json, '$.version_id')
                   WHERE so.share_id = ? AND av.archived_at IS NOT NULL""", (share_id,),
            ).fetchone():
                raise ValueError("请先恢复链接指定的交付版本")
            connection.execute("UPDATE share_links SET enabled = ? WHERE id = ?", (int(enabled), share_id))

    # The recipient is a historical fact, not a continuing grant. Apply current
    # access before pagination, even to alerts created before comment_id existed.
    _VISIBLE_NOTIFICATION = """
        n.user_id = ? AND (
            (n.target_type NOT IN ('asset', 'project') AND n.type <> 'review.comment' AND n.comment_id IS NULL)
            OR EXISTS (
                SELECT 1 FROM projects p
                JOIN users u ON u.id = n.user_id
                LEFT JOIN project_members pm ON pm.project_id = p.id AND pm.user_id = u.id
                LEFT JOIN project_nas_settings ns ON ns.project_id = p.id
                WHERE p.id = CASE
                    WHEN n.target_type = 'project' AND n.type <> 'review.comment' AND n.comment_id IS NULL
                        THEN n.target_id
                    WHEN n.target_type = 'asset' THEN (
                        SELECT a.project_id FROM assets a
                        LEFT JOIN review_comments rc ON rc.id = n.comment_id AND rc.asset_id = a.id
                        LEFT JOIN asset_versions v ON v.id = rc.version_id AND v.asset_id = a.id
                        WHERE a.id = n.target_id AND CAST(a.id AS TEXT) = n.target_id
                          AND (n.comment_id IS NULL OR (rc.id IS NOT NULL AND
                               (rc.version_id IS NULL OR (v.id IS NOT NULL AND v.archived_at IS NULL))))
                    )
                END
                AND (u.role IN ('owner', 'admin') OR p.owner_id = u.id OR pm.user_id IS NOT NULL OR ns.all_members = 1)
            )
        )"""

    def list_notifications(self, user_id: int, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        return self.database.fetchall(
            f"SELECT n.* FROM notifications n WHERE {self._VISIBLE_NOTIFICATION} ORDER BY n.id DESC LIMIT ? OFFSET ?",
            (user_id, max(1, min(500, limit)), max(0, offset)),
        )

    def unread_notifications(self, user_id: int) -> int:
        row = self.database.fetchone(
            f"SELECT COUNT(*) AS count FROM notifications n WHERE {self._VISIBLE_NOTIFICATION} AND n.read_at IS NULL",
            (user_id,),
        )
        return int(row["count"]) if row else 0

    def read_notifications(self, user_id: int, notification_id: int | None = None) -> None:
        query = f"UPDATE notifications AS n SET read_at = ? WHERE {self._VISIBLE_NOTIFICATION} AND n.read_at IS NULL"
        if notification_id is None:
            self.database.execute(query, (utc_now(), user_id))
        else:
            self.database.execute(query + " AND n.id = ?", (utc_now(), user_id, notification_id))
