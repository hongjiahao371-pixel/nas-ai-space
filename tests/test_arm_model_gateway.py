"""Offline lifecycle tests using a real loopback child in place of the ARM binary."""
import hashlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import zipfile


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("arm_gateway", REPO / "docker/arm_model_gateway.py")
arm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(arm)

CHAT = "/v1/chat/completions"
EMBED = "/v1/embeddings"
PROMPT = "private user prompt"
VISION = {"model": arm.VISION, "messages": [{"role": "user", "content": PROMPT}]}
RERANK = dict(VISION, model=arm.RERANK)
EMBEDDING = {"model": arm.EMBEDDING, "input": ["one", "two"]}

# Binding the same address in each new child proves that the old listener was released.
CHILD = r"""
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

model, port, release = sys.argv[1:]
class Worker(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == model
        if body.get("crash"):
            os._exit(9)
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            def chunk(data):
                self.wfile.write(("%x\r\n" % len(data)).encode() + data + b"\r\n")
                self.wfile.flush()
            chunk(b'data: {"first":true}\n\n')
            deadline = time.monotonic() + 8
            while not Path(release).exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            chunk(b"data: [DONE]\n\n")
            self.wfile.write(b"0\r\n\r\n")
        else:
            result = {"model": model, "pid": os.getpid(), "path": self.path}
            if model == "qwen3-embedding:0.6b":
                inputs = body["input"]
                assert sum(len(text.encode("utf-8")) + 4 for text in inputs) <= 4096
                result["data"] = [{"embedding": [ord(text[0]), len(text)], "index": i}
                                  for i, text in reversed(list(enumerate(inputs)))]
                result["usage"] = {"total_tokens": 10, "prompt_tokens": len(inputs)}
                if body.get("drop") or inputs[0].startswith("drop"):
                    result["data"].pop()
            data = json.dumps(result).encode()
            self.send_response(422 if body.get("bad") else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
HTTPServer(("127.0.0.1", int(port)), Worker).serve_forever()
"""


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_zip_extracts_only_checked_arm_runtime(self):
        opt = self.root / "opt"
        opt.mkdir()
        shutil.copyfile(REPO / "docker/prepare-multimodal.py", opt / "prepare.py")
        output = io.BytesIO()
        header = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
        with tarfile.open(fileobj=output, mode="w:gz") as tar:
            item = tarfile.TarInfo("b11480/llama-server")
            item.size = len(header)
            tar.addfile(item, io.BytesIO(header))
        content = output.getvalue()
        archive = self.root / "offline.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("arm64.tar.gz", content)
            bundle.writestr("../not-a-runtime", b"unused")
        spec = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
                "url": "https://example.invalid/arm64.tar.gz"}
        manifest = opt / "manifest.json"
        manifest.write_text(json.dumps({"runtimes": {"arm64": spec}}))
        with patch("platform.machine", return_value="aarch64"), patch("urllib.request.urlopen") as network:
            target = arm.prepare_runtime(self.root, archive, opt)
            self.assertEqual((target / "llama-server").read_bytes(), header)
            self.assertFalse((self.root / "not-a-runtime").exists())
            spec["sha256"] = "0" * 64
            manifest.write_text(json.dumps({"runtimes": {"arm64": spec}}))
            with self.assertRaisesRegex(ValueError, "digest"):
                arm.prepare_runtime(self.root, archive, opt)
            network.assert_not_called()

    def test_weight_validation_and_cpu_commands(self):
        names = ["Qwen3-VL-2B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3-VL-2B-Instruct-Q8.gguf",
                 "Qwen3-Embedding-0.6B-Q8.gguf", "Qwen3-0.6B-Q8.gguf"]
        for name in names:
            (self.root / name).write_bytes(b"GGUF")
        with patch.dict(os.environ, {"ARM_MODEL_THREADS": "3"}, clear=True):
            commands = arm.commands(self.root, self.root)
            for model, args in commands.items():
                self.assertEqual(args[args.index("--alias") + 1], model)
                self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
                self.assertEqual(args[args.index("--threads") + 1], "3")
                self.assertIn("--offline", args)
                self.assertIn("--log-disable", args)
            self.assertIn("--mmproj", commands[arm.VISION])
            vision = commands[arm.VISION]
            self.assertEqual(vision[vision.index("--ctx-size") + 1], str(arm.CHAT_CONTEXT))
            self.assertIn("--embedding", commands[arm.EMBEDDING])
            for key in ("--ctx-size", "--batch-size", "--ubatch-size"):
                args = commands[arm.EMBEDDING]
                self.assertEqual(args[args.index(key) + 1], "4096")
            self.assertIn("--reasoning", commands[arm.RERANK])
            self.assertNotIn(arm.MEDIA, commands)
            with self.assertRaisesRegex(ValueError, "ARM_REQUIRE_MEDIA"):
                arm.commands(self.root, self.root, require_media=True)
            (self.root / arm.MEDIA_FILES[0]).write_bytes(b"GGUF")
            self.assertNotIn(arm.MEDIA, arm.commands(self.root, self.root))
            with self.assertRaisesRegex(ValueError, "ARM_REQUIRE_MEDIA"):
                arm.commands(self.root, self.root, require_media=True)
            (self.root / arm.MEDIA_FILES[1]).write_bytes(b"GGUF")
            media = arm.commands(self.root, self.root, require_media=True)[arm.MEDIA]
            self.assertEqual(media[media.index("--pooling") + 1], "mean")
            self.assertEqual(media[media.index("--ctx-size") + 1], "8192")
            self.assertEqual(media[media.index("--mmproj") + 1], str(self.root / arm.MEDIA_FILES[1]))
            self.assertIn("--no-mmproj-offload", media)
            os.environ["RERANK_GGUF"] = "../bad.gguf"
            with self.assertRaises(ValueError):
                arm.commands(self.root, self.root)
            os.environ["RERANK_GGUF"] = names[-1]
            (self.root / names[-1]).write_bytes(b"bad")
            with self.assertRaises(ValueError):
                arm.commands(self.root, self.root)


class ChatContextTests(unittest.TestCase):
    def setUp(self):
        self.system = {"role": "system", "content": "只引用来源。" * 64}
        self.evidence = "\n\n".join(f"[{n}] 文件：{'收件箱/' * 40}报告.txt\n匹配度：97%\n证据："
                                   + f"代号{n}。" + "甲乙丙丁" * 240 + f"来源末尾{n}。"
                                   for n in range(1, 13))

    def fit(self, turns, max_tokens=180):
        request = {"model": arm.VISION, "max_tokens": max_tokens, "messages": [self.system, *turns]}
        arm.fit_chat(request)
        self.assertEqual(request["messages"][0], self.system)
        self.assertLessEqual(sum(len(m["content"].encode()) + 48 for m in request["messages"])
                             + 128 + max_tokens, arm.CHAT_CONTEXT)
        return request["messages"]

    def test_oldest_pair_removed_without_orphaning_an_answer(self):
        recent = [{"role": "user", "content": "昨天呢？"}, {"role": "assistant", "content": "晴。"},
                  {"role": "user", "content": "今天呢？"}]
        turns = [{"role": "user", "content": "旧问题" * 1000}, {"role": "assistant", "content": "旧回答"}]
        self.assertEqual(self.fit(turns + recent), [self.system, *recent])

    def test_long_evidence_keeps_each_number_and_exact_last_question(self):
        suffix = "\n\n本轮问题：第十份的代号？\n\n本轮问题：此处是题目中的示例。"
        history = [{"role": role, "content": "旧" * 2000} for role in ["user", "assistant"] * 3]
        turns = self.fit(history + [{"role": "user", "content": "本轮检索资料：\n" + self.evidence + suffix}])
        self.assertEqual(len(turns), 2)
        content = turns[-1]["content"]
        self.assertTrue(content.endswith(suffix))
        for n in range(1, 13):
            self.assertIn(f"[{n}] ", content)
            self.assertIn(f"代号{n}。", content)
            self.assertIn(f"来源末尾{n}。", content)

    def test_artifact_and_retry_preserve_instructions_and_sources(self):
        header = "成果标题：标题\n成果类型：报告\n具体要求：列出金额。\n\n资料：\n"
        turns = self.fit([{"role": "user", "content": header + self.evidence}], max_tokens=1200)
        self.assertTrue(turns[1]["content"].startswith(header))
        self.assertIn("[12] ", turns[1]["content"])
        retry = {"role": "user", "content": "上一次输出无有效具体事实。请重试。"}
        turns = self.fit([{"role": "user", "content": "资料：\n" + self.evidence + "\n\n问题：共同点？"},
                          {"role": "assistant", "content": "无效输出"}, retry], max_tokens=300)
        self.assertEqual(turns[-1], retry)
        self.assertTrue(turns[1]["content"].endswith("问题：共同点？"))
        self.assertIn("[10] ", turns[1]["content"])

    def test_never_compacts_images_or_reranker(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + "A" * 10000}}
        for model, content in ((arm.RERANK, "长" * 9000), (arm.VISION, [image])):
            request = {"model": model, "messages": [{"role": "user", "content": content}]}
            snapshot = json.dumps(request)
            arm.fit_chat(request)
            self.assertEqual(snapshot, json.dumps(request))


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.release = Path(temporary.name) / "release"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            address = probe.getsockname()
        argv = {name: [sys.executable, "-Bu", "-c", CHILD, name, str(address[1]), str(self.release)]
                for name in (arm.VISION, arm.EMBEDDING, arm.RERANK, arm.MEDIA)}
        self.gateway = arm.Gateway(argv, 60, address)
        self.addCleanup(self.gateway.close)
        self.server = arm.Server(("127.0.0.1", 0), self.gateway)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.gateway.monitor, daemon=True).start()
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.release.touch)

    def request(self, path, payload=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=6)
        try:
            if payload is None:
                conn.request("GET", path)
            else:
                body = payload if isinstance(payload, bytes) else json.dumps(payload)
                conn.request("POST", path, body, {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                return response.status, json.loads(response.read())
        finally:
            conn.close()

    def status(self):
        code, data = self.request("/status")
        self.assertEqual(code, 200)
        self.assertNotIn(PROMPT, str(data))
        return data

    def test_health_and_invalid_requests_never_start_a_process(self):
        self.assertEqual(self.request("/health"), (200, {"status": "ok"}))
        self.assertEqual({x["id"] for x in self.request("/v1/models")[1]["data"]}, set(self.gateway.argv))
        self.assertEqual(self.request("/status", {})[0], 404)
        for payload in [b"{", [], {"model": []}, dict(VISION, model="unknown"), EMBEDDING,
                        dict(VISION, messages=[{"content": [{"type": "image_url", "image_url": {
                            "url": "https://example.invalid/p.jpg"}}]}])]:
            self.assertEqual(self.request(CHAT, payload)[0], 400)
        with patch.object(arm, "MAX_BODY", 8):
            self.assertEqual(self.request(CHAT, VISION)[0], 413)
        self.assertEqual(self.status()["loads"], 0)
        self.assertIsNone(self.status()["pid"])

    def test_oversized_question_returns_context_error_without_waking_worker(self):
        for content in ("非常长的问题" * 2000, "本轮检索资料：\n[1] 金额\n\n本轮问题：" + "长" * 3000):
            body = dict(VISION, messages=[{"role": "user", "content": content}])
            code, result = self.request(CHAT, body)
            self.assertEqual(code, 400)
            self.assertEqual(result["error"]["code"], "context_length_exceeded")
        self.assertEqual(self.status()["loads"], 0)

    def test_media_text_image_and_audio_share_one_process(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,YQ=="}}
        audio = {"type": "input_audio", "input_audio": {"data": "UklGRg==", "format": "wav"}}
        text = {"model": arm.MEDIA, "input": ["task: search result | query: 草地"], "encoding_format": "float"}
        code, first = self.request(EMBED, text)
        self.assertEqual(code, 200)
        for part in (image, audio):
            payload = dict(text, input=[{"content": [part]}])
            self.assertEqual(self.request(EMBED, payload), (200, first))
            self.assertEqual(self.request(EMBED, dict(payload, model=arm.EMBEDDING))[0], 400)
        self.assertEqual(self.status()["loads"], 1)
        image["image_url"]["url"] = "https://example.invalid/a.jpg"
        self.assertEqual(self.request(EMBED, dict(text, input=[{"content": [image]}]))[0], 400)
        self.assertEqual(self.request(EMBED, EMBEDDING)[0], 200)
        self.assertEqual(self.status()["switches"], 1)
        del self.gateway.argv[arm.MEDIA]
        self.assertEqual(self.request(EMBED, text)[0], 404)
        self.assertEqual(self.status()["model"], arm.EMBEDDING)

    def test_long_chinese_chunks_are_not_truncated_and_results_stay_in_order(self):
        texts = [chr(0x4e00 + i) * 1200 for i in range(30)] + ["小狗", "草地"]
        code, result = self.request(EMBED, dict(EMBEDDING, input=texts))
        self.assertEqual(code, 200)
        self.assertEqual(result["usage"], {"prompt_tokens": 32, "total_tokens": 300})
        self.assertEqual([row["index"] for row in result["data"]], list(range(32)))
        self.assertEqual([row["embedding"] for row in result["data"]],
                         [[ord(text[0]), len(text)] for text in texts])
        self.assertEqual(self.status()["loads"], 1)
        self.assertEqual(self.request(EMBED, dict(EMBEDDING, drop=True))[0], 502)
        self.assertEqual(self.request(EMBED, dict(EMBEDDING, input=["a"] * 129))[0], 413)

    def test_reuse_then_switch_then_idle_unload(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,YQ=="}}
        first = self.request(CHAT, dict(VISION, messages=[{"role": "user", "content": [image]}]))[1]
        self.assertEqual(first["pid"], self.request(CHAT, VISION)[1]["pid"])
        self.assertEqual(self.request(CHAT, dict(VISION, bad=True))[0], 422)
        original = self.gateway._child
        self.assertEqual(self.request(EMBED, EMBEDDING)[1]["model"], arm.EMBEDDING)
        self.assertIsNotNone(original.returncode)
        self.assertEqual(self.request(CHAT, RERANK)[1]["model"], arm.RERANK)
        stats = self.status()
        self.assertEqual((stats["loads"], stats["switches"], stats["unloads"]), (3, 2, 2))
        self.gateway.idle_seconds = 0.1
        deadline = time.monotonic() + 3
        while self.status()["pid"] is not None and time.monotonic() < deadline:
            self.request("/health")
            self.request("/v1/models")
            time.sleep(0.05)
        stats = self.status()
        self.assertEqual((stats["phase"], stats["idle_unloads"], stats["pid"]), ("idle", 1, None))
        self.assertEqual(self.request(CHAT, RERANK)[0], 200)
        self.assertEqual(self.status()["loads"], 4)

    def test_stream_holds_lease_until_last_chunk_without_blocking_health(self):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", CHAT, json.dumps(dict(VISION, stream=True)))
        with conn.getresponse() as response, ThreadPoolExecutor(max_workers=1) as pool:
            self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
            self.assertEqual(response.readline(), b'data: {"first":true}\n')
            waiting = pool.submit(self.request, EMBED, EMBEDDING)
            try:
                self.gateway.idle_seconds = 0.1
                time.sleep(0.6)
                stats = self.status()
                self.assertEqual((stats["busy"], stats["model"], stats["unloads"]), (True, arm.VISION, 0))
                self.assertEqual(self.request("/health")[0], 200)
                self.assertFalse(waiting.done())
                self.assertEqual(self.request(CHAT, RERANK)[0], 429)
            finally:
                self.release.touch()
            self.assertIn(b"data: [DONE]", response.read())
            self.assertEqual(waiting.result()[1]["model"], arm.EMBEDDING)
        self.assertEqual(self.status()["switches"], 1)

    def test_worker_crash_and_start_failure_are_recoverable(self):
        self.gateway.argv[arm.RERANK] = [sys.executable, "-c", "raise SystemExit(12)"]
        self.assertEqual(self.request(CHAT, RERANK)[0], 502)
        self.assertEqual(self.status()["last_exit_code"], 12)
        self.assertEqual(self.request(CHAT, dict(VISION, crash=True))[0], 502)
        stats = self.status()
        self.assertEqual((stats["failures"], stats["pid"]), (2, None))
        self.assertEqual(self.request(CHAT, VISION)[0], 200)
        child = self.gateway._child
        self.gateway.close()
        self.assertIsNotNone(child.returncode)
        self.assertIsNone(self.status()["pid"])


if __name__ == "__main__":
    unittest.main()
