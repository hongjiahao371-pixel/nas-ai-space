"""Bounded RAW-only previews for Capture One packages; never apply sidecars."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from app.services.scanner import RAW_IMAGE_EXTENSIONS

MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_UNPACKED_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 256
MAX_PIXELS = 120_000_000
_DECODER_SLOT = threading.BoundedSemaphore(1)


def unpack_raw(source: Path, directory: Path) -> Path:
    """Copy one bounded regular member to a fixed private name, never extractall."""
    if source.stat().st_size > MAX_PACKAGE_BYTES:
        raise ValueError("EIP 超过 256 MB 预览限制")
    try:
        with ZipFile(source) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS or sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
                raise ValueError("EIP 解压内容超过预览限制")
            names, candidates = set(), []
            for member in members:
                name = member.filename
                path = PurePosixPath(name)
                mode = member.external_attr >> 16
                if (path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
                        or "\x00" in member.orig_filename or name.casefold() in names
                        or (stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)))):
                    raise ValueError("EIP 包结构无效")
                names.add(name.casefold())
                if member.flag_bits & 1:
                    raise ValueError("加密的 EIP 无法在线预览")
                if member.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                    raise ValueError("EIP 压缩方式不支持")
                if member.is_dir():
                    continue
                if (member.file_size > MAX_PACKAGE_BYTES
                        or member.file_size > max(1, member.compress_size) * 200):
                    raise ValueError("EIP 文件超过解压限制")
                if path.suffix.lower() in RAW_IMAGE_EXTENSIONS - {".eip"}:
                    candidates.append(member)
            if len(candidates) != 1:
                raise ValueError("EIP 必须包含且仅包含一张 RAW 原片")
            member = candidates[0]
            target = directory / ("source" + PurePosixPath(member.filename).suffix.lower())
            total = 0
            with archive.open(member) as src, target.open("xb") as out:
                while chunk := src.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_PACKAGE_BYTES or total > member.file_size:
                        raise ValueError("EIP 原片超过解压限制")
                    out.write(chunk)
            if total != member.file_size:
                raise ValueError("EIP 原片不完整")
            return target
    except (BadZipFile, EOFError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("EIP 无法读取，请检查文件是否完整") from exc


def render_eip(source: Path, destination: Path, size: int) -> None:
    """Run the archive reader and RAW decoder with a wall clock deadline."""
    if not _DECODER_SLOT.acquire(timeout=3):
        raise ValueError("EIP 预览任务繁忙，请稍后重试")
    try:
        _render_eip(source, destination, size)
    finally:
        _DECODER_SLOT.release()


def _render_eip(source: Path, destination: Path, size: int) -> None:
    source = source.resolve()
    before = source.stat()
    if before.st_size > MAX_PACKAGE_BYTES:
        raise ValueError("EIP 超过 256 MB 预览限制")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".eip-", dir=destination.parent) as temp:
        stage = Path(temp).resolve()
        output = stage / "preview.jpg"
        environment = {key: os.environ[key] for key in ("PATH", "LANG", "LD_LIBRARY_PATH") if key in os.environ}
        environment.update(OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2", TMPDIR=str(stage))
        command = [sys.executable, "-m", "app.services.eip_preview", str(source), str(output), str(size)]
        try:
            process = subprocess.run(command, cwd=Path(__file__).resolve().parents[2], env=environment,
                                     stdin=subprocess.DEVNULL, capture_output=True, timeout=65, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("EIP 预览超时，请在 Capture One 中导出 JPEG 或 TIFF") from exc
        if process.returncode:
            try:
                detail = json.loads(process.stdout).get("error")
            except (ValueError, AttributeError):
                detail = None
            raise ValueError(detail or "EIP 原片无法解码，或超过预览资源限制")
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("EIP 在预览期间发生变化，请重试")
        from PIL import Image
        with Image.open(output) as image:
            if image.format != "JPEG" or max(image.size) > size:
                raise ValueError("EIP 预览输出无效")
            image.verify()
        output.replace(destination)


def _worker(source: Path, output: Path, size: int) -> None:
    # Resource limits are local to this expendable process, never the server.
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_PACKAGE_BYTES, MAX_PACKAGE_BYTES))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 ** 3, 2 * 1024 ** 3))
    if not 16 <= size <= 4096:
        raise ValueError("EIP 预览尺寸无效")
    import rawpy
    from PIL import Image
    raw_path = unpack_raw(source, output.parent)
    try:
        with rawpy.imread(str(raw_path)) as raw:
            if raw.sizes.raw_width * raw.sizes.raw_height > MAX_PIXELS:
                raise ValueError("EIP 原片超过 1.2 亿像素预览限制")
            pixels = raw.postprocess(use_camera_wb=True, half_size=True, output_bps=8)
        with Image.fromarray(pixels) as image:
            image.thumbnail((size, size))
            image.save(output, "JPEG", quality=88, optimize=True)
    except rawpy.LibRawError as exc:
        raise ValueError("EIP 内的 RAW 原片不支持或已损坏") from exc


if __name__ == "__main__":
    try:
        _worker(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    except Exception as error:
        message = str(error) if isinstance(error, ValueError) else "EIP 预览失败，请检查原片或导出 JPEG / TIFF"
        print(json.dumps({"error": message}, ensure_ascii=False))
        sys.exit(1)
