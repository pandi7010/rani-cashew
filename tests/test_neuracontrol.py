import os
import stat
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from neuracontrol import collector as col
from neuracontrol import configuration as cfg
from neuracontrol.offline_queue import OfflineQueue
from cashew_log import CashewLog


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.t = [100.0]
        self.c = col.Collector(idle_after_s=30, clock=lambda: self.t[0])

    def row(self, result, grade=""):
        self.c.on_row(datetime.now(), {"result": result, "grade": grade})

    def test_categories(self):
        for r in ("GOOD", "GOOD", "UNDEFINED", "LOST", "REJECTION", "DOUBLE KERNEL", "UPW", "TESTA"):
            self.row(r, "W240" if r == "GOOD" else "")
        for r in ("MERGED", "NOISE", "BACKGROUND", "", "IGNORED: NOISE"):
            self.row(r)
        s = self.c.snapshot()
        self.assertEqual(s["counts"], {"good": 2, "undefined": 2, "rejected": 4})
        self.assertEqual(s["grades"], {"W240": 2, "UNDEFINED": 1, "LOST": 1, "REJECTION": 1, "DOUBLE KERNEL": 1, "UPW": 1, "TESTA": 1})
        p = col.telemetry_payload(s, "M1")
        self.assertEqual(p["total_detected"], p["good_count"] + p["undefined_count"] + p["rejected_count"])
        self.assertEqual(p["total_detected"], 8)
        self.assertIsNone(p["good_weight_kg"])
        self.assertEqual(p["grade_categories"], {"W240": "good", "UNDEFINED": "undefined", "LOST": "undefined", "REJECTION": "rejected",
                                                 "DOUBLE KERNEL": "rejected", "UPW": "rejected", "TESTA": "rejected"})
        for cat, key in (("good", "good_count"), ("undefined", "undefined_count"), ("rejected", "rejected_count")):
            self.assertEqual(sum(n for g, n in p["grade_counts"].items() if p["grade_categories"][g] == cat), p[key])

    def test_grade_names_come_from_rows(self):
        self.row("GOOD", "SW210")
        self.row("GOOD", "WW320")
        self.row("GOOD", "")
        self.assertEqual(self.c.snapshot()["grades"], {"SW210": 1, "WW320": 1, "NO_GRADE": 1})

    def test_time_states(self):
        self.c.tick(True, True, True)
        self.row("GOOD", "A")
        for _ in range(10):
            self.t[0] += 1
            self.c.tick(True, True, True)
        self.t[0] += 40                     # gap bigger than 5 s is capped
        self.c.tick(True, True, True)
        for _ in range(5):
            self.t[0] += 1
            self.c.tick(True, False, True)      # camera missing while RUNNING = error / downtime
        for _ in range(3):
            self.t[0] += 1
            self.c.tick(False, True, True)
        s = self.c.snapshot()["seconds"]
        self.assertAlmostEqual(s["running"], 14, delta=1)       # 10 s of ticks + the 5 s cap of the 40 s gap (a suspend is not counted)
        self.assertLess(sum(s.values()), 30)
        self.assertAlmostEqual(s["error"], 5, delta=1)
        self.assertAlmostEqual(s["stopped"], 2, delta=1)

    def test_idle_after_no_cashew(self):
        self.row("GOOD", "A")
        self.c.tick(True, True, True)
        self.t[0] += 31
        self.assertEqual(self.c.tick(True, True, True), "idle")
        self.row("GOOD", "A")
        self.assertEqual(self.c.tick(True, True, True), "running")

    def test_close_starts_new_interval_with_new_id(self):
        self.row("GOOD", "A")
        first = self.c.close()
        self.assertEqual(first["counts"]["good"], 1)
        self.assertEqual(self.c.snapshot()["counts"]["good"], 0)
        self.assertNotEqual(first["event_id"], self.c.snapshot()["event_id"])

    def test_listener_in_cashew_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = CashewLog(tmp, frames_enabled=False)
            seen = []
            log.listeners.append(lambda when, row: seen.append(row["result"]))
            log.listeners.append(lambda when, row: 1 / 0)            # a failing listener must not stop the log
            log.start()
            log.write({"id": 1, "result": "GOOD"})
            log.write({"id": 2, "result": "UNDEFINED"})
            log.flush()
            log.stop()
            self.assertEqual(seen, ["GOOD", "UNDEFINED"])
            self.assertTrue(list(Path(tmp).glob("cashews_*.csv")))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "q.db"
        self.q = OfflineQueue(self.path)

    def tearDown(self):
        self.q.close()
        self.tmp.cleanup()

    def rec(self, n):
        return {"event_id": f"evt-{n}", "started": 1.0, "counts": {"good": n, "undefined": 0, "rejected": 0}, "grades": {}, "seconds": {}}

    def test_oldest_first_and_kept_until_done(self):
        for n in (1, 2, 3):
            self.q.add(self.rec(n))
            time.sleep(0.002)
        self.q.add(self.rec(2))                                   # same event_id: not stored twice
        self.assertEqual([e for e, _ in self.q.pending()], ["evt-1", "evt-2", "evt-3"])
        self.q.attempted("evt-1")                                 # a failed try deletes nothing
        self.assertEqual(self.q.count_pending(), 3)
        self.q.mark_done("evt-1")
        self.assertEqual([e for e, _ in self.q.pending()], ["evt-2", "evt-3"])

    def test_rejected_is_kept_and_does_not_block(self):
        self.q.add(self.rec(1))
        self.q.add(self.rec(2))
        self.q.mark_rejected("evt-1", "invalid")
        self.assertEqual([e for e, _ in self.q.pending()], ["evt-2"])
        self.assertEqual(self.q.count_rejected(), 1)

    def test_survives_restart_and_open_interval(self):
        self.q.add(self.rec(1))
        self.q.save_open(self.rec(9))
        self.q.close()
        self.q = OfflineQueue(self.path)
        self.assertEqual(self.q.count_pending(), 1)
        self.assertEqual(self.q.load_open()["event_id"], "evt-9")
        c = col.Collector()
        c.restore(self.q.load_open())
        self.assertEqual(c.snapshot()["event_id"], "evt-9")
        self.assertEqual(c.snapshot()["counts"]["good"], 9)


class ConfigTests(unittest.TestCase):
    def test_file_mode_and_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "n.json"
            s = cfg.Settings(enabled=True, url="https://x.example.com", machine_id="NC-1", api_key="secretkey123")
            cfg.save(s, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            back = cfg.load(path)
            self.assertEqual(back.api_key, "secretkey123")
            self.assertNotIn("secretkey", repr(back))
            self.assertNotIn("secretkey", back.masked_key())
            self.assertEqual(back.problems(), [])
            self.assertTrue(cfg.Settings(url="http://x.com", machine_id="a", api_key="b").problems())
            self.assertTrue(cfg.Settings(url="https://x.com/api", machine_id="a", api_key="b").problems())
            self.assertFalse(cfg.load(Path(tmp) / "missing.json").enabled)


if __name__ == "__main__":
    unittest.main()
