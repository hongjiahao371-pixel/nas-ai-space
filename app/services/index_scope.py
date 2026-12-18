"""Project exclusions use the same version and directory scope as excluded_project_files."""
import hashlib
import json

from fastapi import HTTPException

from app.services.design_search import MEDIA_SQL


def _revision(row):
    return hashlib.sha256(json.dumps(list(row)).encode()).hexdigest()


def _project(conn, pid):
    row = conn.execute("""SELECT p.id,p.name,p.created_at,COALESCE(n.exclude_ai,0),n.library_id,n.directory
        FROM projects p LEFT JOIN project_nas_settings n ON n.project_id=p.id WHERE p.id=?""", (pid,)).fetchone()
    if not row:
        raise HTTPException(404, "项目不存在")
    return row


def scope_page(database, q, excluded_only, offset, limit):
    where = "WHERE instr(lower(p.name),lower(?))>0" + (" AND n.exclude_ai=1" if excluded_only else "")
    source = " FROM projects p LEFT JOIN project_nas_settings n ON n.project_id=p.id "
    with database.connect() as conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT count(*)" + source + where, (q,)).fetchone()[0]
        excluded = conn.execute("SELECT count(*) FROM project_nas_settings WHERE exclude_ai=1").fetchone()[0]
        rows = conn.execute("""SELECT p.id,p.name,p.created_at,COALESCE(n.exclude_ai,0),n.library_id,n.directory"""
                            + source + where + " ORDER BY p.name COLLATE NOCASE, p.id LIMIT ? OFFSET ?",
                            (q, limit, offset)).fetchall()
        return {"total": total, "excluded": excluded, "items": [
            {"id": r[0], "name": r[1], "exclude_ai": bool(r[3]), "bound": bool(r[5]), "revision": _revision(r)}
            for r in rows
        ]}


def scope_change(database, changes):
    if len({item.project_id for item in changes}) != len(changes):
        raise HTTPException(422, "请勿重复选择同一项目")
    with database.transaction() as conn:
        for item in changes:
            if _revision(_project(conn, item.project_id)) != item.revision:
                raise HTTPException(409, "项目范围已经变化，请重新加载后确认")
            conn.execute("""INSERT INTO project_nas_settings(project_id,exclude_ai) VALUES(?,?)
                ON CONFLICT(project_id) DO UPDATE SET exclude_ai=excluded.exclude_ai""",
                (item.project_id, int(item.exclude_ai)))


def reset_project(database, media, project_id, revision):
    """Only invalidate checkpoints. Existing vectors are replaced by the normal writer."""
    if not media.enabled:
        raise HTTPException(409, "素材语义模型尚未启用")
    with media.maintenance_lock(), database.transaction() as conn:
        row = _project(conn, project_id)
        if _revision(row) != revision or row[3]:
            raise HTTPException(409, "项目已排除或范围已变化，请重新加载后确认")
        ids = [r[0] for r in conn.execute(f"""WITH selected(id) AS (
            SELECT av.file_id FROM assets a JOIN asset_versions av ON av.asset_id=a.id
            WHERE a.project_id=? AND av.file_id IS NOT NULL
            UNION
            SELECT id FROM files WHERE library_id=? AND ?<>''
                AND substr(path,1,length(rtrim(?,'/')||'/'))=rtrim(?,'/')||'/'
            )
            SELECT f.id FROM selected x JOIN files f ON f.id=x.id JOIN libraries l ON l.id=f.library_id
            WHERE l.enabled=1 AND f.status<>'missing' AND {MEDIA_SQL}
              AND f.id NOT IN (SELECT file_id FROM excluded_project_files)""",
            (project_id, row[4], row[5], row[5], row[5]))]
        return media.reset_checkpoints(ids)
