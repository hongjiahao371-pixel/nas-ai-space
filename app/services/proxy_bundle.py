"""Bounded memory ZIP export for verified current project editing proxies."""
from __future__ import annotations

import json
import os
import re
import stat
import zipfile

from app.services import editing_proxy


def current_versions(db, project_id, ids):
    marks = ",".join("?" for _ in ids)
    found = db.fetchall(f"""SELECT v.id FROM assets a JOIN asset_versions v
        ON v.asset_id=a.id AND v.id=a.cover_version_id
        WHERE a.project_id=? AND v.archived_at IS NULL AND v.kind='video' AND v.id IN ({marks})""",
        [project_id, *ids])
    if len(found) != len(ids):
        raise ValueError("素材已换版、移除或不属于本项目，请重新选择")


def inspect_version(db, settings, vid, profile, uid):
    row, _, source = editing_proxy.source_context(db, settings, vid, uid, edit=True)
    rev = editing_proxy.revision(source)
    root = editing_proxy.directory(settings, vid, profile, rev)
    root = root.absolute()
    cache = settings.cache_dir.resolve()
    if root.resolve() != cache / "editing-proxies" / str(vid) / profile / rev:
        raise ValueError("代理目录异常")
    if (root / "manifest.json").is_symlink():
        raise ValueError("代理清单无效")
    manifest = editing_proxy.ready(db, settings, vid, profile, uid)
    if not manifest:
        return None
    target = root / "proxy.mov"
    props = target.lstat()
    if (not stat.S_ISREG(props.st_mode) or not isinstance(manifest, dict)
            or manifest.get("version_id") != vid or manifest.get("profile") != profile
            or manifest.get("source_revision") != rev or manifest.get("proxy_bytes") != props.st_size
            or manifest.get("codec") != "prores_proxy"):
        raise ValueError("请重新生成该版本的代理")
    return target, source, manifest, row["asset_id"]


def inspect_batch(db, settings, project_id, ids, profile, uid, admin=False):
    current_versions(db, project_id, ids)
    items = []
    for vid in ids:
        item = {"version_id": vid, "status": "unavailable", "writable": False}
        items.append(item)
        try:
            result = inspect_version(db, settings, vid, profile, uid)
        except PermissionError:
            raise
        except (OSError, ValueError):
            continue
        if not result:
            item["status"] = "pending"
            continue
        _, source, manifest, _ = result
        item.update(status="ready", revision=manifest["source_revision"], size=manifest["proxy_bytes"])
        if admin:
            try:
                editing_proxy.sidecar_parent(settings, source)
                item["writable"] = True
            except OSError:
                pass
    return items


class _Sink:
    # ZipFile writes data descriptors when a stream cannot seek.
    def __init__(self):
        self.data = bytearray()

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def flush(self):
        pass

    def read(self):
        data = bytes(self.data)
        self.data.clear()
        return data


def stream(db, settings, project_id, revisions, profile, uid):
    sink = _Sink()
    entries = []
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED) as archive:
        for vid, expected in revisions.items():
            current_versions(db, project_id, [vid])
            result = inspect_version(db, settings, vid, profile, uid)
            if not result or result[2]["source_revision"] != expected:
                raise ValueError("剪辑代理已更改，请重新下载")
            target, source, manifest, aid = result
            # Never derive archive directories from an uploaded path or title.
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", source.stem).strip(" .") or "proxy"
            if re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", stem):
                stem = "_" + stem
            name = f"asset-{aid}-v{vid}/{stem}.mov"
            entries.append({"asset_id": aid, "version_id": vid, "source_name": source.name, "path": name,
                            "profile": profile, "original": manifest["original"], "proxy": manifest["proxy"]})
            with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fp:
                props = os.fstat(fp.fileno())
                if not stat.S_ISREG(props.st_mode) or props.st_size != manifest["proxy_bytes"]:
                    raise ValueError("剪辑代理已失效")
                with archive.open(name, "w", force_zip64=True) as output:
                    while data := fp.read(1024 * 1024):
                        output.write(data)
                        yield sink.read()
                    if fp.tell() != props.st_size:
                        raise ValueError("剪辑代理读取不完整")
            yield sink.read()
        archive.writestr("manifest.json", json.dumps(entries, ensure_ascii=False, indent=2))
    yield sink.read()
