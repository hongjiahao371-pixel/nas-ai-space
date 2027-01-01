"""NAS AI Space's local audio backend for the store build of faster-whisper.

The speech adapter receives local uploads, normally mono MP3 from the indexer.
Feed bytes to the OS FFmpeg over stdin. Neither a filename nor a URL is passed
to a demuxer. No extra native codec distribution is needed in the Python tree.
"""
from contextlib import contextmanager
import os
import stat
import subprocess
import tempfile
from typing import BinaryIO, Union

import numpy as np


_FFMPEG = "/usr/bin/ffmpeg"
_INPUT_LIMIT = 512 * 1024**2
_PCM_LIMIT = 256 * 1024**2
_TIMEOUT = 300
_FORMATS = "mp3,wav,flac,ogg,aac,ac3,eac3,aiff,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2"


@contextmanager
def _source(source):
    if isinstance(source, (str, os.PathLike)):
        # Accept the adapter's regular temporary file, never a FIFO or a device.
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _INPUT_LIMIT:
                raise ValueError("Expected a nonempty local audio file within the input limit")
            yield stream
    else:
        with tempfile.TemporaryFile() as stream:
            while chunk := source.read(1024**2):
                if stream.tell() + len(chunk) > _INPUT_LIMIT:
                    raise ValueError("Audio input exceeds the size limit")
                stream.write(chunk)
            stream.seek(0)
            yield stream


def decode_audio(input_file: Union[str, BinaryIO], sampling_rate: int = 16000,
                 split_stereo: bool = False):
    """Return float32 PCM. Reject oversized audio instead of transcribing a prefix."""
    if not isinstance(sampling_rate, int) or not 1 <= sampling_rate <= 192000:
        raise ValueError("Unsupported audio sample rate")
    channels = 2 if split_stereo else 1
    command = [
        _FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-max_error_rate", "0",
        "-max_alloc", "67108864", "-threads", "1", "-filter_threads", "1",
        "-protocol_whitelist", "pipe", "-format_whitelist", _FORMATS, "-i", "pipe:0",
        "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", str(channels), "-ar", str(sampling_rate),
        "-threads", "1", "-c:a", "pcm_f32le", "-f", "f32le",
        "-fs", str(_PCM_LIMIT + 8), "pipe:1",
    ]
    # A temporary file avoids keeping two full copies of a long recording in RAM.
    with _source(input_file) as src, tempfile.TemporaryFile() as pcm:
        try:
            subprocess.run(command, stdin=src, stdout=pcm, stderr=subprocess.DEVNULL,
                           check=True, timeout=_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Audio decoding timed out") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError("Invalid or unsupported audio stream") from exc
        size = pcm.tell()
        if size > _PCM_LIMIT:
            raise ValueError("Decoded audio exceeds the memory budget. Split the recording first.")
        if not size or size % (channels * 4):
            raise ValueError("Missing or incomplete PCM audio")
        pcm.seek(0)
        audio = np.fromfile(pcm, dtype="<f4")
    if split_stereo:
        return audio[::2], audio[1::2]
    return audio


def pad_or_trim(array, length: int = 3000, *, axis: int = -1):
    """Resize a feature axis with right-side zero padding or a prefix view."""
    if length < 0:
        raise ValueError("Negative feature length")
    width = array.shape[axis]
    if width == length:
        return array
    slices = [slice(None)] * array.ndim
    if width > length:
        slices[axis] = slice(length)
        return array[tuple(slices)]
    shape = list(array.shape)
    shape[axis] = length
    out = np.zeros(shape, dtype=array.dtype)
    slices[axis] = slice(width)
    out[tuple(slices)] = array
    return out
