"""Editing proxies: source-preserving MOV, checked timing and explicit sidecars."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import threading
import zipfile
from fractions import Fraction
from pathlib import Path

from app.static.editor_link import sample_digest
from app.services.multimodal import MultimodalService
from app.services.mov_display import IDENTITY, display_matrix, scaled_matrix, set_proxy_matrix
from app.services.workspaces import EDIT_ROLES, WorkspaceService

_CACHE_LOCK = threading.Lock()
MIN_FREE_BYTES = 256 * 1024 * 1024

PROFILES = {"720p": (1280, 720), "1080p": (1920, 1080)}


def source_context(database, settings, version_id, user_id=None, edit=False):
    row = database.fetchone(
        """SELECT av.*, a.project_id FROM asset_versions av JOIN assets a ON a.id=av.asset_id
           WHERE av.id=? AND av.archived_at IS NULL""", (version_id,))
    if not row or row["kind"] != "video":
        raise ValueError("请选择仍在项目中的视频版本")
    if user_id is not None:
        user = database.get_user(user_id)
        admin = bool(user and user.get("enabled") and user["role"] in {"owner", "admin"})
        role = WorkspaceService(database).access_role(row["project_id"], user_id, admin)
        if not user or not user.get("enabled") or not role or (edit and role not in EDIT_ROLES):
            raise PermissionError("项目权限已变更")
    file = database.get_file(row["file_id"]) if row.get("file_id") else None
    if not file:
        raise FileNotFoundError("原文件已离线")
    source = MultimodalService(settings).source_path(file)
    return row, file, source


def revision(source: Path) -> str:
    stat = source.stat()
    return hashlib.sha256(json.dumps([str(source.resolve()), stat.st_size, stat.st_mtime_ns,
                                     stat.st_dev, stat.st_ino]).encode()).hexdigest()[:24]


def directory(settings, version_id, profile, rev):
    if profile not in PROFILES:
        raise ValueError("请选择 720p 或 1080p")
    return settings.cache_dir / "editing-proxies" / str(int(version_id)) / profile / rev


def _run(command, cancelled, stdout=subprocess.DEVNULL, storage=None):
    # Disk-backed output avoids a filled pipe; cancellation also covers probing.
    with tempfile.TemporaryFile() as log:
        with subprocess.Popen(command, stdout=stdout, stderr=log) as process:
            started = time.monotonic()
            while process.poll() is None:
                if storage and shutil.disk_usage(storage).free < MIN_FREE_BYTES:
                    process.kill(); process.wait()
                    raise OSError("剩余空间不足 256 MB，剪辑代理已停止，请先清理缓存")
                if cancelled() or time.monotonic() - started > 7200:
                    process.kill(); process.wait()
                    raise InterruptedError("剪辑代理已取消或超时")
                time.sleep(.1)
            if cancelled():
                raise InterruptedError("剪辑代理已取消")
            if process.returncode:
                log.seek(max(0, log.tell() - 1600))
                raise RuntimeError("剪辑代理处理失败：" + log.read().decode(errors="replace"))


def _streams(path, cancelled):
    with tempfile.TemporaryFile() as output:
        _run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], cancelled, output)
        output.seek(0); data = json.load(output)
    videos = [s for s in data.get("streams", []) if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
    if len(videos) != 1:
        raise ValueError("剪辑代理需要恰好一条视频轨道")
    return data, videos[0]


def probe(path, cancelled=lambda: False):
    data, video = _streams(path, cancelled)
    matrix = display_matrix(video)
    rate = Fraction(video.get("avg_frame_rate", "0/1"))
    if rate <= 0 or rate > 240 or rate != Fraction(video.get("r_frame_rate", "0/1")):
        raise ValueError("此素材为可变帧率或帧率无效，请先在剪辑软件转换为恒定帧率")
    if video.get("field_order", "progressive") not in {"progressive", "unknown"}:
        raise ValueError("隔行素材请先在剪辑软件转换为逐行视频")
    # Check every decoded frame timestamp, not only average/nominal metadata.
    step = 1 / float(rate); first = previous = None; frames = 0
    with tempfile.TemporaryFile() as output:
        _run(["ffprobe", "-v", "error", "-select_streams", str(video["index"]), "-show_frames",
              "-show_entries", "frame=best_effort_timestamp_time", "-of", "compact=p=0:nk=0", str(path)], cancelled, output)
        output.seek(0)
        for line in output:
            if cancelled(): raise InterruptedError("剪辑代理已取消")
            entry = next((p for p in line.decode().strip().split("|") if p.startswith("best_effort_timestamp_time=")), None)
            if entry is None: continue
            timestamp = float(entry.split("=", 1)[1])
            if previous is not None and abs(timestamp - previous - step) > max(.000002, step * .001):
                raise ValueError("逐帧检查发现可变帧率或时间戳跳变，请先转换为恒定帧率")
            if first is None: first = timestamp
            previous = timestamp; frames += 1
    if not frames: raise ValueError("无法核对原片帧数")
    timecodes = {s.get("tags", {}).get("timecode") for s in data["streams"]}
    timecodes.add(data.get("format", {}).get("tags", {}).get("timecode")); timecodes.discard(None)
    if len(timecodes) > 1: raise ValueError("素材中有互相冲突的时间码")
    return {"video_index": video["index"], **({"display_matrix": list(matrix)} if matrix != IDENTITY else {}),
            "fps": str(rate), "frames": frames, "duration": previous - first + step,
            "timecode": next(iter(timecodes), None), "width": video["width"], "height": video["height"],
            "audio": [{"channels": s["channels"], "sample_rate": int(s["sample_rate"])}
                      for s in data["streams"] if s["codec_type"] == "audio"],
            "sample_aspect_ratio": video.get("sample_aspect_ratio", "1:1")}


def _display_aspect(props):
    sar = props.get("sample_aspect_ratio")
    pixel_aspect = Fraction(sar.replace(":", "/")) if sar and sar not in {"N/A", "0:1"} else 1
    return Fraction(props["width"], props["height"]) * pixel_aspect


def ready(database, settings, version_id, profile, user_id=None):
    _, _, source = source_context(database, settings, version_id, user_id)
    root = directory(settings, version_id, profile, revision(source))
    manifest = root / "manifest.json"
    if not manifest.is_file() or not (root / "proxy.mov").is_file() or not (root / "editing-proxy.zip").is_file():
        return None
    try:
        return json.loads(manifest.read_text())
    except (OSError, ValueError):
        # A concurrent cleanup or an interrupted previous write is not ready.
        return None


def generate(database, settings, version_id, profile, expected_revision, user_id, progress, cancelled):
    with _CACHE_LOCK:
        return _generate(database, settings, version_id, profile, expected_revision, user_id, progress, cancelled)


def _generate(database, settings, version_id, profile, expected_revision, user_id, progress, cancelled):
    _, file, source = source_context(database, settings, version_id, user_id, edit=True)
    rev = revision(source)
    if rev != expected_revision:
        raise ValueError("排队期间原文件发生变化，请重新提交")
    root = directory(settings, version_id, profile, rev)
    root.parent.mkdir(parents=True, exist_ok=True)
    if ready(database, settings, version_id, profile, user_id):
        return {"version_id": version_id, "profile": profile, "reused": True}
    with tempfile.TemporaryDirectory(prefix=".editing-", dir=root.parent) as work:
        work = Path(work); target = work / "proxy.mov"
        progress(.05, "核对原片帧率、时间码和声道")
        original = probe(source, cancelled)
        if cancelled():
            raise InterruptedError("剪辑代理已取消")
        width, height = PROFILES[profile]
        if original["height"] > original["width"]:
            width, height = height, width
        command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-noautorotate",
                   "-i", str(source), "-map", f"0:{original['video_index']}", "-map", "0:a?", "-map_metadata", "0",
                   "-vf", f"scale='min(iw,{width})':'min(ih,{height})':force_original_aspect_ratio=decrease:force_divisible_by=2",
                   "-c:v", "prores_ks", "-profile:v", "0", "-pix_fmt", "yuv422p10le", "-threads", "2",
                   "-fps_mode", "passthrough", "-c:a", "pcm_s24le", "-movflags", "+faststart"]
        if original["timecode"]:
            command += ["-timecode", original["timecode"]]
        command.append(str(target))
        progress(.2, "生成 ProRes Proxy，保留音频轨道和声道")
        _run(command, cancelled, storage=work)
        progress(.85, "逐项核对代理与原片")
        actual = probe(target, cancelled)
        if abs(_display_aspect(actual) / _display_aspect(original) - 1) > Fraction(1, 10000):
            raise ValueError("代理与原片的显示宽高比不匹配")
        expected_matrix = scaled_matrix(original, actual["height"])
        if tuple(actual.get("display_matrix", IDENTITY)) != expected_matrix:
            set_proxy_matrix(target, expected_matrix)
            _, stream = _streams(target, cancelled)
            if display_matrix(stream) != expected_matrix:
                raise ValueError("代理与原片的显示方向不匹配")
            if expected_matrix != IDENTITY:
                actual["display_matrix"] = list(expected_matrix)
            else:
                actual.pop("display_matrix", None)
        for name in ("fps", "frames", "timecode", "audio"):
            if original[name] != actual[name]:
                raise ValueError("代理与原片不匹配：" + name)
        if abs(original["duration"] - actual["duration"]) > 1 / float(Fraction(original["fps"])):
            raise ValueError("代理时长与原片不匹配")
        source_context(database, settings, version_id, user_id, edit=True)
        if cancelled() or revision(source) != rev:
            raise InterruptedError("任务已取消或原文件发生变化")
        relative = Path(".nasAIProxy") / source.name / profile / rev[:8] / (source.stem + ".mov")
        manifest = {"schema": 1, "version_id": version_id, "profile": profile, "codec": "prores_proxy",
                    "source_name": source.name, "source_revision": rev, "source_bytes": source.stat().st_size,
                    "proxy_relative_path": relative.as_posix(), "original": original, "proxy": actual,
                    "proxy_bytes": target.stat().st_size,
                    "source_sample": sample_digest(source), "proxy_sample": sample_digest(target)}
        if cancelled() or revision(source) != rev:
            raise InterruptedError("原片已变化或任务已取消")
        (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        instructions = ("NAS AI Space 剪辑代理\n\n将本 ZIP 解压到原片所在文件夹，显示隐藏文件夹后打开 "
                        + relative.parent.as_posix() + "。原片不会被替换。\n\n"
                        "Resolve：媒体池选中原片 → 链接代理媒体 → 选择同名 MOV；播放菜单选择优先使用代理。\n"
                        "Premiere：项目面板选中原片 → Proxy → Attach Proxies；用 Toggle Proxies 核对。\n"
                        "Final Cut Pro：Relink Files → Proxy Media，按兼容性提示关联。\n"
                        "包内清单已核对画面方向、帧数、帧率、时间码、音频轨道和声道；请在自己的剪辑软件检查画面与声音。\n"
                        "代理采用 ProRes Proxy / PCM，侧重剪辑响应速度，体积可能大于高度压缩的原片。\n")
        if shutil.disk_usage(work).free < target.stat().st_size + MIN_FREE_BYTES:
            raise OSError("剩余空间不足，无法打包剪辑代理，请先清理缓存")
        with zipfile.ZipFile(work / "editing-proxy.zip", "w", compression=zipfile.ZIP_STORED) as archive:
            with target.open("rb") as input_file, archive.open(relative.as_posix(), "w", force_zip64=True) as output:
                while chunk := input_file.read(1024 * 1024):
                    if cancelled(): raise InterruptedError("剪辑代理已取消")
                    if shutil.disk_usage(work).free < MIN_FREE_BYTES:
                        raise OSError("剩余空间不足，剪辑代理打包已停止")
                    output.write(chunk)
            archive.write(work / "manifest.json", (relative.parent / "manifest.json").as_posix())
            archive.writestr("剪辑代理使用说明.txt", instructions)
        source_context(database, settings, version_id, user_id, edit=True)
        if cancelled() or revision(source) != rev:
            raise InterruptedError("任务已取消或原文件发生变化")
        if root.exists():
            raise RuntimeError("另一个任务已写入此代理，请刷新状态")
        work.rename(root)
    return {"version_id": version_id, "profile": profile, "frames": actual["frames"]}


def check_export_directory(settings, folder):
    if not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("关联目录已改变")
    for logical, physical in settings.mutation_roots:
        if folder.is_relative_to(logical):
            mapped = physical / folder.relative_to(logical)
            if (mapped.resolve() == mapped and mapped.is_dir() and os.path.samefile(folder, mapped)
                    and os.access(mapped, os.W_OK | os.X_OK)):
                return mapped
    raise PermissionError("没有可写维护挂载")


def publish_automatic(database, settings, payload, cancelled):
    """Publish only new current versions inside the still-authorized project binding."""
    vid, profile = int(payload["version_id"]), payload["profile"]
    with _CACHE_LOCK:
        if cancelled():
            raise InterruptedError("已取消自动写入")
        policy = database.fetchone(
            """SELECT e.directory,n.library_id FROM project_proxy_exports e
               JOIN project_nas_settings n ON n.project_id=e.project_id AND n.directory=e.directory
               JOIN projects p ON p.id=e.project_id AND p.status='active'
               JOIN libraries l ON l.id=n.library_id AND l.enabled=1
               JOIN assets a ON a.project_id=e.project_id
               JOIN asset_versions v ON v.asset_id=a.id AND a.cover_version_id=v.id
               WHERE v.id=? AND v.id>e.after_version AND e.profile=? AND v.archived_at IS NULL""",
            (vid, profile))
        if not policy:
            return None
        _, file, source = source_context(database, settings, vid)
        folder = Path(policy["directory"])
        if file["library_id"] != policy["library_id"] or not source.is_relative_to(folder):
            return None
        mapped = check_export_directory(settings, folder)
        parent = sidecar_parent(settings, source)
        if not parent.is_relative_to(mapped) or source.resolve() != source:
            raise ValueError("原片已不在授权目录")
        rev = payload["revision"]
        if revision(source) != rev:
            raise ValueError("原片已变化，未写入")
        needed = (directory(settings, vid, profile, rev) / "proxy.mov").stat().st_size
        if shutil.disk_usage(parent).free < needed + MIN_FREE_BYTES:
            raise OSError("原片目录剩余空间不足，剪辑代理已保留在缓存中")
        result = _publish_sidecar(database, settings, vid, profile, None, rev)
        database.audit("asset.editing_proxy.auto_export", "system", target_type="asset_version",
                       target_id=str(vid), detail=result)
        return result


def sidecar_parent(settings, source):
    source = source.resolve()
    if source.is_relative_to(settings.upload_root.resolve()):
        return source.parent
    for logical, physical in settings.mutation_roots:
        logical = logical.resolve()
        if source.is_relative_to(logical):
            mapped = (physical / source.relative_to(logical)).resolve()
            if mapped.is_relative_to(physical.resolve()) and mapped.is_file() and os.path.samefile(source, mapped):
                return mapped.parent
    raise PermissionError("此媒体库为只读。可下载代理包，经 SMB 解压到原片目录；直接写入需管理员配置可写维护挂载")


def publish_sidecar(database, settings, version_id, profile, user_id, expected_revision=None):
    if not _CACHE_LOCK.acquire(blocking=False):
        raise ValueError("剪辑代理正在处理，请稍后写入")
    try:
        return _publish_sidecar(database, settings, version_id, profile, user_id, expected_revision)
    finally:
        _CACHE_LOCK.release()


def _publish_sidecar(database, settings, version_id, profile, user_id, expected_revision=None):
    row, _, source = source_context(database, settings, version_id, user_id, edit=True)
    if expected_revision:
        from app.services.proxy_bundle import current_versions, inspect_version
        current_versions(database, row["project_id"], [version_id])
        checked = inspect_version(database, settings, version_id, profile, user_id)
        if not checked or checked[2]["source_revision"] != expected_revision:
            raise ValueError("原片或代理已变更，请刷新后重试")
        manifest = checked[2]
    else:
        manifest = ready(database, settings, version_id, profile, user_id)
    if not manifest:
        raise ValueError("请先生成并校验剪辑代理")
    parent = sidecar_parent(settings, source)
    if revision(source) != manifest["source_revision"]:
        raise ValueError("原片已变更，请刷新后重试")
    root = directory(settings, version_id, profile, manifest["source_revision"])
    parts = Path(manifest["proxy_relative_path"]).parts
    if not parts or parts[0] != ".nasAIProxy" or any(p in {"..", "."} for p in parts):
        raise ValueError("代理清单路径无效")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(parent, flags)
    try:
        for part in parts[:-1]:
            try: os.mkdir(part, mode=0o755, dir_fd=fd)
            except FileExistsError: pass
            child = os.open(part, flags, dir_fd=fd); os.close(fd); fd = child
        # Never overwrite any existing file, even when its name looks like ours.
        for name, src in ((parts[-1], root / "proxy.mov"), ("manifest.json", root / "manifest.json")):
            try: out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
            except FileExistsError:
                existing = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                if not stat.S_ISREG(os.fstat(existing).st_mode):
                    os.close(existing)
                    raise ValueError("目标位置不是普通文件，已停止写入")
                with os.fdopen(existing, "rb") as handle, src.open("rb") as expected:
                    if hashlib.file_digest(handle, "sha256").digest() != hashlib.file_digest(expected, "sha256").digest():
                        raise ValueError("目标目录已有不同文件，已停止写入")
                continue
            try:
                with os.fdopen(out, "wb") as output, src.open("rb") as input_file:
                    shutil.copyfileobj(input_file, output); output.flush(); os.fsync(output.fileno())
            except BaseException:
                os.unlink(name, dir_fd=fd); raise
    finally: os.close(fd)
    return {"ok": True, "relative_path": manifest["proxy_relative_path"]}


def clear_cache(database, settings, version_id, profile, user_id):
    if not _CACHE_LOCK.acquire(blocking=False):
        raise ValueError("剪辑代理正在生成，请等待结束或先取消任务")
    try:
        source_context(database, settings, version_id, user_id, edit=True)
        parent = directory(settings, version_id, profile, "unused").parent
        # All revisions of this version/profile; never touch original-side files.
        if parent.is_symlink(): raise ValueError("缓存目录无效")
        if parent.exists(): shutil.rmtree(parent)
        return {"ok": True}
    finally: _CACHE_LOCK.release()
