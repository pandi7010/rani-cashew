import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fire_timing_log as ftl


class DecisionTimes(unittest.TestCase):
    def test_frame_and_crossing_times_move_to_the_monotonic_clock(self):
        # wall 1000.000 s = monotonic 50.000 s; frame arrived 46 ms earlier, the cashew crossed the line 17 ms before the frame
        t = ftl.decision_times(1000000.0 - 46.0, 1000000.0 - 63.0, wall_now_s=1000.0, mono_now_s=50.0)
        self.assertAlmostEqual(t["t_decide_ms"], 50000.0)
        self.assertAlmostEqual(t["t_frame_ms"], 49954.0)
        self.assertAlmostEqual(t["t_cross_ms"], 49937.0)
        self.assertAlmostEqual(t["age_ms"], 46.0)
        self.assertAlmostEqual(t["overshoot_ms"], 17.0)
        self.assertAlmostEqual(t["late_ms"], 63.0)
        self.assertEqual(t["late_from"], "cross")

    def test_without_a_crossing_time_the_frame_is_the_base(self):
        t = ftl.decision_times(1000000.0 - 40.0, None, wall_now_s=1000.0, mono_now_s=50.0)
        self.assertEqual((t["t_cross_ms"], t["overshoot_ms"], t["late_from"]), ("", "", "frame"))
        self.assertAlmostEqual(t["late_ms"], 40.0)


class Writing(unittest.TestCase):
    def test_a_row_ends_up_in_the_daily_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = ftl.FireTimingLog(tmp).start()
            log.write({"id": "R1-1", "relay": 4, "result": "SENT", "late_ms": 63.04, "on_write_ms": 2.5, "t_cross_ms": "",
                       "speed_med_px_ms": 4.5789, "speed_med_mm_s": 472.64, "speed_n": 50})
            log.flush()
            log.stop()
            files = [f for f in os.listdir(tmp) if f.startswith("fire_timing_")]
            self.assertEqual(len(files), 1)
            with open(os.path.join(tmp, files[0]), encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(list(rows[0].keys()), ftl.CSV_FIELDS)
            self.assertEqual((rows[0]["id"], rows[0]["relay"], rows[0]["late_ms"], rows[0]["on_write_ms"]), ("R1-1", "4", "63.0", "2.5"))
            self.assertEqual((rows[0]["speed_med_px_ms"], rows[0]["speed_med_mm_s"], rows[0]["speed_n"]), ("4.579", "472.6", "50"))


if __name__ == "__main__":
    unittest.main()
