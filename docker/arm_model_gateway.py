"""Offline Qwen and EmbeddingGemma gateway for the ARM64 media container and UPK.

Run python3 -Bu /opt/arm_model_gateway.py with /offline.zip and /weights
mounted read-only, an executable /tmp tmpfs, and port 8080 on a private network.
Only the active loopback worker sees inference requests. Health checks never load weights.
"""
from __future__ import annotations

import http.client
import json
import os
import platform
from pathlib import Path
import re
import runpy
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import zipfile
from typing import NamedTuple
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VISION = "qwen3-vl:2b"
EMBEDDING = "qwen3-embedding:0.6b"
RERANK = "qwen3:0.6b"
MEDIA = "embeddinggemma2"
MEDIA_FILES = ("embeddinggemma-2-Q8_0.gguf", "mmproj-embeddinggemma-2-Q8_0.gguf")
ROUTES = {"/v1/chat/completions": (VISION, RERANK), "/v1/embeddings": (EMBEDDING, MEDIA)}
MAX_BODY = 16 * 1024 * 1024
CHAT_CONTEXT = 6144
WORKER = ("127.0.0.1", 18080)


def prepare_runtime(stage, archive=Path("/offline.zip"), opt=Path("/opt")):
    """Extract only the runtime whose digest is pinned by the installed media image."""
    prepare = runpy.run_path(str(opt / "prepare.py"))
    manifest = json.loads((opt / "manifest.json").read_bytes())
    arch, spec = prepare["select_runtime"](manifest)
    if arch != "arm64":
        raise RuntimeError("ARM64 runtime required")
    tar, target = prepare["runtime_paths"](stage, arch, spec)
    with zipfile.ZipFile(archive) as bundle:
        entry = bundle.getinfo(spec["url"].rsplit("/", 1)[-1])
        if entry.file_size != spec["size"]:
            raise ValueError("Incorrect offline runtime size")
        with bundle.open(entry) as source, tar.open("xb") as dest:
            shutil.copyfileobj(source, dest)
    if prepare["digest"](tar) != spec["sha256"]:
        raise ValueError("Incorrect offline runtime digest")
    prepare["unpack_runtime"](tar, target)
    prepare["verify_runtime"](target, arch)
    tar.unlink()
    return target


def weight(root, key, pattern):
    filename = os.getenv(key) if key else pattern
    if filename and Path(filename).name != filename:
        raise ValueError(f"{key} must be a filename")
    matches = [root / filename] if filename else list(root.glob(pattern))
    if len(matches) != 1 or not matches[0].is_file() or matches[0].resolve().parent != root.resolve():
        raise ValueError(f"Provide one local file for {key} ({pattern})")
    with matches[0].open("rb") as model:
        if model.read(4) != b"GGUF":
            raise ValueError(f"Invalid GGUF for {key or pattern}")
    return str(matches[0])


def low_memory_arm(meminfo=Path("/proc/meminfo")):
    """Only change the pinned Linux ARM64 runtime on small physical hosts."""
    if (os.getenv("ARM_MODEL_LOW_MEMORY", "auto").lower() in {"0", "off", "false"}
            or platform.system() != "Linux" or platform.machine().lower() not in {"aarch64", "arm64"}):
        return False
    try:
        total = re.search(r"(?m)^MemTotal:\s*(\d+)\s+kB", meminfo.read_text())
        return bool(total and 0 < int(total[1]) <= 8 * 1024**2)
    except (OSError, ValueError):
        return False


def commands(runtime, root=Path("/weights"), require_media=False, *, compact=False):
    threads = str(max(1, min(8, int(os.getenv("ARM_MODEL_THREADS", "4")))))
    common = [str(runtime / "llama-server"), "--host", WORKER[0], "--port", str(WORKER[1]),
              "--offline", "--no-webui", "--log-disable", "--parallel", "1", "--threads", threads,
              "--threads-batch", threads, "--n-gpu-layers", "0"]
    if compact:
        # Keep the normal CPU weight layout for retrieval. On RK3588, disabling
        # repacking for EmbeddingGemma slows every uncached text query.
        common += ["--no-warmup", "--cache-ram", "0"]
    options = {
        VISION: ["--model", weight(root, "VISION_GGUF", "Qwen3-VL-2B-Instruct-Q4_K_M.gguf"),
                 "--mmproj", weight(root, "MMPROJ_GGUF", "mmproj-Qwen3-VL-2B-Instruct-*.gguf"),
                 "--ctx-size", str(CHAT_CONTEXT), "--batch-size", "128" if compact else "256",
                 "--ubatch-size", "64" if compact else "128",
                 "--no-mmproj-offload", "--image-min-tokens", "128", "--image-max-tokens", "384"],
        EMBEDDING: ["--model", weight(root, "EMBEDDING_GGUF", "Qwen3-Embedding-0.6B-*.gguf"),
                    "--ctx-size", "4096", "--batch-size", "4096", "--ubatch-size", "4096",
                    "--embedding", "--pooling", "last"],
        RERANK: ["--model", weight(root, "RERANK_GGUF", "Qwen3-0.6B-*.gguf"),
                 "--ctx-size", "2048", "--batch-size", "128", "--ubatch-size", "64" if compact else "128",
                 "--reasoning", "off"],
    }
    # The full projector also handles plain text queries, so a second resident
    # text-only model is unnecessary. Only advertise a complete local pair.
    if all((root / name).is_file() for name in MEDIA_FILES):
        model, projector = (weight(root, None, name) for name in MEDIA_FILES)
        options[MEDIA] = ["--model", model, "--mmproj", projector, "--embedding", "--pooling", "mean",
                          "--ctx-size", "8192", "--batch-size", "2048", "--ubatch-size", "2048",
                          "--no-mmproj-offload"]
    elif require_media:
        raise ValueError("ARM_REQUIRE_MEDIA=1 requires both local EmbeddingGemma GGUF files")
    if compact:
        # The large vision worker needs this headroom while loading the projector.
        # Keep the small text embedding/reranking workers lean for paired use.
        for model in (VISION, EMBEDDING, RERANK):
            options[model].append("--no-repack")
    return {model: common + ["--alias", model] + args for model, args in options.items()}


# Conservative peak estimates for the shipped CPU quantizations (weights, context
# and working buffers). The observed footprint wins if it is already larger.
PEAK_MB = {VISION: 2700, EMBEDDING: 1120, RERANK: 900, MEDIA: 1536}
# Single-model admission is less strict. Linux can reclaim mapped GGUF
# pages, but loading the projector on a nearly full host can cause swap storms.
COLD_MB = {VISION: 2304, EMBEDDING: 960, RERANK: 896, MEDIA: 1280}
QUEUE_TIMEOUT = 45
ARM_STALL_GRACE = 6.0


class StartBlocked(Exception):
    def __init__(self, model, state, stage="admission"):
        self.stage = stage
        self.model = model
        self.state = state
        super().__init__("Insufficient memory headroom for local model startup")


class Memory(NamedTuple):
    available: int | None = None
    limit: int | None = None
    used: int | None = None
    some_avg10: float = 0.0
    full_avg10: float = 0.0

    @property
    def stalled(self):
        # A cold GGUF mapping can briefly raise both "some" and "full".
        # "full" overlaps "some" and must not be counted a second time.
        return self.some_avg10 >= 12.0

    @property
    def headroom(self):
        return None if self.limit is None or self.used is None else self.limit - self.used

    def critical(self):
        return (self.stalled or self.available is not None and self.available < 768
                or self.headroom is not None and self.headroom < 160)

    def low(self):
        return self.some_avg10 >= 2.0 or self.critical()

    def can_start(self, model):
        if self.stalled:
            return False
        if self.some_avg10 >= 2.0:
            # Admit a single worker only when both budgets cover its peak.
            # Apply this test BEFORE spawning, never to weights already loaded.
            required = PEAK_MB[model] + 256
            return (self.available is not None and self.available >= required
                    and self.headroom is not None and self.headroom >= required)
        return ((self.available is None or self.available >= COLD_MB[model])
                and (self.headroom is None or self.headroom >= COLD_MB[model]))

    def can_pair(self, current, incoming):
        if (self.low() or self.available is None or self.limit is None or self.used is None
                or current not in PEAK_MB or incoming not in PEAK_MB):
            return False
        return (self.available >= PEAK_MB[incoming] + 1024
                and max(self.used, PEAK_MB[current]) + PEAK_MB[incoming] + 256 <= self.limit)


def memory_sample(proc=Path("/proc"), cgroup=Path("/sys/fs/cgroup")):
    """Read Linux host and container budgets in MiB. Unknown limits disable parking."""
    available = limit = used = None
    some_avg10 = full_avg10 = 0.0
    try:
        for line in (proc / "meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                available = int(line.split()[1]) // 1024
                break
    except (OSError, ValueError, IndexError):
        pass
    try:
        psi = dict(re.findall(r"(?m)^(some|full) avg10=([\d.]+)", (proc / "pressure/memory").read_text()))
        some_avg10 = float(psi.get("some", 0))
        full_avg10 = float(psi.get("full", 0))
    except (OSError, ValueError):
        pass
    try:
        if (cgroup / "memory.max").exists():
            ceiling = int((cgroup / "memory.max").read_text())
            current = int((cgroup / "memory.current").read_text())
            cache, mapped = "file", "file_mapped"
        else:
            cgroup = cgroup / "memory"
            ceiling = int((cgroup / "memory.limit_in_bytes").read_text())
            current = int((cgroup / "memory.usage_in_bytes").read_text())
            cache, mapped = "cache", "mapped_file"
        if 0 < ceiling < 2**60 and current >= 0:
            limit = ceiling // 2**20
            used = current // 2**20
            # Don't count the unmapped file cache left by a previous worker
            # against a newly requested pair. Mapped weights remain charged.
            stats = dict(line.split() for line in (cgroup / "memory.stat").read_text().splitlines())
            if cache in stats and mapped in stats:
                reclaim = int(stats[cache]) - int(stats[mapped]) - int(stats.get("shmem", 0))
                if 0 < reclaim <= current:
                    used = (current - reclaim) // 2**20
    except (OSError, ValueError):
        pass
    return Memory(available, limit, used, some_avg10, full_avg10)


class Worker:
    def __init__(self, address):
        self.address = address
        self.child = self.model = None
        self.last_used = 0.0
        self.stall_since = None


class Gateway:
    """One inference lease, optionally a second dormant model in the same cgroup."""

    def __init__(self, argv, idle_seconds, worker=WORKER, *, adaptive=False, compact=False):
        self.argv, self.idle_seconds, self.adaptive = argv, idle_seconds, adaptive
        self.compact = compact
        self.stopping = threading.Event()
        self._current = Worker(worker)
        self._standby = Worker((worker[0], worker[1] + 1))
        self._lane = threading.Lock()  # process management, never held across inference
        self._lock = threading.Condition()  # admission and status, never held while reaping
        self._waiting = []
        self._bypassed = False
        self._stats = dict(phase="idle", busy=False, loads=0, switches=0, unloads=0,
                           idle_unloads=0, failures=0, last_exit_code=None, reuses=0,
                           warm_hits=0, grouped=0, pressure_unloads=0, queue_timeouts=0,
                           last_wait_ms=0, last_load_ms=0, solo_retries=0,
                           memory_rejections=0, last_memory_rejection=None, arm_stall_graces=0)

    @property
    def worker(self):
        return self._current.address

    @property
    def _child(self):
        return self._current.child

    def status(self):
        with self._lock:
            return dict(self._stats, model=self._current.model, pid=self._child.pid if self._child else None,
                        adaptive=self.adaptive, arm_low_memory=self.compact, waiters=len(self._waiting),
                        resident_models=[w.model for w in (self._current, self._standby) if w.child],
                        idle_timeout_seconds=self.idle_seconds,
                        idle_seconds=int(time.monotonic() - self._current.last_used)
                        if self._child and not self._stats["busy"] else 0)

    def _stop(self, worker, reason):
        child = worker.child
        if child is None:
            return
        with self._lock:
            if worker is self._current:
                self._stats["phase"] = "switching" if reason == "switch" else "unloading"
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=4)
        # Only forget the old PID after reaping it, even when SIGKILL was needed.
        with self._lock:
            worker.child = worker.model = None
            worker.stall_since = None
            if worker is self._current:
                self._stats["phase"] = "idle"
            self._stats["last_exit_code"] = child.returncode
            self._stats["unloads"] += 1
            if reason == "idle":
                self._stats["idle_unloads"] += 1
            elif reason == "pressure":
                self._stats["pressure_unloads"] += 1
            elif reason == "crash":
                self._stats["failures"] += 1

    def _ensure(self, model):
        state = memory_sample() if self.adaptive else Memory()
        for worker in (self._standby, self._current):
            if worker.child and worker.child.poll() is not None:
                self._stop(worker, "crash")
        if self._current.model == model:
            if state.low():
                self._stop(self._standby, "pressure")
            with self._lock:
                self._stats["reuses"] += 1
            return
        if self._standby.model == model:
            with self._lock:
                self._current, self._standby = self._standby, self._current
                self._stats["phase"] = "ready"
                self._stats["warm_hits"] += 1
            if state.low():
                self._stop(self._standby, "pressure")
            return
        if self._standby.child:
            self._stop(self._standby, "pressure" if state.low() else "switch")
            state = memory_sample()
        if self._child:
            with self._lock:
                self._stats["switches"] += 1
            if state.can_pair(self._current.model, model):
                with self._lock:
                    self._current, self._standby = self._standby, self._current
            else:
                self._stop(self._current, "pressure" if state.low() else "switch")
        try:
            self._start(model)
        except (OSError, subprocess.SubprocessError):
            # Retry only a failed launch, before forwarding a single user byte.
            if not self._standby.child or self.stopping.is_set():
                raise
            self._stop(self._current, "error")
            self._stop(self._standby, "pressure")
            with self._lock:
                self._current, self._standby = self._standby, self._current
                self._stats["solo_retries"] += 1
            self._start(model)

    def _critical(self, worker, state):
        # PSI avg10 can stay high for several seconds after faulting in a cold
        # projector. Never grant grace for admission, standby, an unknown
        # budget, actual low headroom, or a severe ongoing stall.
        if not state.stalled:
            return state.critical()
        if (not self.compact or worker is not self._current or worker.model != VISION
                or state.some_avg10 >= 25.0 or state.available is None or state.available < 1024
                or state.headroom is None or state.headroom < 256):
            return True
        now = time.monotonic()
        if worker.stall_since is None:
            # Exactly one window per child, shared by startup and idle checks.
            worker.stall_since = now
            with self._lock:
                self._stats["arm_stall_graces"] += 1
        return now - worker.stall_since >= ARM_STALL_GRACE

    def _start(self, model):
        args = list(self.argv[model])
        if self.adaptive:
            # Recheck after reaping any previous worker. Never count reclaimable
            # GGUF pages twice and never start by relying on swap as free RAM.
            state = memory_sample()
            if self._standby.child and not state.can_pair(self._standby.model, model):
                self._stop(self._standby, "pressure")
                state = memory_sample()
            if self.compact and state.stalled:
                # Wait for residual PSI to decay after a switch. Never spawn a
                # worker while stalled and keep the wait interruptible.
                floor = PEAK_MB[model] + 256
                for _ in range(10):
                    if (not state.stalled or state.some_avg10 >= 25.0
                            or state.available is None or state.available < floor
                            or state.headroom is None or state.headroom < floor):
                        break
                    if self.stopping.wait(0.5):
                        raise ConnectionAbortedError()
                    state = memory_sample()
            if not state.can_start(model):
                # A just-reaped worker may take a moment to release its charge.
                # Never wait on a severe stall or genuinely insufficient RAM.
                if (not state.stalled and state.some_avg10 >= 2.0
                        and state.available is not None and state.available >= COLD_MB[model]
                        and state.headroom is not None and state.headroom >= COLD_MB[model]):
                    self.stopping.wait(0.35)
                    state = memory_sample()
                if not state.can_start(model):
                    raise StartBlocked(model, state)
            args[args.index("--port") + 1] = str(self.worker[1])
        started = time.monotonic()
        with self._lock:
            if self.stopping.is_set():
                raise ConnectionAbortedError()
            self._current.child = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=dict(os.environ, LD_LIBRARY_PATH=str(Path(args[0]).parent)),
            )
            self._current.model = model
            self._stats["phase"] = "loading"
        deadline = started + 75
        next_sample = started + 0.5
        while not self.stopping.is_set() and time.monotonic() < deadline:
            if self.adaptive and time.monotonic() >= next_sample:
                state = memory_sample()
                if self._standby.child and state.low():
                    self._stop(self._standby, "pressure")
                    state = memory_sample()
                critical = self._critical(self._current, state)
                if (state.available is not None and state.available < 384
                        or (self.compact or state.some_avg10 >= 2.0) and critical):
                    raise StartBlocked(model, state, "loading")
                next_sample = time.monotonic() + 0.5
            if self._child.poll() is not None:
                raise ConnectionError("Worker exited at startup")
            conn = http.client.HTTPConnection(*self.worker, timeout=1)
            try:
                conn.request("GET", "/health")
                with conn.getresponse() as response:
                    if response.status == 200:
                        with self._lock:
                            self._stats["phase"] = "ready"
                            self._stats["loads"] += 1
                            self._stats["last_load_ms"] = round(1000 * (time.monotonic() - started))
                        return
            except (OSError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            self.stopping.wait(0.2)
        raise TimeoutError("Worker startup timed out")

    def _next(self):
        # At most one same-model follower may pass the oldest caller. Once its
        # wait reaches eight seconds, or after one bypass, serve strictly FIFO.
        head = self._waiting[0]
        if self.adaptive and not self._bypassed and self._current.last_used - head[1] < 8:
            return next((t for t in self._waiting if t[0] == self._current.model), head)
        return head

    def _admit(self, model):
        with self._lock:
            ticket = (model, time.monotonic(), object())
            self._waiting.append(ticket)
            try:
                while not self.stopping.is_set():
                    now = time.monotonic()
                    remaining = QUEUE_TIMEOUT - (now - ticket[1])
                    if remaining <= 0:
                        self._stats["queue_timeouts"] += 1
                        raise BlockingIOError()
                    if not self._stats["busy"] and self._next() is ticket:
                        self._stats["busy"] = True
                        self._stats["last_wait_ms"] = round(1000 * (now - ticket[1]))
                        if ticket is not self._waiting[0]:
                            self._bypassed = True
                            self._stats["grouped"] += 1
                        return
                    self._lock.wait(remaining)
                raise ConnectionAbortedError()
            finally:
                if self._waiting[0] is ticket:
                    self._bypassed = False
                self._waiting.remove(ticket)
                self._lock.notify_all()

    @contextmanager
    def lease(self, model):
        self._admit(model)
        try:
            with self._lane:
                if self.stopping.is_set():
                    raise ConnectionAbortedError()
                self._ensure(model)
            yield
        except StartBlocked as exc:
            with self._lane:
                self._stop(self._current, "pressure")
                self._stop(self._standby, "pressure")
            with self._lock:
                self._stats["memory_rejections"] += 1
                self._stats["last_memory_rejection"] = {
                    "model": exc.model, "required_mb": COLD_MB[exc.model],
                    "stage": exc.stage, "available_mb": exc.state.available,
                    "cgroup_headroom_mb": exc.state.headroom, "stalled": exc.state.stalled,
                    "some_avg10": exc.state.some_avg10, "full_avg10": exc.state.full_avg10,
                }
            raise
        except (OSError, http.client.HTTPException, subprocess.SubprocessError):
            with self._lock:
                self._stats["failures"] += 1
            with self._lane:
                self._stop(self._current, "error")
                self._stop(self._standby, "error")
            raise
        finally:
            with self._lock:
                self._current.last_used = time.monotonic()
                self._stats["busy"] = False
                self._lock.notify_all()

    def _maintain(self):
        with self._lane:
            if not self._child and not self._standby.child:
                return
            for worker in (self._standby, self._current):
                with self._lock:
                    if worker is self._current and (self._stats["busy"] or self._waiting):
                        continue  # never interrupt inference, including streaming replies
                if worker.child and worker.child.poll() is not None:
                    self._stop(worker, "crash")
                elif worker.child and time.monotonic() - worker.last_used >= self.idle_seconds:
                    self._stop(worker, "idle")
                elif self.adaptive and worker.child:
                    # Recheck the budget after reclaiming standby before
                    # considering the current (most recently used) worker.
                    state = memory_sample()
                    if self._critical(worker, state) or worker is self._standby and state.low():
                        self._stop(worker, "pressure")

    def monitor(self):
        while not self.stopping.wait(0.5):
            self._maintain()

    def close(self):
        self.stopping.set()
        with self._lock:
            self._lock.notify_all()
            for worker in (self._current, self._standby):
                if worker.child:
                    worker.child.terminate()
        with self._lane:
            self._stop(self._standby, "shutdown")
            self._stop(self._current, "shutdown")


def validate_parts(parts, model):
    if not isinstance(parts, list) or not parts:
        raise ValueError
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError
        kind = part.get("type")
        if kind == "text" and isinstance(part.get("text"), str):
            continue
        if kind == "image_url" and model in (VISION, MEDIA):
            image = part.get("image_url")
            url = image.get("url") if isinstance(image, dict) else None
            if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url[:128]:
                continue
        if kind == "input_audio" and model == MEDIA:
            audio = part.get("input_audio")
            if isinstance(audio, dict) and audio.get("format") == "wav" and isinstance(audio.get("data"), str):
                continue
        raise ValueError


def validate(path, payload):
    if not isinstance(payload, dict) or payload.get("model") not in ROUTES[path]:
        raise ValueError
    model = payload["model"]
    embedding = path == "/v1/embeddings"
    items = payload.get("input" if embedding else "messages")
    if embedding and isinstance(items, str) and items:
        return model
    if not isinstance(items, list) or not items:
        raise ValueError
    for item in items:
        if embedding and isinstance(item, str):
            continue
        if not isinstance(item, dict) or model == EMBEDDING:
            raise ValueError
        if not embedding and not isinstance(item.get("role"), str):
            raise ValueError
        content = item.get("content")
        if not isinstance(content, str):
            validate_parts(content, model)
    return model


class ContextLimit(ValueError):
    pass


def clip(text, size):
    """Keep both ends without splitting UTF-8 characters. Only for source snippets."""
    raw = text.encode()
    if len(raw) <= size:
        return text
    if size < 16:
        raise ContextLimit
    tail = (size - 3) // 4
    return raw[:size - 3 - tail].decode(errors="ignore") + "…" + raw[-tail:].decode(errors="ignore")


def compact_sources(content, size):
    # Only edit the three numbered-source envelopes produced by LocalAIClient.
    # Unknown prompts, questions and instructions must never be silently sliced.
    if content.startswith("成果标题："):
        prefix, marker, evidence = content.rpartition("\n\n资料：\n")
        prefix, suffix = prefix + marker, ""
    elif content.startswith(("本轮检索资料：\n", "资料：\n")):
        prefix, evidence = content.split("\n", 1)
        evidence, marker, question = evidence.partition("\n\n本轮问题：" if prefix == "本轮检索资料：" else "\n\n问题：")
        prefix, suffix = prefix + "\n", marker + question
    else:
        raise ContextLimit
    if not marker:
        raise ContextLimit
    parts = re.split(r"\n\n(?=\[\d+\] )", evidence)
    available = size - len((prefix + suffix).encode()) - 2 * (len(parts) - 1)
    limit = available // len(parts)
    result = []
    for part in parts:
        ref = re.match(r"\[\d+\] ", part)
        if not ref or limit < len(ref[0]) + 24:
            raise ContextLimit
        if len(part.encode()) <= limit:
            result.append(part)
            continue
        label = ref[0]
        body = part[len(label):]
        divider = "\n证据：" if "\n证据：" in body else "\n"
        heading, separator, snippet = body.partition(divider)
        if separator:
            # A very long path must not consume the entire evidence allowance.
            if limit >= 80:
                label += clip(heading, min(96, limit // 3)) + separator
            body = snippet
        result.append(label + clip(body, limit - len(label.encode())))
    return prefix + "\n\n".join(result) + suffix


def fit_chat(payload):
    messages = payload["messages"]
    if (payload["model"] != VISION or messages[-1].get("role") != "user"
            or not all(isinstance(m["content"], str) for m in messages)):
        return
    reserve = payload.get("max_completion_tokens") or payload.get("max_tokens") or 512
    if type(reserve) is not int or reserve <= 0:
        raise ContextLimit
    # Qwen byte-level BPE cannot exceed the UTF-8 length. Leave explicit room
    # for assistant prefill and each ChatML role wrapper, plus the output budget.
    budget = CHAT_CONTEXT - reserve - 128
    costs = [len(m["content"].encode()) + 48 for m in messages]
    total = sum(costs)
    if total <= budget:
        return
    current = len(messages) - 1
    # Common-fact retries append an assistant result and a new instruction.
    # Protect both the retry and the original evidence-bearing question.
    if (current >= 2 and messages[current]["content"].startswith("上一次输出无有效具体事实。")
            and messages[current-2]["content"].startswith("资料：\n")):
        current -= 2
    keep = [True] * len(messages)
    for i in range(current):
        if total <= budget and messages[i]["role"] == "user":
            break
        if messages[i]["role"] in ("user", "assistant"):
            keep[i] = False
            total -= costs[i]
    if current < len(messages) - 1 and total > budget and messages[current+1]["role"] == "assistant":
        keep[current+1] = False
        total -= costs[current+1]
    if total > budget:
        content = messages[current]["content"]
        messages[current] = {**messages[current], "content": compact_sources(
            content, budget - total + len(content.encode()))}
    payload["messages"] = [m for i, m in enumerate(messages) if keep[i]]


def embedding_batches(texts, *, budget=4096):
    """Keep 1200-character Chinese chunks intact and bound the aggregate token budget."""
    group, used = [], 0
    for text in texts:
        # A UTF-8 byte bounds one BPE token. Reserve special-token headroom.
        cost = len(text.encode("utf-8")) + 4
        if group and (used + cost > budget or len(group) == 32):
            yield group
            group, used = [], 0
        group.append(text)
        used += cost
    if group:
        yield group


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        pass  # No paths, prompts or identifiers in logs.

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status):
        self.reply(status, {"error": {"message": self.responses[status][0], "code": status}})

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok"})
        elif self.path == "/status":
            self.reply(200, self.server.gateway.status())
        elif self.path == "/v1/models":
            self.reply(200, {"object": "list", "data": [
                {"object": "model", "id": model, "owned_by": "local", "created": 0}
                for model in self.server.gateway.argv]})
        else:
            self.error(404)

    def do_POST(self):
        if self.path not in ROUTES:
            return self.error(404)
        if not self.server.slots.acquire(blocking=False):
            return self.error(429)
        try:
            self.infer()
        finally:
            self.server.slots.release()

    def infer(self):
        try:
            if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
                return self.error(400)
            size = int(self.headers["Content-Length"])
            if size > MAX_BODY:
                return self.error(413)
            if size < 1:
                return self.error(400)
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self.error(400)
            payload = json.loads(raw)
            model = validate(self.path, payload)
            if model not in self.server.gateway.argv:
                return self.error(404)
            if model == VISION:
                fit_chat(payload)
            many = model == EMBEDDING and isinstance(payload["input"], list) and len(payload["input"]) > 1
            if many and len(payload["input"]) > 128:
                return self.error(413)
            body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode()
            del raw
            if not many:
                del payload
        except ContextLimit:
            return self.reply(400, {"error": {"code": "context_length_exceeded", "message":
                "无法完整保留系统指令、问题和来源编号，请缩短问题或减少引用资料。"}})
        except (ValueError, RecursionError):
            return self.error(400)
        except TimeoutError:
            return self.error(408)

        self.started = False
        gateway = self.server.gateway
        try:
            with gateway.lease(model):
                if many:
                    return self.embed_many(payload)
                conn = http.client.HTTPConnection(*gateway.worker, timeout=240)
                try:
                    conn.request("POST", self.path, body, {"Content-Type": "application/json"})
                    with conn.getresponse() as response:
                        self.started = True
                        self.send_response(response.status)
                        self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                        if response.length is not None:
                            self.send_header("Content-Length", str(response.length))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        while chunk := response.read1(32768):
                            self.wfile.write(chunk)
                        if response.length:
                            raise http.client.IncompleteRead(b"", response.length)
                finally:
                    conn.close()
        except StartBlocked as exc:
            # Avoid 429/502/503/504: clients retry those automatically.
            self.reply(507, {"error": {"code": "local_model_memory_pressure", "required_mb": COLD_MB[exc.model],
                                      "message": "NAS 可用内存不足或内存压力过高，暂缓加载模型。"}})
        except (OSError, http.client.HTTPException, subprocess.SubprocessError) as exc:
            if not self.started:
                self.error(429 if isinstance(exc, BlockingIOError) else 504 if isinstance(exc, TimeoutError) else 502)


    def embed_many(self, payload):
        # One lease for the whole document. Keep JSON valid only after all rows
        # have arrived. Whitespace between batches keeps the client read timeout
        # local to one CPU batch and a failure cannot return a partial data list.
        rows = []
        usage = {"prompt_tokens": 0, "total_tokens": 0}
        # Limit aggregate work, not the length of any one source. Embedding
        # pooling still needs the server's full 4096-token single input buffer.
        budget = 1024 if self.server.gateway.compact else 4096
        for group in embedding_batches(payload["input"], budget=budget):
            body = json.dumps({**payload, "input": group}, ensure_ascii=False).encode()
            conn = http.client.HTTPConnection(*self.server.gateway.worker, timeout=240)
            try:
                conn.request("POST", self.path, body, {"Content-Type": "application/json"})
                with conn.getresponse() as response:
                    if response.status != 200:
                        if not self.started:
                            return self.error(response.status if response.status in self.responses else 502)
                        raise http.client.HTTPException("Embedding batch failed")
                    result = json.load(response)
                data = sorted(result["data"], key=lambda row: row["index"])
                if ([row["index"] for row in data] != list(range(len(group)))
                        or any(not row["embedding"] for row in data)):
                    raise ValueError("Incomplete embedding batch")
                for row in data:
                    rows.append({**row, "index": len(rows)})
                for key in usage:
                    usage[key] += int(result.get("usage", {}).get(key, 0))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise http.client.HTTPException("Invalid embedding batch") from exc
            finally:
                conn.close()
            if not self.started:
                self.started = True
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Connection", "close")
                self.end_headers()
            self.wfile.write(b"\n")
        self.wfile.write(json.dumps({"object": "list", "model": EMBEDDING,
                                     "data": rows, "usage": usage}).encode())


class Server(ThreadingHTTPServer):
    def __init__(self, address, gateway):
        super().__init__(address, Handler)
        self.gateway = gateway
        self.slots = threading.BoundedSemaphore(3 if gateway.adaptive else 2)

    def handle_error(self, request, client_address):
        # The default traceback may include the request. Keep diagnostics anonymous.
        print("Gateway connection interrupted", flush=True)


def main():
    idle = max(1, int(os.getenv("ARM_MODEL_IDLE_SECONDS", "60")))
    with tempfile.TemporaryDirectory(dir="/tmp") as stage:
        runtime = prepare_runtime(Path(stage))
        adaptive = os.getenv("ARM_MODEL_ADAPTIVE") == "1"
        compact = adaptive and low_memory_arm()
        argv = commands(runtime, require_media=os.getenv("ARM_REQUIRE_MEDIA") == "1", compact=compact)
        gateway = Gateway(argv, idle, adaptive=adaptive, compact=compact)
        with Server(("0.0.0.0", 8080), gateway) as server:
            server.timeout = 0.5
            signal.signal(signal.SIGTERM, lambda *_: gateway.stopping.set())
            threading.Thread(target=gateway.monitor, daemon=True).start()
            try:
                while not gateway.stopping.is_set():
                    server.handle_request()
            finally:
                gateway.close()


if __name__ == "__main__":
    main()
