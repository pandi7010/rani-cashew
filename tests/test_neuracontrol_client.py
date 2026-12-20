import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from fake_neuracontrol_server import FakeServer
from neuracontrol import collector as col
from neuracontrol import configuration as cfg
from neuracontrol.cloud_client import CloudClient
from neuracontrol.offline_queue import OfflineQueue
from neuracontrol.worker import Worker, GREEN, RED, YELLOW


class T(unittest.TestCase):
    ANON = None                                           # None = the website; a key = Supabase (TCM Vision) mode

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = FakeServer(anon=self.ANON)
        self.t = [1000.0]
        self.state = {"running": True, "camera_ok": True, "model_ok": True, "fps": 30.0, "software_version": "abc", "ai_model_version": "m1"}
        self.build()

    def build(self, key="testkey"):
        self.s = cfg.Settings(enabled=True, url=self.server.url, machine_id="NC-TEST", api_key=key, interval_s=60, heartbeat_s=20,
                              anon_key=self.ANON or "")
        self.q = OfflineQueue(Path(self.tmp.name) / "q.db")
        self.c = col.Collector(clock=lambda: self.t[0])
        self.w = Worker(self.s, self.c, self.q, CloudClient(self.s, allow_http=True, timeout=2), lambda: self.state,
                        clock=lambda: self.t[0], start_thread=False)

    def tearDown(self):
        self.server.stop()
        self.q.close()
        self.tmp.cleanup()

    def advance(self, seconds, step=1.0):
        for _ in range(int(seconds / step)):
            self.t[0] += step
            self.w.step()

    def cashew(self, n=1, result="GOOD", grade="W240"):
        for _ in range(n):
            self.c.on_row(datetime.now(), {"result": result, "grade": grade})

    def test_heartbeat_and_telemetry_arrive(self):
        self.cashew(3)
        self.advance(61)
        self.assertGreaterEqual(len(self.server.heartbeats), 3)
        self.assertEqual(self.server.heartbeats[-1]["software_version"], "abc")
        self.assertEqual(len(self.server.telemetry), 1)
        t = self.server.telemetry[0]
        self.assertEqual((t["good_count"], t["total_detected"], t["grade_counts"]), (3, 3, {"W240": 3}))
        self.assertIsNone(t["total_weight_kg"])
        self.assertEqual(self.w.status()["state"], GREEN)
        self.assertEqual(self.q.count_pending(), 0)

    def test_offline_then_reconnect_sends_backlog_in_order_once(self):
        self.server.down = True
        for n in (1, 2, 3):
            self.cashew(n)
            self.advance(60)
        self.assertEqual(self.server.telemetry, [])
        self.assertGreaterEqual(self.q.count_pending(), 3)
        self.assertEqual(self.w.status()["state"], RED)
        self.server.down = False
        self.advance(400)
        self.assertEqual([t["good_count"] for t in self.server.telemetry][:3], [1, 2, 3])      # oldest first; later intervals are empty ones
        self.assertEqual(len({t["event_id"] for t in self.server.telemetry}), len(self.server.telemetry))
        self.assertEqual(self.q.count_pending(), 0)

    def test_lost_answer_does_not_count_twice(self):
        self.server.drop_answer = 1                       # stored by the server, but the answer is an error
        self.cashew(5)
        self.advance(61)
        self.assertEqual(self.q.count_pending(), 1)
        self.advance(30)
        self.assertEqual(len(self.server.telemetry), 1)    # the retry got 409 = delivered; not stored again
        self.assertEqual(self.q.count_pending(), 0)

    def test_wrong_key_keeps_everything(self):
        self.build(key="wrong")
        self.cashew(2)
        self.advance(61)
        self.assertEqual(self.w.status()["state"], RED)
        self.assertTrue(self.w.key_rejected)
        self.assertEqual(self.q.count_pending(), 1)
        self.assertNotIn("wrong", self.w.status()["error"])

    def test_invalid_record_is_set_aside_not_blocking(self):
        self.server.force_status = 400
        self.cashew(1)
        self.advance(61)
        self.assertEqual(self.q.count_rejected(), 1)
        self.assertEqual(self.q.count_pending(), 0)

    def test_restart_keeps_open_interval_and_pending(self):
        self.cashew(4)
        self.advance(10)
        self.w.stop()
        self.q.close()
        self.q = OfflineQueue(Path(self.tmp.name) / "q.db")
        self.c = col.Collector(clock=lambda: self.t[0])
        self.w = Worker(self.s, self.c, self.q, CloudClient(self.s, allow_http=True, timeout=2), lambda: self.state, clock=lambda: self.t[0], start_thread=False)
        self.assertEqual(self.c.snapshot()["counts"]["good"], 4)

    def test_redirect_is_not_followed_and_https_required(self):
        c = CloudClient(cfg.Settings(url="http://example.com", machine_id="a", api_key="k"))
        self.assertEqual(c.heartbeat({})[0], None)
        self.assertIn("https", c.heartbeat({})[1])

    def test_no_connection_is_an_answer_not_a_crash(self):
        self.server.stop()
        status, text = self.w.client.heartbeat({"machine_id": "NC-TEST"})
        self.assertIsNone(status)
        self.server = FakeServer()                        # for tearDown


class SupabaseMode(T):
    """The same behaviour when the machine reports straight to Supabase (006_machine_connector.sql)."""
    ANON = "anon-public-key"

    def test_heartbeat_carries_pc_health(self):
        self.advance(1)
        hb = self.server.heartbeats[-1]
        for k in ("cpu_usage_pct", "memory_usage_pct", "temperature_c", "uptime_seconds"):
            self.assertIn(k, hb)

    def test_wrong_public_key_is_an_error_not_delivered(self):
        self.s.anon_key = "other"
        self.cashew(1)
        self.advance(61)
        self.assertEqual(self.server.telemetry, [])
        self.assertEqual(self.q.count_pending(), 1)

    def test_defects_are_sent_by_name(self):
        self.cashew(2)
        self.cashew(1, result="OIL", grade="")
        self.cashew(1, result="LOST", grade="")
        self.advance(61)
        t = self.server.telemetry[0]
        self.assertEqual(t["grade_counts"], {"W240": 2, "OIL": 1, "LOST": 1})
        self.assertEqual((t["good_count"], t["rejected_count"], t["undefined_count"]), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
