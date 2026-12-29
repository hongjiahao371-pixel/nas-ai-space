"""Export only the Python packages used by speech from a clean offline image."""
import importlib.metadata as md
from pathlib import Path
import re
import sys
import tarfile

def key(name):
    return re.sub('[-_.]+', '-', name.lower())

allowed = set("""
annotated-doc anyio av blinker certifi cffi charset-normalizer click ctranslate2
faster-whisper filelock flask flatbuffers fsspec h11 hf-xet httpcore httpx huggingface-hub
idna itsdangerous jinja2 markdown-it-py markupsafe mdurl mpmath numpy onnxruntime
packaging protobuf pycparser pygments pyyaml requests rich shellingham six sympy
tokenizers tqdm typer typing-extensions urllib3 waitress werkzeug setuptools
colorama coloredlogs humanfriendly sniffio exceptiongroup
""".split())
found = {key(d.name): d for d in md.distributions() if key(d.name) in allowed}
if not {'faster-whisper', 'waitress', 'flask', 'ctranslate2', 'av', 'onnxruntime'} <= set(found):
    raise RuntimeError('Missing speech packages')
if sys.version_info[:2] != (3, 12):
    raise RuntimeError('Use a Python 3.12 environment')
seen = set()
with tarfile.open(mode='w|', fileobj=sys.stdout.buffer) as out:
    for name,d in sorted(found.items()):
        root = Path(d.locate_file('')).resolve()
        for p in sorted(d.files or ()):
            if '..' in p.parts or '__pycache__' in p.parts or p.suffix == '.pyc' or p.name in ('direct_url.json','INSTALLER','REQUESTED'):
                continue
            src = (root / p).resolve()
            if not src.is_relative_to(root) or not src.is_file() or p in seen:
                continue
            out.add(src, arcname=str(p), recursive=False)
            seen.add(p)
        print(name,d.version,file=sys.stderr)
