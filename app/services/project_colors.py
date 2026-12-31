"""Extract project cover colours locally and cache them against the scanned source revision."""
import colorsys
import json
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.services.scanner import indexed_source_path


FAMILIES = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink", "brown", "black", "gray", "white")
CURRENT_COVER = """av.id = COALESCE(a.cover_version_id, (SELECT id FROM asset_versions
    WHERE asset_id = a.id AND archived_at IS NULL ORDER BY version_number DESC LIMIT 1))"""
CURRENT_PALETTE = "pc.file_id = f.id AND pc.mtime_ns = f.mtime_ns AND pc.size = f.size"
COVERS = f"""FROM assets a JOIN asset_versions av ON {CURRENT_COVER}
    JOIN files f ON f.id = av.file_id LEFT JOIN file_colors pc ON {CURRENT_PALETTE}"""
VISUAL = "f.kind IN ('image','video') AND f.status <> 'missing'"
SCHEDULED = ("f.library_id IN (SELECT id FROM libraries WHERE enabled=1) "
             "AND f.id NOT IN (SELECT file_id FROM excluded_project_files)")


def family(rgb):
    red, green, blue = rgb
    hue, saturation, value = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
    if value < 0.12:
        return "black"
    if saturation < 0.16:
        return "white" if value >= 0.89 else "gray"
    hue *= 360
    if (hue >= 340 or hue < 10) and saturation <= 0.5 and value >= 0.8:
        return "pink"
    if 12 <= hue < 48 and value < 0.68:
        return "brown"
    for limit, name in ((15, "red"), (45, "orange"), (69, "yellow"), (161, "green"),
                        (195, "cyan"), (254, "blue"), (295, "purple"), (346, "pink")):
        if hue < limit:
            return name
    return "red"


def palette(image):
    image.thumbnail((96, 96), Image.Resampling.NEAREST)
    weights = defaultdict(lambda: [0, 0, 0, 0])
    for count, (red, green, blue, alpha) in image.convert("RGBA").getcolors(96 * 96):
        if not alpha:
            continue
        weight = count * alpha
        values = weights[family((red, green, blue))]
        for i, component in enumerate((red, green, blue)):
            values[i] += weight * component
        values[3] += weight
    total = sum(values[3] for values in weights.values())
    colors = {}
    for name, values in sorted(weights.items(), key=lambda item: (-item[1][3], item[0])):
        if len(colors) == 5 or (colors and values[3] < total * 0.1):
            break
        colors[name] = "#" + "".join(f"{round(channel / values[3]):02x}" for channel in values[:3])
    return colors


def extract(source, kind, cache):
    if kind == "image":
        try:
            with Image.open(source) as image:
                image.draft("RGB", (192, 192))
                return palette(image)
        except UnidentifiedImageError:
            pass
    with tempfile.TemporaryDirectory(dir=cache, prefix="project-color-") as tmp:
        frame = Path(tmp) / "frame.png"
        if kind == "video":
            # First visible video stream, including clips shorter than one second.
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file,pipe",
                            "-i", str(source), "-map", "0:V:0", "-frames:v", "1", "-vf",
                            "scale=96:96:force_original_aspect_ratio=decrease", str(frame)],
                           check=True, timeout=35, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            from app.services.extractors import create_thumbnail
            frame = Path(tmp) / "rendered.jpg"
            create_thumbnail(source, frame, "image", 192)
        with Image.open(frame) as image:
            return palette(image)


def coverage(database, project_id):
    active = any(t["payload"].get("project_id") == project_id for t in database.active_tasks("project_colors"))
    counts = database.fetchall(f"""SELECT COALESCE(pc.state, 'pending') AS state, COUNT(*) AS n
        {COVERS} WHERE a.project_id = ? AND {VISUAL} GROUP BY 1""", (project_id,))
    result = {state: 0 for state in ("pending", "ready", "empty", "failed")}
    result.update({row["state"]: row["n"] for row in counts})
    result["active"] = active
    return result


def scheduled_project(database, library_id, kind, *, enabled_only=False):
    clauses = [VISUAL, "pc.file_id IS NULL"]
    if enabled_only:
        clauses.append(SCHEDULED)
    params = []
    if library_id is not None:
        clauses.append("f.library_id = ?")
        params.append(library_id)
    if kind:
        clauses.append("f.kind = ?")
        params.append(kind)
    return database.fetchone(f"""SELECT ct.project_id FROM project_color_tracking ct
        WHERE EXISTS (SELECT 1 {COVERS} WHERE a.project_id = ct.project_id AND {' AND '.join(clauses)})
        ORDER BY ct.project_id LIMIT 1""", params)


def prepare(database, settings, payload, progress, cancelled):
    project_id = int(payload["project_id"])
    clauses = ["a.project_id = ?", VISUAL]
    if payload.get("source") == "schedule":
        clauses.append(SCHEDULED)
    params = [project_id]
    if payload.get("library_id") is not None:
        clauses.append("f.library_id = ?")
        params.append(int(payload["library_id"]))
    if payload.get("kind"):
        clauses.append("f.kind = ?")
        params.append(payload["kind"])
    clauses.append("(pc.file_id IS NULL OR pc.state = 'failed')" if payload.get("retry") else "pc.file_id IS NULL")
    where = " AND ".join(clauses)
    total = database.fetchone(f"SELECT COUNT(DISTINCT f.id) AS n {COVERS} WHERE {where}", params)["n"]
    limit = min(total, payload.get("limit", total))
    done = failed = last = 0
    while done < limit:
        rows = database.fetchall(f"""SELECT DISTINCT f.id, f.kind, f.path, f.mtime_ns, f.size
            {COVERS} WHERE {where} AND f.id > ? ORDER BY f.id LIMIT ?""", (*params, last, min(64, limit - done)))
        if not rows:
            break
        for file in rows:
            if cancelled():
                raise InterruptedError("任务已取消")
            last = file["id"]
            try:
                source = indexed_source_path(settings, file)
                colors = extract(source, file["kind"], settings.cache_dir)
                indexed_source_path(settings, file)
                state = "ready" if colors else "empty"
            except (OSError, RuntimeError, ValueError, SyntaxError, subprocess.SubprocessError, Image.DecompressionBombError):
                state, colors = "failed", {}
                failed += 1
            database.execute("""INSERT INTO file_colors(file_id, mtime_ns, size, state, palette_json)
                SELECT id, mtime_ns, size, ?, ? FROM files WHERE id = ? AND mtime_ns = ? AND size = ?
                ON CONFLICT(file_id) DO UPDATE SET mtime_ns=excluded.mtime_ns, size=excluded.size,
                state=excluded.state, palette_json=excluded.palette_json
                WHERE file_colors.mtime_ns <> excluded.mtime_ns OR file_colors.size <> excluded.size
                OR excluded.state <> 'failed' OR file_colors.state = 'failed'""",
                (state, json.dumps(colors), last, file["mtime_ns"], file["size"]))
            done += 1
            if done == limit or done % 10 == 0:
                progress(done / limit, f"已分析 {done}/{limit} 份素材")
    return f"已分析 {done} 份素材，{failed} 份无法读取"
