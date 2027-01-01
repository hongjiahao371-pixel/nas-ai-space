"""Compare a pinned GGUF file's declared license and tensor data with the upstream release."""
import hashlib
import json
from pathlib import Path
import struct
import sys

RELEASES = {
    "69066c8f279ec85ff48ab4059f6ebba0d2932ca57667f2bbdac7d9805bca9e7b":
        "https://huggingface.co/ggml-org/Qwen3-VL-2B-Instruct-GGUF/tree/ea6a11058182570be6436b9a2e4ee7f7b49f908d",
    "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82":
        "https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503",
}


def inspect_file(path):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest not in RELEASES:
            raise ValueError("Unknown model build")
        stream.seek(0)

        def number(fmt):
            return struct.unpack('<'+fmt,stream.read(struct.calcsize('<'+fmt)))[0]

        def string():
            return stream.read(number("Q")).decode("utf-8")

        def field(kind):
            if kind == 8:
                return string()
            if kind == 9:
                element = number('I')
                return [field(element) for _ in range(number('Q'))]
            return number("BbHhIif?xxQqd"[kind])

        if stream.read(4) != b'GGUF' or number('I') != 3:
            raise ValueError("Expected GGUF v3")
        count, keys = number("Q"), number("Q")
        meta = {string(): field(number("I")) for _ in range(keys)}
        layout = []
        for _ in range(count):
            label = string()
            dimensions = [number('Q') for _ in range(number('I'))]
            layout.append([label,dimensions,number('I'),number('Q')])
        alignment = meta.get('general.alignment',32)
        offset = (stream.tell()+alignment-1)//alignment*alignment
        stream.seek(offset)
        header = {key:meta.get(key) for key in ("general.type","general.license","clip.projector_type")}
        if header['general.license'] != 'apache-2.0':
            raise ValueError('Expected embedded Apache-2.0 declaration')
        return dict(source=RELEASES[digest], sha256=digest, embedded=header, offset=offset, tensors=count,
                    layout_sha256=hashlib.sha256(json.dumps(layout).encode()).hexdigest(),
                    payload_sha256=hashlib.file_digest(stream,"sha256").hexdigest())


if __name__ == "__main__":
    print(json.dumps(inspect_file(Path(sys.argv[1])),indent=2))
