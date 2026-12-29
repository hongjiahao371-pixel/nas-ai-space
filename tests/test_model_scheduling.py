"""Admission fairness, container pressure and real worker process lifecycles."""
import http.client
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx

from app.config import settings
from app.services.local_ai import LocalAIClient, ModelMemoryPressure, _PriorityGate
from tests.test_arm_model_gateway import arm, CHILD


GOOD = arm.Memory(10000, 4608, 1170)


def wait_for(predicate):
    deadline = time.monotonic() + 2
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Queue did not reach requested state")
        time.sleep(.003)


class CompactArmTests(unittest.TestCase):
    def test_auto_selection_is_only_for_small_arm64_linux_hosts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(arm.os.environ, {}, clear=True), \
                patch.object(arm.platform, "machine", return_value="aarch64") as cpu, \
                patch.object(arm.platform, "system", return_value="Linux") as system:
            mem = Path(folder) / "meminfo"
            self.assertFalse(arm.low_memory_arm(mem))
            mem.write_text("MemTotal: 8388608 kB\n")
            self.assertTrue(arm.low_memory_arm(mem))
            cpu.return_value = "x86_64"
            self.assertFalse(arm.low_memory_arm(mem))
            cpu.return_value = "arm64"
            system.return_value = "Darwin"
            self.assertFalse(arm.low_memory_arm(mem))
            system.return_value = "Linux"
            with patch.dict(arm.os.environ, {"ARM_MODEL_LOW_MEMORY": "0"}):
                self.assertFalse(arm.low_memory_arm(mem))
            mem.write_text("MemTotal: 16477440 kB\n")
            self.assertFalse(arm.low_memory_arm(mem))

    def test_compact_preserves_context_precision_and_resolution(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(arm.os.environ, {}, clear=True):
            root = Path(folder)
            for name in ("Qwen3-VL-2B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3-VL-2B-Instruct-Q8.gguf",
                         "Qwen3-Embedding-0.6B-Q8.gguf", "Qwen3-0.6B-Q8.gguf", *arm.MEDIA_FILES):
                (root / name).write_bytes(b"GGUF")
            original = arm.commands(root, root, True)
            compact = arm.commands(root, root, True, compact=True)
        for model, args in compact.items():
            self.assertEqual("--no-repack" in args, model != arm.MEDIA)
            self.assertNotIn("--no-repack", original[model])
            for flag in ("--no-warmup", "--cache-ram"):
                self.assertIn(flag, args)
                self.assertNotIn(flag, original[model])
            self.assertEqual(args[args.index("--cache-ram") + 1], "0")
            for flag in ("--ctx-size", "--model", "--mmproj", "--image-min-tokens", "--image-max-tokens"):
                baseline = original[model]
                if flag in baseline:
                    self.assertEqual(args[args.index(flag)+1], baseline[baseline.index(flag)+1])
            self.assertNotIn("--cache-type-k", args)
            self.assertNotIn("--cache-type-v", args)
        for model in (arm.VISION, arm.RERANK):
            args = compact[model]
            self.assertEqual(args[args.index("--batch-size")+1], "128")
            self.assertEqual(args[args.index("--ubatch-size")+1], "64")
        args = compact[arm.EMBEDDING]
        self.assertEqual(args[args.index("--ubatch-size")+1], "4096")

    def test_smaller_text_batches_never_split_one_long_document_source(self):
        rows = ["甲" * 211, "乙" * 211, "丙" * 1200, "丁" * 120]
        groups = list(arm.embedding_batches(rows, budget=1024))
        self.assertEqual(groups, [[row] for row in rows])
        self.assertEqual(list(arm.embedding_batches(rows[:2])), [rows[:2]])


class PressureTests(unittest.TestCase):
    def test_cgroup_v2_excludes_only_unmapped_unshared_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "meminfo").write_text("MemAvailable: 10240000 kB\n")
            (root / "pressure").mkdir()
            (root / "pressure/memory").write_text("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
            (root / "memory.max").write_text(str(4608 << 20))
            (root / "memory.current").write_text(str(3670 << 20))
            (root / "memory.stat").write_text(f"file {3000<<20}\nfile_mapped {400<<20}\nshmem {100<<20}\n")
            self.assertEqual(arm.memory_sample(root, root), GOOD)
            (root / "pressure/memory").write_text("some avg10=5.01 avg60=0.10 avg300=0.02 total=1\n")
            pressure = arm.memory_sample(root, root)
            self.assertTrue(pressure.low())
            self.assertFalse(pressure.can_pair(arm.EMBEDDING, arm.RERANK))
            (root / "memory.max").write_text("max")
            self.assertIsNone(arm.memory_sample(root, root).limit)

    def test_dh4300_soft_psi_with_overlap_and_adequate_headroom(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "meminfo").write_text("MemAvailable: 3984384 kB\n")
            (root / "pressure").mkdir()
            (root / "memory.max").write_text(str(3300 << 20))
            (root / "memory.current").write_text(str(100 << 20))
            for psi in (1.99, 2.0, 5.01, 7.0, 11.99, 12.0, 66.0):
                (root / "pressure/memory").write_text(f"some avg10={psi} avg60=0.0\nfull avg10={psi} avg60=0.0\n")
                state = arm.memory_sample(root, root)
                self.assertEqual(state.full_avg10, psi)
                self.assertEqual(state.some_avg10, psi)
                self.assertEqual(state.low(), psi >= 2)
                self.assertEqual(state.can_pair(arm.EMBEDDING, arm.RERANK), psi < 2)
                self.assertEqual(state.critical(), psi >= 12)
                self.assertEqual(state.can_start(arm.VISION), psi < 12)

    def test_soft_pressure_requires_both_budgets_before_spawning(self):
        state = arm.Memory(3891, 3300, 146, 5.0, 4.99)
        self.assertTrue(state.can_start(arm.VISION))
        self.assertTrue(state._replace(available=2956, used=344).can_start(arm.VISION))
        for limited in (state._replace(limit=512), state._replace(available=940),
                        state._replace(available=2955), state._replace(used=345),
                        state._replace(limit=None), state._replace(available=None)):
            self.assertFalse(limited.can_start(arm.VISION), limited)

    def test_cgroup_v1_and_unknown_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertFalse(arm.memory_sample(root, root).can_pair(arm.EMBEDDING, arm.RERANK))
            (root / "meminfo").write_text("MemAvailable: 4096000 kB\n")
            mem = root / "memory"
            mem.mkdir()
            (mem / "memory.limit_in_bytes").write_text(str(3300 << 20))
            (mem / "memory.usage_in_bytes").write_text(str(1264 << 20))
            budget = arm.memory_sample(root, root)
            self.assertTrue(budget.can_pair(arm.EMBEDDING, arm.RERANK))
            self.assertFalse(budget.can_pair(arm.VISION, arm.EMBEDDING))
            self.assertTrue(GOOD.can_pair(arm.VISION, arm.EMBEDDING))
            self.assertFalse(GOOD._replace(used=4350).can_pair(arm.EMBEDDING, arm.RERANK))
            self.assertFalse(GOOD._replace(available=1360).can_pair(arm.EMBEDDING, arm.RERANK))


class ApplicationQueueTests(unittest.TestCase):
    def order(self, jobs, *, aged=False):
        gate = _PriorityGate(1)
        order = []

        def run(name, interactive, model):
            with gate.slot(interactive, model=model):
                order.append(name)

        with ThreadPoolExecutor(len(jobs)) as pool:
            with gate.slot(model="A"):
                for i, (name, interactive, model) in enumerate(jobs):
                    pool.submit(run, name, interactive, model)
                    wait_for(lambda: len(gate._waiting) == i + 1)
                if aged:
                    gate._waiting[0].arrival -= 10
        self.assertEqual(gate.active, 0)
        self.assertEqual(gate.interactive_waiters, 0)
        return order

    def test_prefer_matching_model_but_never_skip_twice(self):
        jobs = [("first", False, "B"), ("warm1", False, "A"), ("warm2", False, "A")]
        self.assertEqual(self.order(jobs), ["warm1", "first", "warm2"])
        self.assertEqual(self.order(jobs, aged=True), ["first", "warm1", "warm2"])

    def test_interactive_priority_cannot_starve_background_work(self):
        jobs = [("background", False, "A"), ("i1", True, "B"), ("i2", True, "B"), ("i3", True, "B")]
        self.assertEqual(self.order(jobs), ["i1", "i2", "background", "i3"])


class AdaptiveGatewayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with socket.socket() as a, socket.socket() as b:
            a.bind(("127.0.0.1", 0))
            b.bind(("127.0.0.1", 0))
            first, second = a.getsockname(), b.getsockname()
        self.release = Path(tmp.name) / "release"
        argv = {model: [sys.executable, "-Bu", "-c", "import sys; sys.argv.remove('--port')\n"+CHILD,
                        model, "--port", str(first[1]), str(self.release)]
                for model in (arm.VISION, arm.EMBEDDING, arm.RERANK, arm.MEDIA)}
        self.gateway = arm.Gateway(argv, 60, first, adaptive=True)
        self.gateway._standby.address = second
        self.addCleanup(self.gateway.close)
        sample = patch.object(arm, "memory_sample", return_value=GOOD)
        self.sample = sample.start()
        self.addCleanup(sample.stop)
        self.server = arm.Server(("127.0.0.1", 0), self.gateway)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(.03,), daemon=True).start()
        self.addCleanup(self.release.touch)

    def request(self, model, *, stream=False):
        via_chat = model in (arm.VISION, arm.RERANK)
        payload = (dict(messages=[{"role": "user", "content": "sample"}]) if via_chat else dict(input=["sample"]))
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=7)
        try:
            conn.request("POST", "/v1/chat/completions" if via_chat else "/v1/embeddings",
                         json.dumps(dict(payload, model=model, stream=stream)))
            with conn.getresponse() as response:
                self.assertEqual(response.status, 200)
                if stream:
                    self.assertIn(b"data: [DONE]", response.read())
                    return
                result = json.load(response)
                self.assertEqual(result["model"], model)
                return result["pid"]
        finally:
            conn.close()

    def test_serial_alternation_uses_two_workers_but_one_lease(self):
        g = self.gateway
        p = self.request(arm.EMBEDDING)
        q = self.request(arm.RERANK)
        self.assertNotEqual(p, q)
        self.assertEqual(p, self.request(arm.EMBEDDING))
        self.assertEqual(q, self.request(arm.RERANK))
        s = g.status()
        self.assertEqual((s["loads"], s["switches"], s["warm_hits"]), (2, 1, 2))
        self.assertEqual(s["resident_models"], [arm.RERANK, arm.EMBEDDING])
        oldest = g._standby.child
        self.request(arm.MEDIA)
        self.assertIsNotNone(oldest.returncode)
        self.assertEqual(g.status()["resident_models"], [arm.MEDIA, arm.RERANK])
        pending = [g._current.child, g._standby.child]
        g.close()
        self.assertTrue(all(w.returncode is not None for w in pending))
        self.assertEqual(g.status()["resident_models"], [])

    def test_pressure_during_stream_reaps_only_standby(self):
        g = self.gateway
        self.request(arm.EMBEDDING)
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.request, arm.VISION, stream=True)
            try:
                wait_for(lambda: g.status()["loads"] == 2)
                self.sample.return_value = GOOD._replace(available=400)
                g._maintain()
                self.assertTrue(g.status()["busy"])
                self.assertEqual(g.status()["resident_models"], [arm.VISION])
            finally:
                self.release.touch()
            job.result()
        g._maintain()
        self.assertEqual(g.status()["pressure_unloads"], 2)
        self.assertEqual(g.status()["resident_models"], [])

    def test_expired_standby_is_reaped_independently(self):
        g = self.gateway
        self.request(arm.EMBEDDING)
        self.request(arm.RERANK)
        g._standby.last_used -= 62
        g._maintain()
        self.assertEqual(g.status()["resident_models"], [arm.RERANK])
        self.assertEqual(g.status()["idle_unloads"], 1)
        self.sample.return_value = arm.Memory()
        self.request(arm.EMBEDDING)
        self.assertEqual(g.status()["resident_models"], [arm.EMBEDDING])

    def test_failed_second_launch_retries_alone_before_forwarding(self):
        g = self.gateway
        self.request(arm.EMBEDDING)
        with patch.object(g, "_start", side_effect=[OSError("no resources"), None]) as start:
            with g.lease(arm.RERANK):
                self.assertFalse(g._standby.child)
            self.assertEqual(start.call_count, 2)
        self.assertEqual(g.status()["solo_retries"], 1)
        self.assertEqual(g.status()["failures"], 0)
        self.request(arm.RERANK)

    def test_grouping_concurrent_http_requests_does_not_interrupt_stream(self):
        g = self.gateway
        with ThreadPoolExecutor(3) as pool:
            active = pool.submit(self.request, arm.VISION, stream=True)
            try:
                wait_for(lambda: g.status()["loads"] == 1)
                pid = g.status()["pid"]
                first = pool.submit(self.request, arm.EMBEDDING)
                wait_for(lambda: g.status()["waiters"] == 1)
                warm = pool.submit(self.request, arm.VISION)
                wait_for(lambda: g.status()["waiters"] == 2)
                self.assertFalse(warm.done())
                self.assertFalse(first.done())
            finally:
                self.release.touch()
            active.result()
            self.assertEqual(warm.result(), pid)
            first.result()
        self.assertEqual(g.status()["grouped"], 1)
        self.assertEqual(g.status()["model"], arm.EMBEDDING)
        self.assertEqual(g.status()["waiters"], 0)

    def test_wait_timeout_does_not_kill_active_worker(self):
        g = self.gateway
        with g.lease(arm.VISION), patch.object(arm, "QUEUE_TIMEOUT", .05):
            pid = g.status()["pid"]
            with self.assertRaises(BlockingIOError), g.lease(arm.EMBEDDING):
                self.fail("Busy lane was reentered")
            self.assertTrue(g.status()["busy"])
            self.assertEqual(g.status()["waiters"], 0)
        self.assertEqual(g.status()["queue_timeouts"], 1)
        self.assertEqual(self.request(arm.VISION), pid)

    def test_low_memory_cold_launch_is_rejected_once_without_spawning_or_retrying(self):
        g = self.gateway
        self.sample.return_value = arm.Memory(940, 3300, 200)
        client = LocalAIClient(settings)
        url = "http://%s:%d/v1/chat/completions" % self.server.server_address
        body = dict(model=arm.VISION, messages=[{"role": "user", "content": "synthetic"}])
        with httpx.Client(trust_env=False) as local, patch.object(client, "_http", return_value=local), \
                patch.object(arm.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(ModelMemoryPressure, "内存"):
                client._post_json(url, body, timeout=5)
            launch.assert_not_called()
        state = g.status()
        self.assertEqual(state["memory_rejections"], 1)
        self.assertEqual(state["last_memory_rejection"]["available_mb"], 940)
        self.assertEqual((state["loads"], state["failures"], state["solo_retries"]), (0, 0, 0))
        self.assertFalse(state["busy"])
        self.sample.return_value = GOOD
        self.request(arm.VISION)

    def test_psi_or_tight_cgroup_prevents_launch_even_if_host_has_ram(self):
        g = self.gateway
        for state in [GOOD._replace(some_avg10=12.0), GOOD._replace(limit=3000, used=2500)]:
            self.sample.return_value = state
            with self.assertRaises(arm.StartBlocked), g.lease(arm.RERANK):
                self.fail("Cold launch despite pressure")
        self.assertTrue(arm.Memory(1320, 3300, 350).can_start(arm.EMBEDDING))
        self.assertEqual(g.status()["loads"], 0)

    def test_cold_admission_rechecks_budget_after_old_model_is_reaped(self):
        g = self.gateway
        self.request(arm.EMBEDDING)
        before = g._child
        self.sample.side_effect = lambda: arm.Memory(1280, 3300, 1210) if before.poll() is None else arm.Memory(2570, 3300, 204)
        self.request(arm.VISION)
        self.assertEqual(g.status()["resident_models"], [arm.VISION])
        self.assertEqual(g.status()["memory_rejections"], 0)

    def test_soft_psi_inside_cold_start_does_not_double_charge_weights(self):
        g = self.gateway
        # Guaranteed to cross the 500 ms in-flight memory poll.
        g.argv[arm.VISION][3] = "import time; time.sleep(.8)\n" + g.argv[arm.VISION][3]
        cold = arm.Memory(3891, 3300, 120, 2.1, 2.09)
        loaded = arm.Memory(1500, 3300, 2867, 7.0, 6.99)
        self.sample.side_effect = lambda: loaded if g._child else cold
        pid = self.request(arm.VISION)
        self.assertGreaterEqual(self.sample.call_count, 3)
        g._maintain()
        self.assertEqual(pid, self.request(arm.VISION))
        self.assertEqual(g.status()["memory_rejections"], 0)
        self.assertEqual(g.status()["pressure_unloads"], 0)
        self.assertEqual(g.status()["loads"], 1)

    def test_soft_psi_drops_standby_and_keeps_current_worker(self):
        g = self.gateway
        self.request(arm.EMBEDDING)
        latest = self.request(arm.RERANK)
        self.sample.return_value = GOOD._replace(some_avg10=4.5, full_avg10=4.49)
        g._maintain()
        self.assertEqual(g.status()["resident_models"], [arm.RERANK])
        self.assertEqual(g.status()["pid"], latest)
        self.request(arm.EMBEDDING)
        self.assertEqual(g.status()["resident_models"], [arm.EMBEDDING])
        self.assertEqual(g.status()["memory_rejections"], 0)

    def test_psi_rise_after_pair_selection_drops_parked_worker_before_admission(self):
        g = self.gateway
        self.request(arm.RERANK)
        first = g._child
        self.sample.reset_mock()
        self.sample.side_effect = lambda: GOOD if self.sample.call_count == 1 else GOOD._replace(some_avg10=3.0)
        self.request(arm.EMBEDDING)
        self.assertIsNotNone(first.returncode)
        self.assertEqual(g.status()["resident_models"], [arm.EMBEDDING])
        self.assertEqual(g.status()["pressure_unloads"], 1)

    def test_marginal_soft_budget_waits_only_once_then_rejects_without_launch(self):
        g = self.gateway
        self.sample.return_value = arm.Memory(2820, 3300, 160, 6.0, 6.0)
        with patch.object(g.stopping, "wait") as wait, patch.object(arm.subprocess, "Popen") as launch:
            with self.assertRaises(arm.StartBlocked), g.lease(arm.VISION):
                self.fail("No admission with insufficient peak budget")
            launch.assert_not_called()
            wait.assert_called_once_with(.35)
        self.assertEqual(g.status()["last_memory_rejection"]["stage"], "admission")
        self.assertEqual(g.status()["memory_rejections"], 1)

    def test_hard_psi_during_cold_start_reaps_child_and_records_stage(self):
        g = self.gateway
        g.argv[arm.VISION][3] = "import time; time.sleep(2)\n" + g.argv[arm.VISION][3]
        high = arm.Memory(3800, 3300, 2867, 66.0, 65.9)
        self.sample.side_effect = lambda: high if g._child else GOOD
        with self.assertRaises(arm.StartBlocked), g.lease(arm.VISION):
            self.fail("Severe stall must stop a loading process")
        state = g.status()
        self.assertEqual(state["resident_models"], [])
        self.assertEqual(state["memory_rejections"], 1)
        last = state["last_memory_rejection"]
        self.assertEqual(last["some_avg10"], 66)
        self.assertEqual(last["full_avg10"], 65.9)
        self.assertEqual(last["cgroup_headroom_mb"], 433)
        self.assertEqual(last["stage"], "loading")

    def test_compact_arm_cold_mapping_pressure_does_not_kill_ready_vision(self):
        g = self.gateway
        g.compact = True
        g.argv[arm.VISION][3] = "import time; time.sleep(.8)\n" + g.argv[arm.VISION][3]
        cold = arm.Memory(3891, 3300, 120)
        mapped = arm.Memory(1500, 3300, 2867, 17.0, 16.99)
        self.sample.side_effect = lambda: mapped if g._child else cold
        pid = self.request(arm.VISION)
        g._maintain()
        self.assertEqual(g.status()["arm_stall_graces"], 1)
        self.assertEqual(g.status()["pressure_unloads"], 0)
        self.assertEqual(self.request(arm.VISION), pid)
        self.sample.side_effect = None
        self.sample.return_value = mapped._replace(some_avg10=3.0, full_avg10=3.0)
        g._maintain()
        self.assertEqual(g.status()["pid"], pid)
        self.assertEqual(g.status()["memory_rejections"], 0)

    def test_compact_grace_is_bounded_and_only_for_current_vision(self):
        g = self.gateway
        spike = arm.Memory(1500, 3300, 2867, 13.0, 12.9)
        self.request(arm.VISION)
        self.assertTrue(g._critical(g._current, spike))  # ordinary / x86 unchanged
        g.compact = True
        with patch.object(arm.time, "monotonic", return_value=100.0) as clock:
            self.assertFalse(g._critical(g._current, spike))
            clock.return_value += 3.0
            self.assertFalse(g._critical(g._current, GOOD))
            self.assertFalse(g._critical(g._current, spike))
            clock.return_value += 3.0
            self.assertTrue(g._critical(g._current, spike))
        self.assertEqual(g.status()["arm_stall_graces"], 1)
        self.request(arm.RERANK)
        self.assertTrue(g._critical(g._current, spike))
        self.assertTrue(g._critical(g._standby, spike))

    def test_compact_arm_still_rejects_severe_or_uncertain_pressure(self):
        g = self.gateway
        g.compact = True
        self.request(arm.VISION)
        spike = arm.Memory(1500, 3300, 2867, 17.0, 16.9)
        self.assertFalse(g._critical(g._current, spike))
        for bad in (spike._replace(available=940), spike._replace(available=None),
                    spike._replace(used=3045), spike._replace(limit=None),
                    spike._replace(some_avg10=25), spike._replace(some_avg10=66)):
            self.assertTrue(g._critical(g._current, bad), bad)

    def test_compact_pressure_before_spawn_only_waits_with_safe_headroom(self):
        g = self.gateway
        g.compact = True
        high = arm.Memory(3891, 3300, 120, 16.9, 16.8)
        self.sample.return_value = high
        with patch.object(g.stopping, "wait", return_value=False) as wait, \
                patch.object(arm.subprocess, "Popen") as launch:
            with self.assertRaises(arm.StartBlocked), g.lease(arm.VISION):
                self.fail("Sustained preflight stall")
            self.assertEqual(wait.call_count, 10)
            wait.reset_mock()
            for unsafe in (high._replace(limit=512), high._replace(available=940),
                           high._replace(some_avg10=66.0)):
                self.sample.return_value = unsafe
                with self.assertRaises(arm.StartBlocked), g.lease(arm.VISION):
                    self.fail("No tolerance for severe stalls or insufficient headroom")
            launch.assert_not_called()
            wait.assert_not_called()

    def test_compact_wait_aborts_on_shutdown_and_recovers_when_psi_decays(self):
        g = self.gateway
        g.compact = True
        high = arm.Memory(3891, 3300, 120, 16.9, 16.8)
        self.sample.return_value = high
        with patch.object(g.stopping, "wait", return_value=True), \
                patch.object(arm.subprocess, "Popen") as launch:
            with self.assertRaises(ConnectionAbortedError), g.lease(arm.VISION):
                self.fail("Shutdown")
            launch.assert_not_called()
        self.sample.reset_mock()
        self.sample.side_effect = lambda: high if self.sample.call_count <= 2 else GOOD
        pid = self.request(arm.VISION)
        self.assertEqual(g.status()["pid"], pid)
        self.assertEqual(g.status()["memory_rejections"], 0)

    def test_compact_sustained_stall_during_loading_still_aborts(self):
        g = self.gateway
        g.compact = True
        g.argv[arm.VISION][3] = "import time; time.sleep(2)\n" + g.argv[arm.VISION][3]
        high = arm.Memory(1500, 3300, 2867, 16.9, 16.8)
        self.sample.side_effect = lambda: high if g._child else GOOD
        with patch.object(arm, "ARM_STALL_GRACE", .2):
            with self.assertRaises(arm.StartBlocked), g.lease(arm.VISION):
                self.fail("Sustained stall must be reaped")
        self.assertEqual(g.status()["resident_models"], [])
        self.assertEqual(g.status()["last_memory_rejection"]["stage"], "loading")
