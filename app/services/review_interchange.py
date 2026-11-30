from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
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

    def video_format(parent: ET.Element) -> None:
        node = ET.SubElement(parent, "samplecharacteristics")
        rate(node)
        _element(node, "width", first.get("width") or 1920)
        _element(node, "height", first.get("height") or 1080)
        _element(node, "pixelaspectratio", "square")
        _element(node, "fielddominance", "none")

    _element(sequence, "name", f"{first['title']} V{first['version_number']} 审阅")
    duration = max(1, round(float(first["duration"] or 0) * fps), max(
        round(float(row["time_end"] if row["time_end"] is not None else row["time_start"]) * fps) + 1 for row in rows
    ))
    _element(sequence, "duration", duration)
    rate(sequence)
    tc = ET.SubElement(sequence, "timecode")
    rate(tc)
    _element(tc, "string", _timecode(start, base, dropped))
    _element(tc, "frame", start)
    _element(tc, "displayformat", "DF" if dropped else "NDF")
    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    video_format(ET.SubElement(video, "format"))
    track = ET.SubElement(video, "track")
    clip = ET.SubElement(track, "clipitem", id="review-clip")
    _element(clip, "name", first["file_name"])
    rate(clip)
    for key, value in (("duration", duration), ("start", 0), ("end", duration), ("in", 0), ("out", duration)):
        _element(clip, key, value)
    file = ET.SubElement(clip, "file", id="review-file")
    filename = Path(first["file_name"]).name
    _element(file, "name", filename)
    _element(file, "pathurl", f"file://localhost/{quote(filename)}")
    rate(file)
    _element(file, "duration", duration)
    video_format(ET.SubElement(ET.SubElement(file, "media"), "video"))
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


def _edl(rows: list[dict], timecode: str, drop_frame: bool) -> bytes:
    first = rows[0]
    fps, base, ntsc = _rate(first["frame_rate"])
    dropped = base // 15 if drop_frame and ntsc and base in {30, 60} else 0
    start = _start_frame(timecode, base, dropped)
    title = " ".join(first["title"].split())
    lines = [f"TITLE: {title} V{first['version_number']}", f"FCM: {'DROP FRAME' if dropped else 'NON-DROP FRAME'}", ""]
    for number, row in enumerate(rows, 1):
        frame = round(float(row["time_start"]) * fps)
        duration = max(1, round(float(row["time_end"] or row["time_start"]) * fps) - frame)
        begin = _timecode(start + frame, base, dropped)
        end = _timecode(start + frame + duration, base, dropped)
        content = " ".join(f"{row['author']}: {row['body']}".replace("|", "｜").split())
        lines += [f"{number:03d}  001      V     C        {begin} {end} {begin} {end}",
                  f" |C:ResolveColorBlue |M:{content} |D:{duration}", ""]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def export_review_markers(
    rows: list[dict], format: str, timecode: str, drop_frame: bool,
) -> tuple[bytes, str, str]:
    groups = defaultdict(list)
    for row in rows:
        if row["time_start"] is not None and row["kind"] == "video":
            groups[row["version_id"]].append(row)
    if not groups:
        raise ValueError("没有可导出的带时间点的视频审阅意见")
    build = _premiere if format == "premiere" else _edl
    suffix = ".xml" if format == "premiere" else ".edl"
    files = {}
    for version_id, group in groups.items():
        title = re.sub(r"[^\w-]+", "-", group[0]["title"]).strip("-")[:100] or "review"
        files[f"{title}-v{group[0]['version_number']}-{version_id}{suffix}"] = build(group, timecode, drop_frame)
    if len(files) == 1:
        name, data = next(iter(files.items()))
        return data, name, "application/xml" if format == "premiere" else "text/plain; charset=utf-8"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue(), f"review-{format}.zip", "application/zip"
