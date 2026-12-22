"""NAS AI Space 审阅时间线检查与剪辑代理关联工具，Python 3.10+，仅使用标准库。"""
import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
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


def _read_timeline(xml):
    if xml.stat().st_size > 16*1024*1024:
        raise ValueError("请使用 16 MB 内的单条审阅时间线")
    raw = xml.read_text(encoding="utf-8-sig")
    if "<!ENTITY" in raw.upper() or "\x00" in raw:
        raise ValueError("不支持包含实体声明的文件")
    return raw


def fcpxml(xml, pairs):
    root = ET.fromstring(_read_timeline(xml))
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


@dataclass
class Timeline:
    rate: Fraction
    mode: str
    markers: list[tuple[int, int]]  # Absolute starting frame, length in frames
    start: int = 0
    duration: int = 0
    source: int = 0
    original: str = ""


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _one(parent, path):
    entries = parent.findall(path)
    _require(len(entries) == 1, f"需要一个 {path}，请选择单条审阅时间线")
    return entries[0]


def _rate(value):
    rate = Fraction(value)
    base = round(rate)
    _require(1 <= base <= 120, "帧率超出范围")
    if rate == base:
        return rate
    ntsc = Fraction(base * 1000, 1001)
    _require(base in {24, 30, 48, 60, 120} and abs(rate-ntsc) <= Fraction(1, 1000), "帧率无效")
    return ntsc


def _drop(rate, mode):
    if mode == "NDF":
        return 0
    _require(mode == "DF" and rate in (Fraction(30000, 1001), Fraction(60000, 1001)),
             "丢帧格式与帧率不符")
    return round(rate) // 15


def _tc(value, rate, mode):
    skip = _drop(rate, mode)
    base = round(rate)
    _require(re.fullmatch(r"\d\d:\d\d:\d\d" + (";" if skip else ":") + r"\d{2,3}", value),
             "时间码格式与丢帧设置不一致")
    h, m, s, f = map(int, re.split(r"[:;]", value))
    _require(h < 24 and m < 60 and s < 60 and f < base and not (m % 10 and not s and f < skip),
             f"无效或跳过的时间码 {value}")
    minutes = h * 60 + m
    return (minutes * 60 + s) * base + f - (minutes - minutes // 10) * skip


def _local_url(uri, filename=None):
    # Never open a path supplied by a downloaded document, including network shares.
    ref = urlsplit(uri)
    path = unquote(ref.path, errors="strict")
    _require(ref.scheme == "file" and ref.netloc in ("localhost", "") and not ref.query and not ref.fragment
             and not re.search(r"%(?![0-9a-fA-F]{2})|%2[fF]", ref.path)
             and path.startswith("/") and not re.search(r"[\x00-\x1f\\]", path)
             and all(part not in ("", ".", "..") for part in path[1:].split("/")), "请检查本地媒体路径")
    if filename is not None:
        _require(filename == path.split("/")[-1], "原片名称与引用路径不符")
    return path


def _premiere_check(root):
    seq = _one(root, "sequence")
    base = int(seq.findtext("rate/timebase", "0"))
    ntsc = seq.findtext("rate/ntsc")
    _require(ntsc in ("TRUE", "FALSE"), "缺少 NTSC 标记")
    rate = _rate(Fraction(base * 1000, 1001) if ntsc == "TRUE" else base)
    for node in seq.iter("rate"):
        _require(node.findtext("ntsc") == ntsc and node.findtext("timebase") == str(base), "素材与序列帧率不一致")

    def timecode(parent):
        tc = _one(parent, "timecode")
        mode = tc.findtext("displayformat")
        when = _tc(tc.findtext("string", ""), rate, mode)
        _require(when == int(tc.findtext("frame", "-1")), "时间码与起始帧不一致")
        return when, mode

    start, mode = timecode(seq)
    duration = int(seq.findtext("duration", "0"))
    file = _one(seq, "media/video/track/clipitem/file")
    _require(len(seq.findall(".//pathurl")) == 1, "只支持引用一份原片的时间线")
    original = _local_url(file.findtext("pathurl", ""), file.findtext("name", ""))
    source, _ = timecode(file)
    _require(duration > 0 and int(file.findtext("duration", "0")) == duration, "原片与序列长度不符")
    clips = seq.findall("media/*/track/clipitem")
    ids = {clip.get("id") for clip in clips}
    _require(len(ids) == len(clips) and all(ids) and file.get("id"), "片段标识缺失或重复")
    for clip in clips:
        _require(_one(clip, "file").get("id") == file.get("id"), "音画原片引用不一致")
        links = [link.text for link in clip.findall("link/linkclipref")]
        if links or len(clips) > 1:
            _require(len(links) == len(ids) and set(links) == ids, "音画片段关联不完整")
        begin, end, left, right = (int(clip.findtext(tag, "-1")) for tag in ("start", "end", "in", "out"))
        _require(0 <= begin < end <= duration and (left, right) == (begin, end), "片段范围与原片不符")
    markers = []
    for marker in seq.findall("marker"):
        pos = int(marker.findtext("in", "-1"))
        end = int(marker.findtext("out", "-2"))
        _require(0 <= pos < duration and (end == -1 or pos < end <= duration), "Premiere 标记越界")
        markers.append((start+pos, 1 if end == -1 else end-pos))
    return Timeline(rate, mode, markers, start, duration, source, original)


def _fcp_check(root):
    fmt = _one(root, "resources/format")
    seq = _one(root, "library/event/project/sequence")
    _require(fmt.get("id") and seq.get("format") == fmt.get("id"), "序列格式引用错误")

    def seconds(node, key):
        value = node.get(key, "")
        _require(re.fullmatch(r"\d+(?:/\d+)?s", value), f"{key} 时间无效")
        return Fraction(value[:-1])

    step = seconds(fmt, "frameDuration")
    rate = _rate(1 / step)
    _require(step * rate == 1, "帧时长与帧率不符")

    def frames(node, key):
        value = seconds(node, key) * rate
        _require(value.denominator == 1, f"{key} 未对齐帧边界")
        return int(value)

    mode = seq.get("tcFormat")
    _drop(rate, mode)
    start = frames(seq, "tcStart")
    duration = frames(seq, "duration")
    clip = _one(seq, "spine/*")
    source = frames(clip, "start")
    _require(duration > 0 and frames(clip, "offset") == start and frames(clip, "duration") == duration,
             "片段与序列时间不符")
    original = ""
    if clip.tag == "asset-clip":
        asset = _one(root, "resources/asset")
        _require(asset.get("id") and asset.get("id") != fmt.get("id") and clip.get("ref") == asset.get("id")
                 and asset.get("format") == fmt.get("id"), "FCPXML 素材引用错误")
        _require(frames(asset, "start") == source and frames(asset, "duration") == duration, "原片范围不符")
        media = _one(asset, "media-rep[@kind='original-media']")
        original = _local_url(media.get("src", ""), asset.get("name", ""))
        proxies = asset.findall("media-rep[@kind='proxy-media']")
        _require(len(proxies) <= 1 and (not proxies or _local_url(proxies[0].get("src", "")) != original),
                 "代理引用重复或指向原片")
    else:
        _require(clip.tag == "gap" and not root.findall("resources/asset"), "不支持此片段类型")
    markers = []
    for marker in clip.findall("marker"):
        pos = frames(marker, "start") - source
        _require(0 <= pos < duration and frames(marker, "duration") == 1, "FCPXML 标记范围错误")
        markers.append((start+pos, 1))
    return Timeline(rate, mode, markers, start, duration, source, original)


def _edl_check(text, rate):
    _require(rate, "单独检查 EDL 需提供 --fps，例如 --fps 29.97")
    lines = text.splitlines()
    _require(len(lines) > 2 and lines[0].startswith("TITLE: "), "EDL 缺少标题")
    mode = {"FCM: DROP FRAME": "DF", "FCM: NON-DROP FRAME": "NDF"}.get(lines[1])
    day = 86400 * round(rate) - 1296 * _drop(rate, mode)
    markers = []
    pending = None
    for number, line in enumerate(lines[2:], 3):
        if not line.strip():
            continue
        if pending is None:
            fields = line.split()
            _require(len(fields) == 8 and fields[0] == f"{len(markers)+1:03d}" and fields[1:4] == ["001", "V", "C"]
                     and fields[4:6] == fields[6:8], f"EDL 第 {number} 行事件引用不符")
            pending = tuple(_tc(tc, rate, mode) for tc in fields[4:6])
        elif line.startswith(" |C:"):
            label = re.fullmatch(r" \|C:\S+ \|M:.+ \|D:(\d+)", line)
            start, end = pending
            length = (end-start) % day
            _require(label and length and int(label[1]) == length, f"EDL 第 {number} 行标记时长不符")
            markers.append((start, length))
            pending = None
        elif "|" in line or re.match(r"^\d{3,}  001 +V +C +\d\d:", line):
            raise ValueError(f"EDL 第 {number} 行标记格式错误")
    _require(pending is None and len({m[0] for m in markers}) == len(markers), "EDL 标记缺失或同帧重复")
    return Timeline(rate, mode, markers)


def check_timelines(paths, fps=None, media=None):
    """Inspect a single exported review timeline in one or more formats."""
    _require(paths, "请选择审阅时间线")
    rate = _rate(fps) if fps is not None else None
    results = {}
    for path in sorted(paths, key=lambda p: p.suffix.lower() == ".edl"):
        kind = path.suffix.lower()
        _require(kind in (".xml", ".fcpxml", ".edl") and kind not in results,
                 "每次仅检查同一时间线的 XML、FCPXML、EDL 各一份")
        raw = _read_timeline(path)
        if kind == ".edl":
            result = _edl_check(raw, rate)
        else:
            root = ET.fromstring(raw)
            _require(root.tag == ("xmeml" if kind == ".xml" else "fcpxml"), "格式与扩展名不符")
            result = _premiere_check(root) if kind == ".xml" else _fcp_check(root)
        _require(result.markers, "时间线没有审阅标记")
        _require(rate is None or result.rate == rate, "各文件或指定的帧率不一致")
        rate = result.rate
        results[kind] = result
    xml = results.get(".xml")
    fcp = results.get(".fcpxml")
    edl = results.get(".edl")
    ref = xml or fcp
    if media:
        _require(ref and ref.original and media.is_file() and _local_url(media.absolute().as_uri()) == ref.original,
                 "指定原片不存在或与时间线路径不符")
    if xml and fcp:
        _require((xml.start, xml.duration, xml.mode, xml.source, xml.original) ==
                 (fcp.start, fcp.duration, fcp.mode, fcp.source, fcp.original), "两份 XML 的时间线或原片引用不符")
        _require(sorted(m[0] for m in xml.markers) == sorted(m[0] for m in fcp.markers), "两份 XML 标记位置或数量不符")
    if ref and edl:
        # Resolve merges same-frame comments and retains the longest range. FCPXML
        # uses single-frame markers with ranges as free text, so compare starts only.
        day = 86400 * round(rate) - 1296 * _drop(rate, ref.mode)
        expected = {}
        for pos, length in ref.markers:
            expected[pos % day] = max(length, expected.get(pos % day, 0))
        _require(ref.mode == edl.mode and set(expected) == {m[0] for m in edl.markers},
                 "EDL 与 XML 的时间码或标记位置不符")
        _require(not xml or expected == dict(edl.markers), "EDL 与 Premiere 标记时长不符")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="本机原片，或检查模式下同一时间线的导出文件")
    parser.add_argument("--profile", choices=("720p","1080p"), default="720p")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fcpxml", type=Path, help="输入已定位的 FCPXML，输出关联后的新 FCPXML")
    mode.add_argument("--premiere", action="store_true", help="生成供 Premiere 运行的 JSX，不自动执行")
    mode.add_argument("--check", action="store_true", help="只读检查 NAS AI Space 审阅 XML、FCPXML、EDL")
    parser.add_argument("--fps", help="单独检查 EDL 时必填，例如 25、29.97 或 30000/1001")
    parser.add_argument("--media", type=Path, help="另行核对 XML 引用的本机原片路径与文件是否存在")
    parser.add_argument("-o", "--output", type=Path, help="生成模式的新文件路径，不覆盖已有文件")
    args = parser.parse_args()
    try:
        if args.check:
            if args.output:
                parser.error("只读检查无需输出路径")
            timelines = check_timelines(args.sources, args.fps, args.media)
            for suffix, timeline in timelines.items():
                status = ""
                if timeline.original:
                    status = " · 指定原片路径匹配" if args.media else " · 未核对本机原片，可用 --media 指定"
                print(f"{suffix} · {timeline.rate} fps · {timeline.mode} · {len(timeline.markers)} 个标记{status}")
            print("离线结构检查通过，请继续在剪辑软件中核对导入结果。")
            return
        if args.fps or args.media or not args.output:
            parser.error("生成代理关联文件需指定 -o，--fps 和 --media 仅用于 --check")
        if args.output.suffix.lower() != (".jsx" if args.premiere else ".fcpxml"):
            raise ValueError("输出扩展名应为 .jsx 或 .fcpxml")
        pairs = dict(find_proxy(src, args.profile) for src in args.sources)
        result = premiere(pairs) if args.premiere else fcpxml(args.fcpxml, pairs)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(result)
        print(f"已核对 {len(pairs)} 组，输出含本机路径，请勿公开分享 {args.output}")
    except (OSError, TypeError, KeyError, ET.ParseError, ValueError, ZeroDivisionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
