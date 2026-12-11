import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import disk_guard
import cashew_log


class DiskGuardTest(unittest.TestCase):
    def setUp(self):
        disk_guard._cache.clear()

    def test_room_and_full(self):
        with mock.patch.object(disk_guard, "free_gb", return_value=50.0):
            self.assertTrue(disk_guard.has_room("x"))
        disk_guard._cache.clear()
        with mock.patch.object(disk_guard, "free_gb", return_value=5.0):
            self.assertFalse(disk_guard.has_room("x"))

    def test_unreadable_disk_counts_as_room(self):
        with mock.patch.object(disk_guard, "free_gb", return_value=None):
            self.assertTrue(disk_guard.has_room("x"))

    def test_answer_is_cached_then_refreshed(self):
        t = [0.0]
        with mock.patch.object(disk_guard, "free_gb", side_effect=[50.0, 1.0]) as m:
            self.assertTrue(disk_guard.has_room("x", clock=lambda: t[0]))
            t[0] = 1.0
            self.assertTrue(disk_guard.has_room("x", clock=lambda: t[0]))
            t[0] = 6.0
            self.assertFalse(disk_guard.has_room("x", clock=lambda: t[0]))
            self.assertEqual(m.call_count, 2)

    def test_frame_log_stops_but_csv_continues(self):
        with tempfile.TemporaryDirectory() as d:
            log = cashew_log.CashewLog(Path(d), keep_days=7, frames_enabled=True).start()
            with mock.patch.object(disk_guard, "free_gb", return_value=1.0):
                log.write({"id": 1, "result": "GOOD"}, frames=[{"a": 1}])
                log.flush()
            log.stop()
            names = os.listdir(d)
            self.assertTrue(any(n.startswith("cashews_") for n in names))
            self.assertFalse(any(n.startswith("frames_") for n in names))


if __name__ == "__main__":
    unittest.main()
