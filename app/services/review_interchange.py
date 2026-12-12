from __future__ import annotations

import io
import json
import re
import zipfile
from collections import defaultdict
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET


def _rate(value: float | None) -> tuple[Fraction, int, bool]:
    fps = float(value or 25)
    if not 1 <= fps <= 120:
        fps = 25
    nominal = round(fps)
    fractional = Fraction(nominal * 1000, 1001)
    if nominal in {24, 30, 48, 60, 120} and abs(fps - float(fractional)) < .012:
        return fractional, nominal, True
    return Fraction(nominal), nominal, False


def _start_frame(timecode: str, base: int, dropped: int) -> int:
    if not re.fullmatch(r"\d{2}:\d{2}:\d{2}[:;]\d{2,3}", timecode):
        raise ValueError("起始时间码格式应为 HH:MM:SS:FF")
    hours, minutes, seconds, frames = map(int, re.split(r"[:;]", timecode))
    if hours >= 24 or minutes >= 60 or seconds >= 60 or frames >= base:
        raise ValueError("起始时间码超出素材帧率允许的范围")
    if dropped and (minutes % 10 and seconds == 0 and frames < dropped):
        raise ValueError("起始时间码落在丢帧时间码跳过的位置")
    return (hours * 3600 + minutes * 60 + seconds) * base + frames - dropped * (hours * 54 + minutes - minutes // 10)


def _timecode(frame: int, base: int, dropped: int) -> str:
    if dropped:
        ten_minutes = base * 600 - dropped * 9
        minute = base * 60 - dropped
        blocks, remainder = divmod(frame, ten_minutes)
        frame += dropped * (9 * blocks + max(0, (remainder - dropped) // minute))
    seconds, frames = divmod(frame, base)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    separator = ";" if dropped else ":"
    return f"{hours % 24:02d}:{minutes:02d}:{seconds:02d}{separator}{frames:02d}"


def _xml_text(value: object) -> str:
    return "".join(ch for ch in str(value) if ch in "\t\n\r" or ord(ch) >= 32 and ch not in "\ufffe\uffff")


def _element(parent: ET.Element, tag: str, value: object) -> None:
    ET.SubElement(parent, tag).text = _xml_text(value)


def _source_timecode(first: dict, base: int, ntsc: bool) -> tuple[int, int]:
    if first.get("timecode_conflict"):
        raise ValueError("原片包含互相冲突的时间码，请先在剪辑软件核对")
    code = first.get("source_timecode") or "00:00:00:00"
    dropped = base // 15 if ";" in code and ntsc and base in {30, 60} else 0
    return _start_frame(code, base, dropped), dropped


def _reviewed_video_frames(rows: list[dict], fps: Fraction) -> int:
    duration = round(float(rows[0].get("duration") or 0) * fps)
    if duration <= 0:
        raise ValueError("缺少原片时长，请先核对素材索引")
    for row in rows:
        start = round(float(row.get("time_start") or 0) * fps)
        end = start if row.get("time_end") is None else round(float(row["time_end"]) * fps)
        if not 0 <= start < duration or not start <= end <= duration:
            raise ValueError("审阅时间点超出原片范围，请先核对评论时间")
    return duration


def _premiere_audio(
    media: ET.Element, file_media: ET.Element, video_clip: ET.Element, first: dict,
    fps: Fraction, duration: int, add_clip: Callable[[ET.Element, str, int, int], ET.Element],
) -> None:
    streams = first.get("audio_streams") or []
    if isinstance(streams, str):
        streams = json.loads(streams)
    if not streams:
        if first.get("audio_codec"):
            raise ValueError("缺少原片音轨信息，请先重建素材索引")
        return

    if not isinstance(streams, list) or any(not isinstance(stream, dict) for stream in streams):
        raise ValueError("原片音轨信息无效，请先重建素材索引")
    channel_counts = [stream.get("channels") for stream in streams]
    if any(type(count) is not int or count <= 0 for count in channel_counts) or sum(channel_counts) > 32:
        raise ValueError("独立声道导出需要明确的声道数，单个时间线支持 1 至 32 个输出声道")

    total = sum(channel_counts)
    source_audio = ET.SubElement(file_media, "audio")
    _element(source_audio, "channelcount", total)
    characteristics = ET.SubElement(source_audio, "samplecharacteristics")
    for key, tag in (("sample_rate", "samplerate"), ("depth", "depth")):
        values = {stream.get(key) for stream in streams}
        if len(values) == 1 and (value := values.pop()):
            _element(characteristics, tag, value)
    if not len(characteristics):
        source_audio.remove(characteristics)

    audio = ET.SubElement(media, "audio")
    _element(audio, "numOutputChannels", total)
    outputs = ET.SubElement(audio, "outputs")
    links = [(video_clip, "video", 1, None)]
    channel = 0
    stereo_group_count = 0
    for stream in streams:
        offset = stream.get("offset") or 0
        start = max(0, round(offset * fps))
        length = stream.get("duration")
        end = duration if length is None else min(duration, round((offset + length) * fps))
        stereo = stream["channels"] == 2 and stream.get("layout") == "stereo"
        if stereo and start < end:
            stereo_group_count += 1
        for index in range(stream["channels"]):
            channel += 1
            output = ET.SubElement(outputs, "group")
            _element(output, "index", channel)
            _element(output, "numchannels", 1)
            _element(output, "downmix", 0)
            _element(ET.SubElement(output, "channel"), "index", channel)
            track = ET.SubElement(audio, "track")
            if stereo:
                track.attrib.update(currentExplodedTrackIndex=str(index), totalExplodedTrackCount="2", premiereTrackType="Stereo")
            if start < end:
                audio_clip = add_clip(track, f"review-audio-{channel}", start, end)
                audio_clip.set("premiereChannelType", "stereo" if stereo else "mono")
                ET.SubElement(audio_clip, "file", id="review-file")
                source = ET.SubElement(audio_clip, "sourcetrack")
                _element(source, "mediatype", "audio")
                _element(source, "trackindex", channel)
                links.append((audio_clip, "audio", channel, stereo_group_count if stereo else None))
            _element(track, "outputchannelindex", channel)

    # XMEML links describe the same edit group from each member, including itself.
    for clip, _, _, _ in links:
        for other, kind, track_index, stereo_group in links:
            link = ET.SubElement(clip, "link")
            _element(link, "linkclipref", other.get("id"))
            _element(link, "mediatype", kind)
            _element(link, "trackindex", track_index)
            _element(link, "clipindex", 1)
            if stereo_group is not None:
                _element(link, "groupindex", stereo_group)


def _premiere(rows: list[dict], timecode: str, drop_frame: bool) -> bytes:
    first = rows[0]
    fps, base, ntsc = _rate(first["frame_rate"])
    dropped = base // 15 if drop_frame and ntsc and base in {30, 60} else 0
    start = _start_frame(timecode, base, dropped)
    root = ET.Element("xmeml", version="5")
    sequence = ET.SubElement(root, "sequence", id="review-sequence")

    def rate(parent: ET.Element) -> None:
        node = ET.SubElement(parent, "rate")
        _element(node, "timebase", base)
        _element(node, "ntsc", "TRUE" if ntsc else "FALSE")

    def put_timecode(parent: ET.Element, frame: int, drop_count: int) -> None:
        node = ET.SubElement(parent, "timecode")
        rate(node)
        _element(node, "string", _timecode(frame, base, drop_count))
        _element(node, "frame", frame)
        _element(node, "displayformat", "DF" if drop_count else "NDF")

    def video_format(parent: ET.Element) -> None:
        node = ET.SubElement(parent, "samplecharacteristics")
        rate(node)
        _element(node, "width", first.get("width") or 1920)
        _element(node, "height", first.get("height") or 1080)
        _element(node, "pixelaspectratio", "square")
        _element(node, "fielddominance", "none")

    _element(sequence, "name", f"{first['title']} V{first['version_number']} 审阅")
    duration = _reviewed_video_frames(rows, fps)
    _element(sequence, "duration", duration)
    rate(sequence)
    put_timecode(sequence, start, dropped)
    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    video_format(ET.SubElement(video, "format"))

    def add_clip(track: ET.Element, clip_id: str, begin: int, end: int) -> ET.Element:
        clip = ET.SubElement(track, "clipitem", id=clip_id)
        _element(clip, "name", first["file_name"])
        rate(clip)
        for key, value in (("duration", duration), ("start", begin), ("end", end), ("in", begin), ("out", end)):
            _element(clip, key, value)
        return clip

    video_start = max(0, round(float(first.get("video_offset") or 0) * fps))
    video_frames = first.get("video_frame_count") or round(float(first.get("video_duration") or 0) * fps)
    video_end = min(duration, video_start + video_frames) if video_frames else duration
    if video_end <= video_start:
        raise ValueError("原片画面时间范围无效，请先核对素材索引")
    clip = add_clip(ET.SubElement(video, "track"), "review-clip", video_start, video_end)
    file = ET.SubElement(clip, "file", id="review-file")
    filename = Path(first["file_name"]).name
    _element(file, "name", filename)
    _element(file, "pathurl", f"file://localhost/{quote(filename)}")
    rate(file)
    _element(file, "duration", duration)
    source_start, source_dropped = _source_timecode(first, base, ntsc)
    put_timecode(file, source_start, source_dropped)
    file_media = ET.SubElement(file, "media")
    video_format(ET.SubElement(file_media, "video"))
    _premiere_audio(media, file_media, clip, first, fps, duration, add_clip)
    for row in rows:
        start_frame = round(float(row["time_start"]) * fps)
        marker = ET.SubElement(sequence, "marker")
        _element(marker, "name", f"审阅 · {row['author']}")
        _element(marker, "comment", row["body"])
        _element(marker, "in", start_frame)
        end = round(float(row["time_end"]) * fps) if row["time_end"] is not None else -1
        _element(marker, "out", end if end > start_frame else -1)
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="utf-8")


def _edl_note_lines(text: str) -> list[str]:
    # Resolve truncates physical lines near 8 KiB. 1,600 Unicode characters
    # fit even with four-byte UTF-8, and the importer joins the lines as notes.
    return [text[i:i + 1600] for i in range(0, len(text), 1600)]


def _edl(rows: list[dict], timecode: str, drop_frame: bool) -> bytes:
    first = rows[0]
    fps, base, ntsc = _rate(first["frame_rate"])
    dropped = base // 15 if drop_frame and ntsc and base in {30, 60} else 0
    start = _start_frame(timecode, base, dropped)
    if first.get("duration"):
        _reviewed_video_frames(rows, fps)
    title = " ".join(first["title"].split())
    lines = [f"TITLE: {title} V{first['version_number']}", f"FCM: {'DROP FRAME' if dropped else 'NON-DROP FRAME'}", ""]
    # Resolve imports only one timeline marker at each starting frame.
    by_frame: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for row in rows:
        frame = round(float(row["time_start"]) * fps)
        end_frame = frame if row["time_end"] is None else round(float(row["time_end"]) * fps)
        text = " ".join(f"{row['author']}: {row['body']}".replace("|", "｜").split())
        by_frame[frame].append((max(0, end_frame - frame), text))

    for number, (frame, comments) in enumerate(by_frame.items(), 1):
        duration = max(1, max(length for length, _ in comments))
        begin = _timecode(start + frame, base, dropped)
        end = _timecode(start + frame + duration, base, dropped)
        lines.append(f"{number:03d}  001      V     C        {begin} {end} {begin} {end}")
        if len(comments) > 1:
            name = f"同帧审阅（{len(comments)} 条）"
            for length, text in comments:
                timing = f"{begin} → {_timecode(start + frame + length, base, dropped)}" if length else f"{begin} 单帧"
                lines.extend(_edl_note_lines(f"【{timing}】{text}"))
        else:
            name = comments[0][1]
            if len(name) > 120:
                lines.extend(_edl_note_lines(name))
                name = name[:119] + "…"
        lines += [f" |C:ResolveColorBlue |M:{name} |D:{duration}", ""]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _fcpxml(rows: list[dict], timecode: str, drop_frame: bool) -> bytes:
    first = rows[0]
    fps, base, ntsc = _rate(first.get("frame_rate"))
    dropped = base // 15 if drop_frame and ntsc and base in {30, 60} else 0
    timeline_start = _start_frame(timecode, base, dropped)
    source_start, _ = _source_timecode(first, base, ntsc)

    def seconds(frames: int) -> str:
        value = Fraction(frames, 1) / fps
        return f"{value.numerator}/{value.denominator}s" if value.denominator != 1 else f"{value.numerator}s"

    video = first.get("kind") == "video" and bool(first.get("file_name"))
    if video:
        duration = _reviewed_video_frames(rows, fps)
    else:
        duration = round(float(first.get("duration") or 0) * fps)
        end_frame = max(round(float(row.get("time_end") or row.get("time_start") or 0) * fps) + 1 for row in rows)
        duration = max(1, duration, end_frame)
    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", id="r1", frameDuration=seconds(1),
                  width=str(first.get("width") or 1920), height=str(first.get("height") or 1080))
    if video:
        filename = Path(first["file_name"]).name
        asset = ET.SubElement(resources, "asset", id="r2", name=_xml_text(filename),
                              start=seconds(source_start), duration=seconds(duration), hasVideo="1", format="r1")
        if first.get("audio_codec"):
            asset.set("hasAudio", "1")
        ET.SubElement(asset, "media-rep", kind="original-media", src=f"file://localhost/{quote(filename)}")
    event = ET.SubElement(ET.SubElement(root, "library"), "event", name="NAS AI Space 审阅")
    project = ET.SubElement(event, "project", name=_xml_text(f"{first['title']} V{first.get('version_number') or 0} 审阅"))
    sequence = ET.SubElement(project, "sequence", format="r1", duration=seconds(duration),
                             tcStart=seconds(timeline_start), tcFormat="DF" if dropped else "NDF")
    spine = ET.SubElement(sequence, "spine")
    clip = ET.SubElement(spine, "asset-clip" if video else "gap", name=_xml_text(first["title"]),
                         offset=seconds(timeline_start), start=seconds(source_start), duration=seconds(duration))
    if video:
        clip.set("ref", "r2")
    for row in rows:
        prefix = "" if row.get("visibility") == "external" else "【团队内部】"
        note = str(row["body"])
        if row.get("time_end") is not None:
            note += f"\n审阅范围：{row.get('time_start') or 0:g}–{row['time_end']:g} 秒"
        # Apple defines a marker as one frame. Preserve range ends in its note.
        ET.SubElement(clip, "marker", start=seconds(source_start + round(float(row.get("time_start") or 0) * fps)),
                      duration=seconds(1), value=_xml_text(f"{prefix}{row['author']}：{row['body']}"), note=_xml_text(note))
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="utf-8")


def _original_timeline(first: dict) -> tuple[str, bool]:
    if first.get("kind") != "video":
        # Project-wide FCPXML includes image and asset-level notes on separate gaps.
        return "00:00:00:00", False
    code = first.get("source_timecode")
    try:
        if first.get("timecode_conflict"):
            raise ValueError("原片包含互相冲突的时间码")
        if not isinstance(code, str) or not code or not first.get("frame_rate"):
            raise ValueError("缺少原片时间码或帧率")
        fps, base, ntsc = _rate(first["frame_rate"])
        if abs(float(first["frame_rate"]) - float(fps)) > .012:
            raise ValueError("原片帧率不适用于当前时间码格式")
        is_drop = ";" in code
        if is_drop and not (ntsc and base in {30, 60}):
            raise ValueError("原片的丢帧标记与帧率不匹配")
        _start_frame(code, base, base // 15 if is_drop else 0)
    except ValueError as exc:
        raise ValueError(f"《{first['title']}》版本 {first['version_number'] or 0}：{exc}。请核对素材，或选择手动填写时间线起点。") from exc
    return code, is_drop


def export_review_markers(
    rows: list[dict], format: str, timecode: str, drop_frame: bool, *, source_timeline: bool = False,
    media_manifest: bool = False,
) -> tuple[bytes, str, str]:
    groups = defaultdict(list)
    for row in rows:
        if format == "fcpxml" or row["time_start"] is not None and row["kind"] == "video":
            groups[(row.get("version_id"), row.get("asset_id"))].append(row)
    if not groups:
        raise ValueError("没有可导出的带时间点的视频审阅意见")
    build = {"premiere": _premiere, "edl": _edl, "fcpxml": _fcpxml}[format]
    suffix = {"premiere": ".xml", "edl": ".edl", "fcpxml": ".fcpxml"}[format]
    files = {}
    sources = {}
    manifest = []
    for (version_id, asset_id), group in groups.items():
        first = group[0]
        title = re.sub(r"[^\w-]+", "-", first["title"]).strip("-")[:100] or "review"
        start, is_drop = _original_timeline(first) if source_timeline else (timecode, drop_frame)
        name = f"{title}-v{first['version_number'] or 0}-{version_id or 'asset-' + str(asset_id)}{suffix}"
        files[name] = build(group, start, is_drop)
        if media_manifest and first.get("kind") == "video" and first.get("file_name"):
            # Map references within this export only. Never include NAS paths or file IDs.
            key = ("file", first["source_file_id"]) if first.get("source_file_id") else ("entry", name)
            manifest.append({
                "entry": name, "source": sources.setdefault(key, len(sources) + 1),
                "name": Path(first["file_name"]).name, "size": first.get("source_bytes") or 0,
                "title": first["title"], "version": first["version_number"],
            })
    if media_manifest:
        files["media.json"] = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    if len(files) == 1:
        name, data = next(iter(files.items()))
        return data, name, "text/plain; charset=utf-8" if format == "edl" else "application/xml"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue(), f"review-{format}.zip", "application/zip"
