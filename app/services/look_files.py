from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from xml.etree import ElementTree


LUT_EXTENSIONS = {".cube", ".3dl", ".look", ".lut"}
MAX_LUT_BYTES = 32 * 1024 * 1024


def prepare_lut(source: Path, target: Path) -> tuple[Path, str]:
    extension = source.suffix.lower()
    with source.open("rb") as handle:
        data = handle.read(MAX_LUT_BYTES + 1)
    if len(data) > MAX_LUT_BYTES:
        raise ValueError("LUT 文件超过 32 MB")
    mode = "lut3d"
    if extension == ".look":
        document = data.decode("utf-8-sig")
        if "<!DOCTYPE" in document or "<!ENTITY" in document:
            raise ValueError("LUT 不接受外部引用")
        try:
            element = ElementTree.fromstring(document).find(".//LUT")
            if element is None:
                raise ValueError
            size = int((element.findtext("size") or "").strip(" \"'\r\n"))
            text = (element.findtext("data") or "").strip(" \"'\r\n")
            if not 2 <= size <= 64:
                raise ValueError
            table = bytes.fromhex(text)
            if len(table) != size ** 3 * 12:
                raise ValueError
            results = [f"LUT_3D_SIZE {size}"]
            for red, green, blue in struct.iter_unpack("<3f", table):
                if not all(map(math.isfinite, (red, green, blue))):
                    raise ValueError
                results.append(f"{red:.9g} {green:.9g} {blue:.9g}")
        except (ElementTree.ParseError, UnicodeError, ValueError) as exc:
            raise ValueError("无法读取 IRIDAS .look 内嵌的 3D LUT") from exc
        data = ("\n".join(results) + "\n").encode("ascii")
        extension = ".cube"
    elif extension in {".cube", ".lut"}:
        table_1d = re.search(rb"(?mi)^\s*LUT_1D_SIZE\s+\d+", data)
        table_3d = re.search(rb"(?mi)^\s*LUT_3D_SIZE\s+\d+", data)
        if table_1d and not table_3d:
            mode = "lut1d"
        elif extension == ".lut" and not table_3d:
            raise ValueError(".lut 请使用含 LUT_1D_SIZE 或 LUT_3D_SIZE 的文本表")
        extension = ".cube"
    elif extension != ".3dl":
        raise ValueError("请选择 .cube、.3dl、.look 或 .lut 格式")
    path = target / ("active" + extension)
    path.write_bytes(data)
    return path, mode
