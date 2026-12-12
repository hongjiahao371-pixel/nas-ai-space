"""Project tag dictionary maintenance, including live smart-folder references."""
from __future__ import annotations

import json
import re
import sqlite3
from unicodedata import normalize

from app.database import Database, utc_now
from app.services.workspaces import normalize_project_tags


class TagConflict(Exception):
    pass


def _name(value: str) -> tuple[str, str]:
    return next(iter(normalize_project_tags([value]).items()))


def _folder_tags(conn: sqlite3.Connection, project_id: int):
    # Read all scopes without exposing folder identities or other filters.
    # Older records may use a comma-separated string.
    for row in conn.execute(
        "SELECT id, filters_json FROM project_smart_folders WHERE project_id=? ORDER BY id", (project_id,),
    ):
        try:
            rules = json.loads(row["filters_json"])
            if not isinstance(rules, dict):
                raise ValueError
            raw = rules.get("tags")
            if raw is None:
                continue
            values = [raw] if isinstance(raw, str) else raw
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError
            names = [part for value in values for part in re.split("[,，]", value) if part.strip()]
            tags = normalize_project_tags(names)
        except ValueError:
            raise TagConflict("项目中有无法解析的智能文件夹标签，请先检查筛选条件") from None
        yield row["id"], rules, tags


def _catalog(conn: sqlite3.Connection, project_id: int, keys: tuple[str, ...] = ()) -> tuple[dict, list]:
    catalog = {}
    folders = []
    slots = ",".join("?" for _ in keys)
    params = (project_id, *keys)
    for row in conn.execute(
        "SELECT tag_key, name FROM project_tags WHERE project_id=?" +
        (f" AND tag_key IN ({slots})" if keys else ""), params,
    ):
        catalog[row["tag_key"]] = {"name": row["name"], "assets": 0, "folders": 0}
    # Recover assignments even on databases predating the dictionary trigger.
    for row in conn.execute(
        """SELECT t.tag_key, min(t.name) AS name, count(*) AS assets
           FROM assets a JOIN project_asset_tags t ON t.asset_id=a.id WHERE a.project_id=?""" +
        (f" AND t.tag_key IN ({slots})" if keys else "") + " GROUP BY t.tag_key", params,
    ):
        entry = catalog.setdefault(row["tag_key"], {"name": row["name"], "folders": 0})
        entry["assets"] = row["assets"]
    for folder_id, rules, tags in _folder_tags(conn, project_id):
        for key, name in tags.items():
            if not keys or key in keys:
                entry = catalog.setdefault(key, {"name": name, "assets": 0, "folders": 0})
                entry["folders"] += 1
        if keys:
            raw = rules["tags"]
            if isinstance(raw, str) and len(raw) > 1 and not re.search("[,，]", raw):
                # A malformed scalar could be interpreted as individual letters
                # by an older reader. Do not change what a live link can match.
                if any(key in tags or key in {c.casefold() for c in raw} for key in keys):
                    raise TagConflict("旧版智能文件夹的标签格式不明确，请先修复筛选条件")
            if keys[0] in tags:
                folders.append((folder_id, rules))
    return catalog, folders


def list_project_tags(db: Database, project_id: int, state: str, q: str, offset: int, limit: int) -> dict:
    with db.connect() as conn:
        conn.execute("BEGIN")
        catalog, _ = _catalog(conn, project_id)
    needle = normalize("NFC", " ".join(q.split()).casefold())
    items = []
    unused = total = 0
    for key in sorted(catalog):
        entry = catalog[key]
        used = entry["assets"] or entry["folders"]
        unused += int(not used)
        if (state == "unused" and used) or needle not in normalize("NFC", key):
            continue
        if offset <= total < offset + limit:
            items.append(entry)
        total += 1
    return {"items": items, "total": total, "offset": offset, "limit": limit,
            "counts": {"total": len(catalog), "unused": unused}}


def _rewrite_tags(raw: list[str] | str, source: str, target: str) -> list[str] | str:
    def replace(match: re.Match) -> str:
        value = match.group()
        return target if " ".join(value.split()).casefold() == source else value

    # Keep the original order, separators, and all non-tag filters intact.
    if isinstance(raw, str):
        return [target] if len(raw) == 1 else re.sub("[^,，]+", replace, raw)
    return [re.sub("[^,，]+", replace, value) for value in raw]


def manage_project_tag(db: Database, project_id: int, name: str, action: str, target: str | None,
                       actor: str, user_id: int | None) -> str | None:
    source, _ = _name(name)
    destination = None
    if action == "delete":
        if target is not None:
            raise ValueError("删除标签无需填写目标")
        keys = (source,)
    elif action in {"rename", "merge"} and target is not None:
        destination, target = _name(target)
        keys = (source, destination)
    else:
        raise ValueError("请填写目标标签")

    with db.transaction() as conn:
        catalog, folders = _catalog(conn, project_id, keys)
        if source not in catalog:
            raise LookupError("项目标签不存在，请刷新后重试")
        current = catalog[source]
        if action == "delete":
            if current["assets"] or current["folders"]:
                raise TagConflict("标签仍被素材或智能文件夹使用，不能删除")
        else:
            existing = catalog.get(destination)
            if action == "merge":
                if source == destination:
                    raise TagConflict("请选择两个不同的标签进行合并")
                if not existing:
                    raise LookupError("要合并到的项目标签不存在")
                if current["folders"] or existing["folders"]:
                    raise TagConflict("智能文件夹正在使用其中的标签，合并可能改变客户可见范围，无法合并")
                target = existing["name"]
            elif source != destination and existing:
                if existing["folders"]:
                    raise TagConflict("目标标签已用于智能文件夹，重命名可能扩大客户可见范围")
                raise TagConflict("目标标签已存在，请明确选择合并")
            elif target == current["name"]:
                raise TagConflict("标签名称没有变化")

            conn.execute(
                """INSERT INTO project_tags(project_id, tag_key, name) VALUES (?,?,?)
                   ON CONFLICT(project_id,tag_key) DO UPDATE SET name=excluded.name""",
                (project_id, destination, target),
            )
            # Leave assets.updated_at untouched: it is itself a share filter.
            conn.execute(
                """INSERT INTO project_asset_tags(asset_id,tag_key,name)
                   SELECT DISTINCT t.asset_id, ?, ? FROM project_asset_tags t JOIN assets a ON a.id=t.asset_id
                   WHERE a.project_id=? AND t.tag_key IN (?,?)
                   ON CONFLICT(asset_id,tag_key) DO UPDATE SET name=excluded.name
                   WHERE project_asset_tags.name<>excluded.name""",
                (destination, target, project_id, source, destination),
            )
            for folder_id, rules in folders:
                rules["tags"] = _rewrite_tags(rules["tags"], source, target)
                conn.execute(
                    "UPDATE project_smart_folders SET filters_json=? WHERE project_id=? AND id=?",
                    (json.dumps(rules, ensure_ascii=False), project_id, folder_id),
                )
        if destination is not None and source != destination:
            conn.execute(
                """DELETE FROM project_asset_tags WHERE tag_key=?
                   AND asset_id IN (SELECT id FROM assets WHERE project_id=?)""", (source, project_id),
            )
        if source != destination:
            conn.execute("DELETE FROM project_tags WHERE project_id=? AND tag_key=?", (project_id, source))
        detail = {**current, "target": target}
        conn.execute(
            """INSERT INTO audit_log(user_id,actor,action,target_type,target_id,detail_json,created_at)
               VALUES (?,?,?,'project',?,?,?)""",
            (user_id, actor, f"project.tag.{action}", str(project_id), json.dumps(detail, ensure_ascii=False), utc_now()),
        )
    return target
