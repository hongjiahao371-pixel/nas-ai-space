"""Admin inventory of managed cache objects. Never list a bucket or expose object keys."""
from __future__ import annotations

import hashlib
import sqlite3
from unicodedata import normalize

from app.services.share_cloud_cache import ShareCloudCache


# Count a share only once, including during migration from the per-share table.
# Match the expiry and quality checks in purge even before maintenance has run.
_OBJECTS = """
WITH links AS (
    SELECT l.object_key, l.share_id, l.expires_at, o.quality
    FROM cloud_cache_links l JOIN cloud_cache_objects o USING(object_key) WHERE o.backend=:backend
    UNION ALL
    SELECT object_key, share_id, expires_at, quality FROM share_video_cache WHERE backend=:backend AND ready=1
), live AS (
    SELECT l.object_key, count(DISTINCT s.id) AS refs,
           strftime('%Y-%m-%dT%H:%M:%SZ', max(min(julianday(l.expires_at),
               coalesce(julianday(s.expires_at), julianday(l.expires_at))))) AS expires_at
    FROM links l
    JOIN share_links s ON s.id=l.share_id JOIN share_options so ON so.share_id=s.id
    WHERE julianday(l.expires_at)>julianday('now') AND s.enabled=1
      AND (s.expires_at IS NULL OR s.expires_at='' OR julianday(s.expires_at)>julianday('now'))
      AND json_extract(so.options_json,'$.cloud_quality')=l.quality
    GROUP BY l.object_key
)
SELECT o.object_key, o.ready, o.size, o.quality, o.idle_at, coalesce(l.refs,0) AS refs, l.expires_at,
       av.version_number, av.file_name, a.title, p.name AS project, v.ready AS legacy_ready
FROM cloud_cache_objects o LEFT JOIN live l USING(object_key)
LEFT JOIN asset_versions av ON av.id=o.version_id
LEFT JOIN assets a ON a.id=av.asset_id LEFT JOIN projects p ON p.id=a.project_id
LEFT JOIN share_video_cache v ON v.backend=o.backend AND v.object_key=o.object_key
WHERE o.backend=:backend
"""


def _public_id(backend: str, key: str) -> str:
    return hashlib.sha256(f"{backend}\n{key}".encode()).hexdigest()


def _state(cache: ShareCloudCache, row: sqlite3.Row) -> str:
    if row["ready"] not in (1, -1) or row["legacy_ready"] == 0 or not cache.valid_object_key(row["object_key"]):
        return "pending"
    # A failed removal stays reserved (-1) for a manual or scheduled retry.
    return "active" if row["refs"] else "idle"


def list_cloud_objects(cache: ShareCloudCache, state: str, q: str, limit: int, offset: int) -> dict:
    counts = dict(objects=0, bytes=0, active=0, idle=0, pending=0, idle_bytes=0)
    result = {"items": [], "total": 0, "offset": offset, "limit": limit, "counts": counts}
    needle = normalize("NFC", q.strip()).casefold()
    with cache.database.connect() as conn:
        # Stream one consistent snapshot for global totals and the requested page.
        rows = conn.execute(_OBJECTS + " ORDER BY a.title COLLATE NOCASE, o.object_key", {"backend": cache.backend})
        for row in rows:
            status = _state(cache, row)
            counts["objects"] += 1
            counts["bytes"] += row["size"]
            counts[status] += 1
            if status == "idle":
                counts["idle_bytes"] += row["size"]
            if state != "all" and state != status:
                continue
            if needle and not any(needle in normalize("NFC", row[field] or "").casefold()
                                  for field in ("title", "file_name", "project")):
                continue
            result["total"] += 1
            if not offset < result["total"] <= offset + limit:
                continue
            result["items"].append({
                "id": _public_id(cache.backend, row["object_key"]),
                "title": row["title"] or row["file_name"] or "已移除素材",
                "project": row["project"] or "已移除项目", "version_number": row["version_number"],
                "quality": row["quality"], "size": row["size"], "state": status,
                "references": row["refs"], "idle_at": row["idle_at"] if status == "idle" else None,
                "expires_at": row["expires_at"],
            })
    return result


def delete_idle_object(cache: ShareCloudCache, object_id: str) -> None:
    with cache._lock:
        with cache.database.transaction() as conn:
            conn.create_function("public_id", 1, lambda key: _public_id(cache.backend, key), deterministic=True)
            row = conn.execute(_OBJECTS + " AND public_id(o.object_key)=:id",
                               {"backend": cache.backend, "id": object_id}).fetchone()
            if not row:
                raise LookupError("云缓存副本不存在")
            if _state(cache, row) != "idle":
                raise ValueError("副本仍在使用或处理中，无法清理")
            key = row["object_key"]
            # All mappings are stale. Reserve the object in the same transaction
            # so a concurrent preparation cannot attach a new share during S3 I/O.
            conn.execute("DELETE FROM cloud_cache_links WHERE object_key=?", (key,))
            conn.execute("DELETE FROM share_video_cache WHERE backend=? AND object_key=?", (cache.backend, key))
            conn.execute("UPDATE cloud_cache_objects SET ready=-1 WHERE object_key=? AND backend=?", (key, cache.backend))
        if not cache.remove_claimed(key):
            raise RuntimeError("云端副本清理失败，请稍后重试，维护任务也会自动重试")
