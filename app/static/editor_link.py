"""NAS AI Space 本地剪辑代理关联工具，Python 3.10+，仅使用标准库。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import url2pathname
import xml.etree.ElementTree as ET


def sample_digest(path):
    """Bounded sampling for detecting mismatched copies across different mounts."""
    size = path.stat().st_size
    block = 65536
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for offset in (0, max(0, (size-block)//2), max(0, size-block)):
            stream.seek(offset)
            digest.update(stream.read(block))
    return digest.hexdigest()


def find_proxy(source, profile):
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"需要本机原片文件 {source}")
    source = source.resolve(strict=True)
    base = source.parent / ".nasAIProxy" / source.name / profile
    if base.resolve() != base or not base.is_dir():
        raise ValueError(f"找不到原片旁的代理目录 {source}")
    candidates = [p for p in base.iterdir() if re.fullmatch("[0-9a-f]{8}", p.name)]
    if len(candidates) != 1 or candidates[0].is_symlink():
        raise ValueError(f"请先核对版本，只保留一份匹配的代理目录 {base}")
    folder = candidates[0]
    proxy = folder / (source.stem + ".mov")
    manifest = folder / "manifest.json"
    if (not proxy.is_file() or proxy.is_symlink() or manifest.is_symlink()
            or not manifest.is_file() or manifest.stat().st_size > 65536):
        raise ValueError(f"缺失或无效的代理清单或视频 {folder}")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("无效清单")
    expected = dict(schema=1, profile=profile, codec="prores_proxy", source_name=source.name,
                    source_bytes=source.stat().st_size, proxy_bytes=proxy.stat().st_size,
                    proxy_relative_path=proxy.relative_to(source.parent).as_posix(),
                    source_sample=sample_digest(source), proxy_sample=sample_digest(proxy))
    if (not re.fullmatch(folder.name+"[0-9a-f]{16}", str(data.get("source_revision")))
            or any(data.get(k) != v for k, v in expected.items())):
        raise ValueError(f"清单过旧或文件不匹配，请重新生成代理 {source}")
    for field in ("fps", "frames", "timecode", "audio"):
        if data["original"][field] != data["proxy"][field]:
            raise ValueError(f"代理 {field} 不匹配 {source}")
    return source, proxy


def fcpxml(xml, pairs):
    if xml.stat().st_size > 16*1024*1024:
        raise ValueError("请使用 16 MB 内的审阅 FCPXML")
    raw = xml.read_text(encoding="utf-8-sig")
    if "<!ENTITY" in raw.upper() or "\x00" in raw:
        raise ValueError("不支持包含实体声明的文件")
    root = ET.fromstring(raw)
    if root.tag != "fcpxml":
        raise ValueError("请选择 FCPXML")
    matched = set()
    for asset in root.findall("./resources/asset"):
        originals = asset.findall("./media-rep[@kind='original-media']")
        if len(originals) != 1:
            continue
        url = urlsplit(originals[0].get("src", ""))
        if url.scheme != "file" or url.netloc not in ("", "localhost") or url.query or url.fragment:
            continue
        source = Path(url2pathname(url.path))
        if source not in pairs:
            continue
        if asset.find("./media-rep[@kind='proxy-media']") is not None:
            raise ValueError(f"已有代理，未覆盖 {source}")
        index = list(asset).index(originals[0])
        asset.insert(index+1, ET.Element("media-rep", kind="proxy-media", src=pairs[source].as_uri()))
        matched.add(source)
    if matched != pairs.keys():
        raise ValueError("有原片未匹配，请先将 FCPXML 中的媒体路径定位到本机绝对路径")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
            + ET.tostring(root, encoding="unicode"))


def premiere(pairs):
    rows = [[str(src), str(dst), src.stat().st_size, dst.stat().st_size] for src, dst in pairs.items()]
    return """// NAS AI Space. Check the file list before running in Premiere Pro.
(function(rows) {
    var files = {}, jobs = [], linked = 0, failed = 0;
    for (var i = 0; i < rows.length; ++i) {
        var row = rows[i], src = new File(row[0]), dst = new File(row[1]);
        if (src.exists && dst.exists && src.length === row[2] && dst.length === row[3])
            files["@" + src.fsName] = dst.fsName;
    }
    function scan(bin) {
        for (var n = 0; n < bin.children.numItems; n++) {
            var item = bin.children[n];
            if (item.type === ProjectItemType.BIN) { scan(item); continue; }
            try {
                var path = item.getMediaPath();
                if (!path || item.hasProxy() || !item.canProxy()) continue;
                var proxy = files["@" + new File(path).fsName];
                if (proxy) jobs.push([item, proxy]);
            } catch (e) { failed++; }
        }
    }
    scan(app.project.rootItem);
    if (!jobs.length) { alert("No matching clips without proxies."); return; }
    if (!confirm("Attach proxies to " + jobs.length + " matching project clips?")) return;
    for (var j = 0; j < jobs.length; ++j) {
        try {
            var clip = jobs[j][0];
            if (!clip.hasProxy() && clip.attachProxy(jobs[j][1], 0) === 0 && clip.hasProxy()) linked++;
            else failed++;
        } catch (e) { failed++; }
    }
    alert("Linked: " + linked + "  Errors: " + failed + ". Check before saving.");
})(""" + json.dumps(rows, ensure_ascii=True) + ");\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="已有对应代理目录的本机原片")
    parser.add_argument("--profile", choices=("720p","1080p"), default="720p")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fcpxml", type=Path, help="输入已定位的 FCPXML，输出关联后的新 FCPXML")
    mode.add_argument("--premiere", action="store_true", help="生成供 Premiere 运行的 JSX，不自动执行")
    parser.add_argument("-o", "--output", type=Path, required=True, help="新文件路径，不覆盖已有文件")
    args = parser.parse_args()
    try:
        if args.output.suffix.lower() != (".jsx" if args.premiere else ".fcpxml"):
            raise ValueError("输出扩展名应为 .jsx 或 .fcpxml")
        pairs = dict(find_proxy(src, args.profile) for src in args.sources)
        result = premiere(pairs) if args.premiere else fcpxml(args.fcpxml, pairs)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(result)
        print(f"已核对 {len(pairs)} 组，输出含本机路径，请勿公开分享 {args.output}")
    except (OSError, TypeError, KeyError, ET.ParseError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
