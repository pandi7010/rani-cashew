import os
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from fake_neuracontrol_server import FakeServer
from neuracontrol import configuration as cfg
from neuracontrol import remote as rc
from neuracontrol.cloud_client import CloudClient


def now_iso(seconds_ago=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()


class StartRules(unittest.TestCase):
    def test_rules(self):
        self.assertIn("switched off", rc.start_problem("READY", False))
        self.assertEqual(rc.start_problem("READY", True), "")
        self.assertEqual(rc.start_problem("RUNNING", True), "")
        self.assertIn("ejector check", rc.start_problem("READY", True, ejector_busy=True))
        self.assertIn("training", rc.start_problem("READY", True, training=True))
        self.assertIn("Vision Setup", rc.start_problem("READY", True, roi_ready=False))
        self.assertIn("not ready", rc.start_problem("CALIBRATING", True))

    def test_age(self):
        self.assertLess(rc.command_age_s(now_iso()), 2)
        self.assertGreater(rc.command_age_s(now_iso(120)), 100)


class RemoteLoop(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer(anon="anon")
        self.s = cfg.Settings(url=self.server.url, machine_id="NC-TEST", api_key="testkey", anon_key="anon")
        self.seen = []
        self.r = rc.RemoteControl(CloudClient(self.s, allow_http=True, timeout=2), self.executor, start_thread=False)

    def tearDown(self):
        self.server.stop()

    def executor(self, cmd, finish):
        self.seen.append(cmd["command"])
        finish(rc.DONE, "ok " + cmd["command"])

    def wait_acks(self, n):
        for _ in range(50):
            if len(self.server.acks) >= n:
                return
            time.sleep(0.05)

    def test_command_is_carried_out_and_answered(self):
        self.server.commands = [{"id": "c1", "command": "stop", "requested_by": "admin", "created_at": now_iso()}]
        self.assertEqual(self.r.poll_once(), 1)
        self.wait_acks(1)
        self.assertEqual(self.seen, ["stop"])
        self.assertEqual(self.server.acks, [("c1", "done", "ok stop")])
        self.assertEqual(self.r.poll_once(), 0)

    def test_old_command_is_refused_not_run(self):
        self.server.commands = [{"id": "c2", "command": "start", "created_at": now_iso(300)}]
        self.r.poll_once()
        self.wait_acks(1)
        self.assertEqual(self.seen, [])
        self.assertEqual(self.server.acks[0][1], "refused")

    def test_executor_error_is_answered(self):
        def boom(cmd, finish):
            raise RuntimeError("x")
        self.r.executor = boom
        self.server.commands = [{"id": "c3", "command": "stop", "created_at": now_iso()}]
        self.r.poll_once()
        self.wait_acks(1)
        self.assertEqual(self.server.acks[0][1], "refused")

    def test_finish_only_once(self):
        def twice(cmd, finish):
            finish(rc.DONE, "a")
            finish(rc.REFUSED, "b")
        self.r.executor = twice
        self.server.commands = [{"id": "c4", "command": "stop", "created_at": now_iso()}]
        self.r.poll_once()
        self.wait_acks(1)
        time.sleep(0.2)
        self.assertEqual(len(self.server.acks), 1)

    def test_wrong_key_does_nothing(self):
        self.s.api_key = "wrong"
        self.server.commands = [{"id": "c5", "command": "stop", "created_at": now_iso()}]
        self.assertEqual(self.r.poll_once(), 0)
        self.assertEqual(self.seen, [])

    def test_website_mode_has_no_commands(self):
        status, _text, commands = CloudClient(cfg.Settings(url=self.server.url, machine_id="NC-TEST", api_key="testkey"), allow_http=True).poll_commands()
        self.assertIsNone(status)
        self.assertEqual(commands, [])

    def test_heartbeat_carries_remote_flags(self):
        from neuracontrol import collector as col
        from neuracontrol.offline_queue import OfflineQueue
        from neuracontrol.worker import Worker
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        q = OfflineQueue(Path(tmp.name) / "q.db")
        t = [1000.0]
        state = {"running": False, "camera_ok": True, "model_ok": True, "fps": 0.0,
                 "metadata": {"remote_control": True, "remote_start_enabled": False, "phase": "READY"}}
        w = Worker(self.s, col.Collector(clock=lambda: t[0]), q, CloudClient(self.s, allow_http=True), lambda: state,
                   clock=lambda: t[0], start_thread=False)
        w.step()
        self.assertEqual(self.server.heartbeats[-1]["metadata"]["remote_start_enabled"], False)
        q.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
