#!/usr/bin/env python3
"""Run the public CPU stack's default Qwen models on a native Linux runner.

Only synthetic input is sent to a disposable local Ollama container. This tests
model startup/inference, not answer quality or a particular NAS's performance.
"""
import argparse
import base64
import importlib.util
import json
import math
import platform
import re
import signal
import subprocess
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location('native_runtime', Path(__file__).with_name('test-container-runtime.py'))
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def configured_image():
    """Exercise the image new installations actually use, not a second pin."""
    source = (Path(__file__).resolve().parents[1] / 'docker-compose.yml').read_text()
    images = re.findall(r'^    image: (ollama/ollama:[^\s]+)$', source, re.M)
    if len(images) != 2 or len(set(images)) != 1:
        raise ValueError('Ollama server and model initialization must use the same pinned image')
    return images[0]


def cpu_details(source):
    names, features = set(), set()
    for line in source.splitlines():
        key, separator, value = line.partition(':')
        if separator and key.strip() in ('model name', 'Hardware'):
            names.add(value.strip())
        if separator and key.strip() in ('flags', 'Features'):
            features.update(value.split())
    return {'models': sorted(names), 'features': sorted(features),
            'amx_capable': {'amx_tile', 'amx_int8'} <= features}


def backend_details(log, require_amx=False):
    # A CPU flag or a library filename alone does not prove tensors used AMX.
    buffers = [{'backend': name, 'mib': float(size)} for name, size in re.findall(
        r'load_tensors:\s+(\S+) model buffer size\s*=\s*([0-9.]+) MiB', log)]
    used_amx = any(row['backend'] == 'AMX' and row['mib'] > 0 for row in buffers)
    if not buffers:
        raise ValueError('Missing actual model buffer backend evidence')
    if require_amx and not used_amx:
        raise ValueError('AMX acceptance requires actual AMX model buffers, not CPU flags or fallback')
    all_buffers = [{'backend': name, 'mib': float(size)} for name, size in re.findall(
        r'\b(\S+) (?:model|KV|compute|output|RS) buffer size\s*=\s*([0-9.]+) MiB', log)]
    return {'buffers': buffers, 'all_buffers': all_buffers, 'amx_used': used_amx,
            'system_info': [line for line in log.splitlines() if 'system_info:' in line]}


def require_cpu_residency(loaded, model, backend):
    matches = [m for m in loaded if m.get('name') == model or m.get('model') == model]
    if len(matches) != 1:
        raise ValueError('Expected exactly one loaded instance of the selected model')
    buffers = backend['all_buffers']
    if not buffers or any(row['backend'] not in ('CPU', 'BLAS', 'AMX') and
                          not row['backend'].startswith('CPU_') for row in buffers):
        raise ValueError('Model uses a GPU or unknown memory backend')
    vram = matches[0].get('size_vram')
    # Ollama 0.32.3 isGPUBuffer treats AMX as GPU memory. Accept that accounting
    # only when the actual CPU backend logs explain the entire reported amount.
    amx = [row for row in buffers if row['backend'] == 'AMX']
    amx_bytes = sum(row['mib'] * 1024**2 for row in amx)
    if type(vram) is not int or vram < 0 or (vram and (
            not amx or abs(vram - amx_bytes) > len(amx) * 16384)):
        raise ValueError('Reported GPU memory is not explained by actual AMX CPU buffers')
    return {k: matches[0].get(k) for k in ('name', 'size', 'size_vram')}


class OllamaAcceptance(runtime.Acceptance):
    def run(self):
        self.report['scope'] = ['native Linux Ollama CPU', 'default Qwen text embedding', 'default Qwen vision generation']
        self.report['not_covered'] = ['physical NAS hardware', 'GPU/NPU', 'speech', 'model quality', 'NAS load/latency']
        daemon = json.loads(self.docker('info', '--format', '{{json .}}'))
        self.docker('pull', self.args.image, timeout=600)
        image = self.image_info(self.args.image)
        self.arch = runtime.require_native(platform.system(), platform.machine(), daemon, [image])
        self.record('native_platform', {'host': platform.machine(), 'architecture': self.arch,
                                      'image_ref': self.args.image,
                                      'image': {k: image[k] for k in ('Id', 'Os', 'Architecture', 'RepoDigests')}})
        cpu = cpu_details(Path('/proc/cpuinfo').read_text())
        self.record('host_cpu', cpu)
        if self.args.require_amx and not cpu['amx_capable']:
            raise ValueError('This host does not expose AMX tile and integer instructions')
        self.docker('network', 'create', self.network)
        self.network_created = True
        volume = self.prefix + '-ollama'
        self.docker('volume', 'create', volume)
        self.volumes.append(volume)
        self.start('ollama', self.args.image, ['--publish', '127.0.0.1::11434', '--memory', '6g',
                   '--cpus', '2', '--env', 'OLLAMA_MAX_LOADED_MODELS=1', '--env', 'OLLAMA_NUM_PARALLEL=1',
                   '--mount', f'type=volume,src={volume},dst=/root/.ollama'])
        url = self.port('ollama', 11434)
        self.wait('Ollama server', lambda: self.request(url, '/api/tags'), 90)
        self.record('ollama_version', self.request(url, '/api/version'))
        machine = self.docker('exec', self.containers['ollama'], 'uname', '-m')
        if runtime.architecture(machine) != self.arch:
            raise ValueError('Ollama container architecture does not match native runner')
        for model in ('qwen3-embedding:0.6b', 'qwen3-vl:2b-instruct-q4_K_M'):
            print('Downloading public default model: ' + model, flush=True)
            result = self.request(url, '/api/pull', method='POST', payload={'name': model, 'stream': False}, timeout=1200)
            if result.get('status') != 'success':
                raise ValueError('Default model pull failed: ' + str(result))
        models = self.request(url, '/api/tags')['models']
        self.record('downloaded_models', [{k: m.get(k) for k in ('name', 'digest', 'size')} for m in models])
        since = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        embedded = self.request(url, '/api/embed', method='POST', payload={
            'model': 'qwen3-embedding:0.6b', 'input': ['synthetic red square on a white background'],
            'keep_alive': '1m'}, timeout=300)
        vectors = embedded.get('embeddings', [])
        if len(vectors) != 1 or len(vectors[0]) != 1024 or not all(math.isfinite(v) for v in vectors[0]):
            raise ValueError('Default Qwen embedding did not produce one finite 1024-dimensional vector')
        if sum(v*v for v in vectors[0]) <= 1e-9:
            raise ValueError('Default Qwen embedding returned a zero vector')
        self.record('qwen_embedding', {'dimensions': 1024, 'elapsed_seconds': round(time.monotonic()-started, 3)})
        self.check_cpu(url, 'qwen3-embedding:0.6b', self.check_backend('embedding', since))
        since = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        generated = self.request(url, '/api/generate', method='POST', payload={
            'model': 'qwen3-vl:2b-instruct-q4_K_M', 'prompt': 'Describe this image briefly.',
            'images': [base64.b64encode(runtime.synthetic_png()).decode()], 'stream': False,
            'options': {'num_predict': 32, 'num_ctx': 2048, 'temperature': 0}, 'keep_alive': '1m'}, timeout=600)
        if generated.get('done') is not True or not generated.get('response', '').strip() or generated.get('eval_count', 0) <= 0:
            raise ValueError('Default Qwen vision generation did not produce a completed response')
        self.record('qwen_vision', {'done': True, 'eval_count': generated['eval_count'],
                                   'response': generated['response'], 'elapsed_seconds': round(time.monotonic()-started, 3)})
        self.check_cpu(url, 'qwen3-vl:2b-instruct-q4_K_M', self.check_backend('vision', since))
        self.running()
        self.report['status'] = 'passed'

    def check_cpu(self, url, model, backend):
        loaded = self.request(url, '/api/ps')['models']
        self.report['checks']['loaded_' + model.split(':')[0]] = loaded
        self.save()
        self.record('cpu_' + model.split(':')[0], require_cpu_residency(loaded, model, backend))

    def check_backend(self, stage, since):
        result = subprocess.run(['docker', 'logs', '--timestamps', '--since', since,
                                 self.containers['ollama']], capture_output=True, text=True,
                                timeout=30, check=True)
        log = result.stdout + result.stderr
        (self.evidence / (stage + '-backend.log')).write_text(log)
        backend = backend_details(log, self.args.require_amx)
        self.record(stage + '_backend', backend)
        return backend


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default=configured_image())
    parser.add_argument('--require-amx', action='store_true',
                        help='Require AMX-capable hardware and actual AMX buffers in both models')
    parser.add_argument('--evidence', default='ollama-runtime-evidence')
    args = parser.parse_args()
    acceptance = OllamaAcceptance(args)
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f'Interrupted by signal {signum}')
    signal.signal(signal.SIGTERM, interrupted)
    try:
        acceptance.run()
    except BaseException as exc:
        acceptance.report['status'] = 'failed'
        acceptance.report['error'] = f'{type(exc).__name__}: {exc}'
        (acceptance.evidence / 'failure.log').write_text(traceback.format_exc())
        print(acceptance.report['error'], flush=True)
    finally:
        acceptance.cleanup()
    print('Native Ollama acceptance: ' + acceptance.report['status'], flush=True)
    return 0 if acceptance.report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
