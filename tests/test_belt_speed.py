import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import belt_speed as bs


class Meter(unittest.TestCase):
    def test_rolling_median_uses_only_the_last_samples_and_the_run_keeps_all(self):
        m = bs.BeltSpeedMeter(samples=5)
        for v in (1, 1, 1, 1, 1, 10, 10, 10, 10, 10):
            m.add(1, v)
        self.assertEqual(m.rolling(1), (10, 5))
        self.assertEqual(m.run_stats(1)[3], 10)
        self.assertEqual(m.rolling(2), (None, 0))
        self.assertIsNone(m.run_stats(2))

    def test_bad_samples_and_clear(self):
        m = bs.BeltSpeedMeter()
        for v in (None, 0, -1):
            m.add(1, v)
        self.assertEqual(m.rolling(1), (None, 0))
        m.add(1, 4.5)
        m.clear()
        self.assertEqual(m.rolling(1), (None, 0))


class RunLines(unittest.TestCase):
    def test_a_line_per_lane_with_mm_per_s_and_the_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "vfd_note.txt"), "w", encoding="utf-8") as f:
                f.write("VFD 42.0 Hz\n")
            m = bs.BeltSpeedMeter()
            for v in (4.4, 4.5, 4.6):
                m.add(1, v)
            bs.write_run_lines(tmp, "5min", 300.0, m, lambda roi: 10.0)
            bs.write_run_lines(tmp, "stop", 400.0, m, lambda roi: 10.0)       # second call appends, one header
            with open(os.path.join(tmp, "belt_speed_runs.csv"), encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)                                    # lane 2 had no samples: no line
            r = rows[0]
            self.assertEqual((r["when"], r["roi"], r["vfd_note"], r["speed_mm_s"], r["n"], r["run_s"]), ("5min", "1", "VFD 42.0 Hz", "450.0", "3", "300"))

    def test_no_samples_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bs.write_run_lines(tmp, "5min", 300.0, bs.BeltSpeedMeter(), lambda roi: 10.0)
            self.assertFalse(os.path.exists(os.path.join(tmp, "belt_speed_runs.csv")))


if __name__ == "__main__":
    unittest.main()
