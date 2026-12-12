"""Keep the source display transform when a generated QuickTime proxy is resized."""
import struct
from fractions import Fraction
from pathlib import Path

IDENTITY = (65536, 0, 0, 0, 65536, 0, 0, 0, 1 << 30)


def display_matrix(video):
    item = next((s for s in video.get("side_data_list", []) if s.get("side_data_type") == "Display Matrix"), None)
    if item is None:
        return IDENTITY
    rows = item.get("displaymatrix", "").strip().splitlines()
    try:
        matrix = tuple(int(n) for row in rows for n in row.split(":", 1)[1].split())
    except (IndexError, ValueError) as exc:
        raise ValueError("无法读取视频的显示方向") from exc
    if len(matrix) != 9 or any(n < -(1 << 31) or n >= 1 << 31 for n in matrix):
        raise ValueError("视频显示矩阵无效")
    a, b, u, c, d, v, _, _, w = matrix
    if u or v or w != IDENTITY[-1] or a * d == b * c:
        raise ValueError("无法为透视或退化的视频显示变换生成剪辑代理")
    return matrix


def scaled_matrix(original, height):
    matrix = list(original.get("display_matrix", IDENTITY))
    # Track coordinates are in the display plane. The scaler preserves display
    # aspect (including pixel aspect), so height gives its common scale factor.
    scale = Fraction(height, original["height"])
    for i in (6, 7):
        matrix[i] = round(matrix[i] * scale)
    return tuple(matrix)


def _boxes(stream, start, end):
    while start < end:
        stream.seek(start)
        header = stream.read(8)
        if start + 8 > end or len(header) != 8:
            raise ValueError("代理 MOV 结构不完整")
        size, kind = struct.unpack(">I4s", header)
        payload = start + 8
        if size == 1:
            if payload + 8 > end:
                raise ValueError("代理 MOV 的扩展数据块头不完整")
            size, = struct.unpack(">Q", stream.read(8))
            payload += 8
        elif size == 0:
            size = end - start
        stop = start + size
        if not payload <= stop <= end:
            raise ValueError("代理 MOV 数据块大小无效")
        yield kind, payload, stop
        start = stop


def _child(stream, parent, kind):
    return next(((start, end) for key, start, end in _boxes(stream, *parent) if key == kind), None)


def set_proxy_matrix(target: Path, matrix):
    # Edit just the fixed-size video track matrix in our unpublished output.
    # FFmpeg versions differ in how they propagate or rescale this metadata.
    with target.open("r+b") as stream:
        movie = _child(stream, (0, target.stat().st_size), b"moov")
        if movie:
            for kind, start, end in _boxes(stream, *movie):
                if kind != b"trak":
                    continue
                media = _child(stream, (start, end), b"mdia")
                handler = media and _child(stream, media, b"hdlr")
                if not handler or handler[0] + 12 > handler[1]:
                    continue
                stream.seek(handler[0] + 8)
                if stream.read(4) != b"vide":
                    continue
                header = _child(stream, (start, end), b"tkhd")
                if not header:
                    break
                stream.seek(header[0])
                version = stream.read(1)
                if version not in (b"\x00", b"\x01"):
                    break
                offset = header[0] + (40 if version == b"\x00" else 52)
                if offset + 36 > header[1]:
                    break
                stream.seek(offset)
                stream.write(struct.pack(">9i", *matrix))
                return
    raise ValueError("无法写入剪辑代理的显示方向")
