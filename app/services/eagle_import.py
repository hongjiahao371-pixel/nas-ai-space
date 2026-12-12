"""Read, but never execute, the metadata shipped inside an Eagle export."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class EagleAsset:
    title: str
    description: str
    rating: int
    tags: list[str]
    folder_paths: list[tuple[str, ...]]
    colors: list[str]


def _read_metadata(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            raw = handle.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            return {}
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _palette(item: dict) -> list[str]:
    colors = []
    for entry in (*_list(item.get("palettes"))[:20], *_list(item.get("colors"))[:20]):
        value = entry.get("color") if isinstance(entry, dict) else entry
        if isinstance(value, str) and re.fullmatch(r"#?[a-fA-F0-9]{6}", value):
            colors.append("#" + value.lstrip("#").lower())
        elif isinstance(value, list) and len(value) >= 3 and all(type(channel) is int and 0 <= channel <= 255 for channel in value[:3]):
            colors.append("#{:02x}{:02x}{:02x}".format(*value[:3]))
    return list(dict.fromkeys(colors))[:12]


def _folder_paths(folders: list) -> dict[str, tuple[str, ...]]:
    result = {}
    pending = [(entry, ()) for entry in reversed(folders)]
    while pending:
        entry, parent = pending.pop()
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        name = str(entry["name"]).strip()[:120]
        if not name:
            continue
        path = (*parent, name)
        folder_id = entry.get("id")
        if isinstance(folder_id, str):
            result[folder_id] = path
        pending.extend((child, path) for child in reversed(_list(entry.get("children"))))
    return result


def read_eagle_export(root: Path) -> tuple[dict[Path, EagleAsset | None], set[Path], list[tuple[str, ...]]]:
    metadata_names = {"metadata.json", "pack.json", "eaglepack.json"}
    files = [file for file in root.rglob("*") if file.is_file()]
    metadata = {file: _read_metadata(file) for file in files if file.name.lower() in metadata_names}
    skip = {file for file in metadata}
    by_filename: dict[str, list[Path]] = {}
    by_id: dict[str, list[Path]] = {}
    local: dict[Path, list[Path]] = {}
    for file in files:
        if file in metadata:
            continue
        if file.stem.lower().endswith(("_thumbnail", "-thumbnail")) or file.name == ".DS_Store":
            skip.add(file)
            continue
        by_filename.setdefault(file.name, []).append(file)
        by_id.setdefault(file.parent.name.removesuffix(".info"), []).append(file)
        local.setdefault(file.parent, []).append(file)
    paths = {}
    entries = []
    for source, data in metadata.items():
        if not source.parent.name.endswith(".info"):
            for tree in (data, data.get("library")):
                if isinstance(tree, dict):
                    paths.update(_folder_paths([tree.get("folder"), *_list(tree.get("folders"))]))
        for key in ("items", "images", "assets"):
            entries.extend((source.parent, entry, False) for entry in _list(data.get(key)) if isinstance(entry, dict))
        if data.get("name") and (source.parent.name.endswith(".info") or "ext" in data):
            entries.append((source.parent, data, True))
    assets: dict[Path, EagleAsset | None] = {}
    for directory, item, sidecar in sorted(entries, key=lambda entry: entry[2]):
        name = str(item.get("name") or "").strip()
        extension = str(item.get("ext") or item.get("extension") or "").lstrip(".")
        filename = f"{name}.{extension}" if extension and not name.lower().endswith(f".{extension.lower()}") else name
        item_id = item.get("id")
        candidates = local.get(directory, []) if sidecar else []
        if not candidates and isinstance(item_id, str):
            candidates = by_id.get(item_id, [])
        exact = [file for file in candidates if file.name == filename]
        if not exact and isinstance(item.get("path"), str):
            specified = (directory / item["path"]).resolve()
            if specified.is_relative_to(root) and specified in by_filename.get(specified.name, []):
                exact = [specified]
        if not exact:
            exact = candidates if len(candidates) == 1 else by_filename.get(filename, [])
        if len(exact) != 1:
            continue
        target = exact[0]
        if item.get("isDeleted") is True:
            assets[target] = None
            continue
        if target in assets and assets[target] is None:
            continue
        previous = assets.get(target)
        try:
            rating = max(0, min(5, int(item.get("rating") or item.get("star") or 0)))
        except (ValueError, TypeError, OverflowError):
            rating = 0
        tags = [" ".join(tag.replace(",", "、").replace("，", "、").split())[:40]
                for tag in _list(item.get("tags")) if isinstance(tag, str)][:100]
        folders = [paths.get(folder, (f"Eagle {folder[:40]}",)) for folder in _list(item.get("folders"))
                   if isinstance(folder, str) and folder][:50]
        if not folders and previous:
            folders = previous.folder_paths
        if not folders:
            folders = [tuple(part[:120] for part in target.parent.relative_to(root).parts if not part.endswith(".info"))]
        assets[target] = EagleAsset(
            name or target.name,
            str(item.get("annotation") or item.get("description") or (previous.description if previous else ""))[:4000],
            rating if "rating" in item or "star" in item or not previous else previous.rating,
            list(dict.fromkeys((previous.tags if previous else []) + [tag for tag in tags if tag])),
            folders,
            _palette(item) or (previous.colors if previous else []),
        )
    return assets, skip, list(dict.fromkeys(paths.values()))
