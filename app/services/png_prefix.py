"""Recover complete rows of an interrupted PNG for search only. Never alter originals."""
from pathlib import Path
import struct
import zlib


def _chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(body, zlib.crc32(kind))
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def search_png_prefix(source: Path, target: Path) -> tuple[int, int] | None:
    """Accept only a contiguous, CRC-checked prefix of non-interlaced 8-bit PNG."""
    signature = b"\x89PNG\r\n\x1a\n"
    limit = 32 * 1024 * 1024
    if source.stat().st_size > limit or source.resolve() == target.resolve():
        return None
    with source.open("rb") as stream:
        if stream.read(8) != signature:
            return None
        data = bytearray()
        header = None
        for _ in range(16384):
            record = stream.read(8)
            if len(record) < 8:
                break
            size, kind = struct.unpack(">I4s", record)
            if size > limit:
                return None
            body = stream.read(size)
            crc = stream.read(4)
            if len(crc) < 4:
                if kind != b"IDAT":
                    return None
                break  # Discard the last unverified block, even its complete rows.
            if zlib.crc32(body, zlib.crc32(kind)) != int.from_bytes(crc, "big"):
                return None
            if header is None:
                if kind != b"IHDR" or size != 13:
                    return None
                header = body
            elif kind == b"IDAT":
                data.extend(body)
            elif data or kind in (b"acTL", b"fcTL", b"fdAT", b"tRNS") or not kind[0] & 32:
                return None
        else:
            return None
    if not header or not data:
        return None
    width, height, depth, mode, compression, filtering, interlaced = struct.unpack(">IIBBBBB", header)
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(mode)
    if not channels or depth != 8 or compression or filtering or interlaced or not (0 < width <= 32768 and 0 < height <= 32768):
        return None
    stride = 1 + width * channels
    expected = stride * height
    if expected > limit:
        return None
    try:
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(data, expected + 1)
    except zlib.error:
        return None
    rows = len(decoded) // stride
    if decoder.unused_data or len(decoded) > expected or rows * 10 < height * 9:
        return None
    if any(decoded[i * stride] > 4 for i in range(rows)):
        return None
    ihdr = struct.pack(">II", width, rows) + header[8:]
    with target.open("xb") as out:
        out.write(signature + _chunk(b"IHDR", ihdr))
        out.write(_chunk(b"IDAT", zlib.compress(decoded[:rows * stride], 1)))
        out.write(_chunk(b"IEND", b""))
    return rows, height
