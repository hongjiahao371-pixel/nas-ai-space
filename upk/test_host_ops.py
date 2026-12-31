import importlib.util
from pathlib import Path
import socket
import struct
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("upk_ops", Path(__file__).parent / "host/agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)
ROOT = "/volume1/@appstore/com.jvsheng.nasaispace"


def service(name):
    return {"Config": {"Image": f"nasaispace/{agent.IMAGES[name]}:ugos-1.25.0-r8",
                       "Labels": {"com.docker.compose.project": "nasaispace",
                                  "com.docker.compose.service": name,
                                  "com.docker.compose.project.working_dir": ROOT}},
            "Id": "ab" * 32, "Name": f"/nasaispace-{name}-1", "RestartCount": 0,
            "HostConfig": {"Memory": 832 * agent.MIB, "MemorySwap": 1664 * agent.MIB},
            "State": {"Running": True, "Pid": 1357, "Status": "running", "StartedAt": "test",
                      "Health": {"Status": "healthy"}, "OOMKilled": False}}


class UPKAgentTests(TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(agent, "STATE", Path(d.name) / "limits.json"))

    def test_name_and_owner_labels_required_before_mutation(self):
        for field in ("project", "service", "project.working_dir"):
            row = service("speech")
            row["Config"]["Labels"]["com.docker.compose." + field] = "elsewhere"
            with patch.object(agent, "engine", return_value=row) as engine:
                with self.assertRaises(agent.Rejected):
                    agent.set_limit("speech", ROOT, 864)
                engine.assert_called_once_with("GET", "/containers/nasaispace-speech-1/json")
        for key, val in (("Name", "/nas-ai-space-speech-1"), ("Id", "../other")):
            row = service("speech")
            row[key] = val
            with patch.object(agent, "engine", return_value=row):
                with self.assertRaises(agent.Rejected):
                    agent.inspect("speech")
        with patch.object(agent, "engine") as engine:
            for name in ("embedding", "ops", "agent", "other", "app/restart"):
                with self.assertRaises(agent.Rejected):
                    agent.inspect(name)
            engine.assert_not_called()

    def test_peer_must_be_live_app_process(self):
        peer = Mock()
        with patch.object(socket, "SO_PEERCRED", 17, create=True), patch.object(agent, "inspect", return_value=service("app")):
            for pid, uid in ((1357, 0), (1358, 1000), (0, 1000)):
                peer.getsockopt.return_value = struct.pack("3i", pid, uid, uid)
                with self.assertRaises(agent.Rejected):
                    agent.authorize(peer)
            peer.getsockopt.return_value = struct.pack("3i", 1357, 1000, 1000)
            self.assertEqual(agent.authorize(peer), ROOT)

    def test_memory_updates_use_immutable_id_and_revert_swap(self):
        original = service("speech")
        original["HostConfig"]["MemorySwap"] = 1400 * agent.MIB
        with patch.object(agent, "inspect", return_value=original), patch.object(agent, "engine") as engine:
            agent.set_limit("speech", ROOT, 864)
            engine.assert_called_once_with("POST", "/containers/" + "ab" * 32 + "/update",
                                           {"Memory": 864 * agent.MIB, "MemorySwap": 1728 * agent.MIB})
            self.assertEqual(agent.limits()["speech"]["mb"], 864)
            agent.restore()
            self.assertEqual(engine.call_count, 2)
            original["HostConfig"]["Memory"] = 850 * agent.MIB
            agent.restore()
            self.assertEqual(engine.call_count, 2)
            with patch.object(agent, "usage", return_value=8 * agent.MIB):
                agent.set_limit("speech", ROOT, 832)
            self.assertEqual(engine.call_args.args[2]["MemorySwap"], 1400 * agent.MIB)
            self.assertEqual(agent.limits(), {})

    def test_low_memory_and_malformed_values_do_not_reach_docker(self):
        with patch.object(agent, "inspect", return_value=service("speech")), patch.object(agent, "engine") as engine:
            for mb in (None, "832", 8193, 511, 600.5, True):
                with self.assertRaises(agent.Rejected):
                    agent.set_limit("speech", ROOT, mb)
            with patch.object(agent, "usage", return_value=615 * agent.MIB):
                with self.assertRaises(agent.Rejected):
                    agent.set_limit("speech", ROOT, 640)
            engine.assert_not_called()

    def test_missing_one_service_does_not_hide_others(self):
        with patch.object(agent, "inspect", side_effect=agent.Rejected(502, "missing")):
            row = agent.snapshot("models", ROOT)
        self.assertEqual(row["status"], "unavailable")
        with patch.object(agent, "inspect", return_value=service("speech")), patch.object(agent, "usage", return_value=19):
            row = agent.snapshot("speech", ROOT)
        self.assertEqual(row["mem_usage_bytes"], 19)
        self.assertNotIn("Config", row)
        self.assertEqual(row["health"], "healthy")

    def test_ambiguous_update_verifies_both_limits_on_same_instance(self):
        original = service("speech")
        applied = service("speech")
        applied["HostConfig"].update(Memory=864 * agent.MIB, MemorySwap=1728 * agent.MIB)
        failure = agent.Rejected(502, "lost response")
        with patch.object(agent, "inspect", return_value=original), patch.object(
                agent, "engine", side_effect=[failure, original, failure, applied, failure, dict(applied, Id="f"*64)]):
            with self.assertRaises(agent.Rejected):
                agent.set_limit("speech", ROOT, 864)
            self.assertEqual(agent.limits(), {})
            agent.set_limit("speech", ROOT, 864)
            self.assertEqual(agent.limits()["speech"]["base"], 832 * agent.MIB)
            with self.assertRaises(agent.Rejected):
                agent.set_limit("speech", ROOT, 864)

    def test_unwritable_settings_roll_back_engine(self):
        with patch.object(agent, "inspect", return_value=service("speech")), patch.object(agent, "engine") as engine, \
                patch.object(agent, "save", side_effect=OSError):
            with self.assertRaises(agent.Rejected):
                agent.set_limit("speech", ROOT, 864)
            self.assertEqual(engine.call_count, 2)
            self.assertEqual(engine.call_args.args[2]["Memory"], 832 * agent.MIB)

    def test_companion_needs_no_tcp_listener_or_media_volume(self):
        here = Path(__file__).parent
        unit = (here / "host/nas-ai-space-upk-ops.service").read_text()
        for setting in ("DynamicUser=yes", "ProtectSystem=strict", "NoNewPrivileges=yes",
                        "RestrictAddressFamilies=AF_UNIX", "PrivateNetwork=yes"):
            self.assertIn(setting, unit)
        self.assertNotIn("MEDIA_DIR", unit)
        self.assertIn("ListenStream=" + agent.SOCKET, (here / "host/nas-ai-space-upk-ops.socket").read_text())
