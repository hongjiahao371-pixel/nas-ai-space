"""Remove PyAV and its private FFmpeg binaries from the pinned speech layer.

Filtering before the OCI image is written matters. Whiteouts in a later layer
would still ship the original binaries. The standalone system ffmpeg, upstream
MIT notices and all unrelated dependencies are retained.
"""
import base64
import csv
import hashlib
import io
from pathlib import Path
import tarfile

ROOT = "opt/speechlibs/"
MODULE = ROOT + "faster_whisper/audio.py"
META = ROOT + "faster_whisper-1.2.1.dist-info/METADATA"
RECORD = ROOT + "faster_whisper-1.2.1.dist-info/RECORD"
ORIGINAL = "60a1d8638f718cbf6d245aed3e5a5aa61c1f822a0b0fe9b48a7c928d47c23909"
LOCAL = Path(__file__).with_name("local_audio.py")


def is_pyav(name):
    return name.startswith((ROOT + "av/", ROOT + "av.libs/", ROOT + "av-"))


def replacements(src):
    def read(name):
        with src.extractfile(name) as stream:
            return stream.read()

    if hashlib.sha256(read(MODULE)).hexdigest() != ORIGINAL:
        raise ValueError("Unrecognized faster-whisper audio module")
    metadata = read(META).decode().splitlines(keepends=True)
    dependency = "Requires-Dist: av>=11"
    if sum(line.strip() == dependency for line in metadata) != 1:
        raise ValueError("Missing PyAV dependency")
    new = {MODULE: LOCAL.read_bytes(), META: "".join(line for line in metadata if line.strip() != dependency).encode()}
    entries = io.StringIO(newline="")
    writer = csv.writer(entries)
    changed = set()
    for row in csv.reader(io.StringIO(read(RECORD).decode())):
        path = ROOT + row[0]
        if path in new:
            changed.add(path)
            digest = base64.urlsafe_b64encode(hashlib.sha256(new[path]).digest()).rstrip(b"=")
            row[1:] = ["sha256=" + digest.decode(), str(len(new[path]))]
        writer.writerow(row)
    if changed != set(new):
        raise ValueError("Incomplete speech RECORD")
    new[RECORD] = entries.getvalue().encode()
    return new


def filter_layer(path):
    target = path.with_suffix(".system-ffmpeg.tar")
    removed = set()
    with tarfile.open(path, "r:") as src, tarfile.open(target, "w") as dst:
        files = src.getmembers()
        if len({item.name for item in files}) != len(files):
            raise ValueError("Duplicate speech files")
        new = replacements(src)
        for info in files:
            if is_pyav(info.name):
                removed.add(info.name[len(ROOT):].split("/", 1)[0])
                continue
            if info.name.startswith(ROOT + "faster_whisper/__pycache__/audio."):
                continue
            if info.name in new:
                value = new[info.name]
                info.size = len(value)
                dst.addfile(info, io.BytesIO(value))
            elif info.isfile():
                with src.extractfile(info) as stream:
                    dst.addfile(info, stream)
            else:
                dst.addfile(info)
    if removed != {"av", "av.libs", "av-18.0.0.dist-info"}:
        raise ValueError("Unexpected speech package layout")
    return target
