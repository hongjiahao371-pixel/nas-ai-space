"""Build offline acknowledgments for the CPU-only UGOS candidate.

All checks use local files. A changed artifact needs a new upstream review.
The inventory records evidence, never an assertion of legal approval.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEST = 'usr/local/share/nas-ai-space/notices/'
ARCHES = ('amd64', 'arm64')
OCR_PACKAGES = frozenset(('tesseract-ocr-eng', 'tesseract-ocr-chi-sim', 'tesseract-ocr-osd',
                          'tesseract-ocr', 'liblept5', 'libtesseract5', 'libarchive13'))
# Pin evidence to the specific build inputs. These prevent a new model or
# image from silently inheriting the previous candidate's notices.
INPUTS = {
    'upk/pins.json': 'ca874d0a00e0b8f05188f1a4cab4af6d247098f9fb2963ced0f09cf153cd1387',
    'deploy/embeddinggemma2-manifest.json': '79bfce4d6196a4432e80fc3b8f10c10a0cc7328c697b4f425806885d39146cf5',
    'upk/locks/amd64.images.sha256': '7673e61608925a005165e7752a0f8ab4055e7daacec905e4f50ed6cbee2d60bb',
    'upk/locks/amd64.lock': '348817e5995fda47b5ed627afce4158f4febb5054bfe8c972667584c358673fb',
    'upk/locks/arm64.images.sha256': '8bb31b039d70f3101d9b02d7760b68f9e2503d0ffd026b6e2d6718ff0d8d76de',
    'upk/locks/arm64.lock': '77a145725ae7d55405e27899d9bf812fb9da39dbe732b2b69b631e245f91de7d',
}
LICENSES = {
    'LICENSE': ('LICENSE', 'a809f8a3e83262e70e545ca28bfed9ae9101bd53ec8db807cbefff92cdc854e2'),
    'LICENSE-YUNET': ('models/LICENSE-YUNET', 'c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958'),
    'LICENSE-SFACE': ('models/LICENSE-SFACE', 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
}
# Paths refer to the actual upstream license text, preserved byte for byte.
UPSTREAM = {
    'LLAMA': ('ggml-org/llama.cpp/b11480', '94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d'),
    'WHISPER': ('openai/whisper/v20250625', 'b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d'),
    'FASTER-WHISPER': ('SYSTRAN/faster-whisper/v1.2.1', 'af6798135e729f8aa6c853936d037dfdea449734d26b8ea6a89805fca758c0d5'),
    'ONNXRUNTIME': ('microsoft/onnxruntime/v1.27.0', '2f07c72751aed99790b8a4869cf2311df85a860b22ded05fa22803587a48922c'),
    'SILERO': ('snakers4/silero-vad/v6.0', '2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b'),
    'QDRANT': ('qdrant/qdrant/v1.18.2', 'c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4'),
}
HUB = 'https://huggingface.co/'
PROJECTOR = 'mmproj-Qwen3-VL-2B-Instruct-Q8_0.gguf'
QWEN = {
    'Qwen3-VL-2B-Instruct-Q4_K_M.gguf': 'unsloth/Qwen3-VL-2B-Instruct-GGUF/tree/8dcb98e52a1d1d02dce9249e5ab15bae8121c666',
    PROJECTOR: 'ggml-org/Qwen3-VL-2B-Instruct-GGUF/tree/ea6a11058182570be6436b9a2e4ee7f7b49f908d',
    'Qwen3-Embedding-0.6B-Q8_0.gguf': 'Qwen/Qwen3-Embedding-0.6B-GGUF/tree/370f27d7550e0def9b39c1f16d3fbaa13aa67728',
    'Qwen3-0.6B-Q8_0.gguf': 'Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a',
}
FACES = {
    'face_detection_yunet_2023mar.onnx': ('opencv/face_detection_yunet/tree/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310',
                                         '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4', 'MIT'),
    'face_recognition_sface_2021dec.onnx': ('opencv/face_recognition_sface/tree/3d7082438a6e4551e840c9b2bb60b71e8da4b524',
                                           '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79', 'Apache-2.0'),
}
ONNX = {
    'logreg_iris.onnx': '8224784c98d73412d9fd99abcd57a38568bd590980d0fbe5916464531c52e8fc',
    'mul_1.onnx': '71f431c4e9321ec6fbeb158d02ed240459a7dcc98673fa79a4f439ce42efaf10',
    'sigmoid.onnx': '5340aba67a7e3475162ad794378af55f1718f55f9a5d74b4af60ecc7f7a624b6',
}


def _read(name, sha=None):
    path = ROOT / name
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(ROOT):
        raise ValueError('missing notice input: ' + name)
    data = path.read_bytes()
    if not data.strip() or sha and hashlib.sha256(data).hexdigest() != sha:
        raise ValueError('review changed notice input: ' + name)
    return data


def _inventory(arch):
    def locked(name):
        return _read(name, INPUTS[name])

    pins = json.loads(locked('upk/pins.json'))
    media = json.loads(locked('deploy/embeddinggemma2-manifest.json'))
    images = {}
    for line in locked('upk/locks/' + arch + '.images.sha256').decode().splitlines():
        sha, name = line.split()
        images[name] = sha
    packages = {}
    for line in locked('upk/locks/' + arch + '.lock').decode().splitlines():
        url, filename, _, checksum = shlex.split(line)
        name = filename.split('_')[0]
        if name in OCR_PACKAGES:
            packages[name] = dict(url=url, sha256=checksum.removeprefix('SHA256:'))
    if packages.keys() != OCR_PACKAGES:
        raise ValueError('incomplete OCR inventory')
    weights = {}
    gemma = media['model_repo'] + '/tree/' + media['model_revision']
    for name, sha in pins['weights'].items():
        source = gemma if name in media['files'] else QWEN[name]
        entry = dict(sha256=sha, source=HUB + source, license='Apache-2.0')
        if name == PROJECTOR:
            entry.update(license='NOASSERTION', base_model=HUB + 'Qwen/Qwen3-VL-2B-Instruct')
        weights['weights/' + name] = entry
    for name, sha in pins['whisper'].items():
        weights['speech/' + name] = dict(sha256=sha, license='MIT',
            source=HUB + 'Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356')
    for name, (repo, sha, license_id) in FACES.items():
        weights['app/models/' + name] = dict(sha256=sha, source=HUB + repo, license=license_id)
    weights['opt/speechlibs/faster_whisper/assets/silero_vad_v6.onnx'] = dict(
        sha256='4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2', license='MIT',
        source='https://github.com/SYSTRAN/faster-whisper/tree/v1.2.1/faster_whisper/assets')
    for name, sha in ONNX.items():
        weights['opt/speechlibs/onnxruntime/datasets/' + name] = dict(
            sha256=sha, license='MIT', source='https://github.com/microsoft/onnxruntime/tree/v1.27.0/onnxruntime/python/datasets')
    return dict(architecture=arch, profile='store-cpu', base_images=images, model_files=weights,
                overlay_packages=packages, llama_cpp=media['runtimes'][arch],
                qdrant=dict(version='v1.18.2-unprivileged', base_config_sha256=pins[arch]['vectors']),
                pending_reviews=['visual_projector_redistribution', 'corresponding_source_delivery'])


def payload(arch, *, hardware=False):
    """Yield (image-relative path, bytes) pairs for the app layer."""
    if arch not in ARCHES or hardware:
        raise ValueError('notices cover only the amd64 and arm64 store CPU builds')
    inventory = _inventory(arch)
    files = {name: _read(path, sha) for name, (path, sha) in LICENSES.items()}
    origins = {}
    for name, (upstream, sha) in UPSTREAM.items():
        key = 'LICENSE-' + name
        files[key] = _read('upk/store/licenses/' + key, sha)
        origins[key] = 'https://raw.githubusercontent.com/' + upstream + '/LICENSE'
    files['THIRD_PARTY_NOTICES.md'] = _read('THIRD_PARTY_NOTICES.md')
    files['THIRD_PARTY.md'] = _read('upk/store/THIRD_PARTY.md')
    inventory['notice_sha256'] = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    inventory['upstream_licenses'] = origins
    files['manifest.json'] = (json.dumps(inventory, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    for name, data in sorted(files.items()):
        yield DEST + name, data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arch', choices=ARCHES)
    args = parser.parse_args()
    print(dict(payload(args.arch))[DEST+'manifest.json'].decode(), end='')
