import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import belt_speed
import belt_timing as bt


def meter_with(px_ms, n, roi=1):
    m = belt_speed.BeltSpeedMeter()
    for _ in range(n):
        m.add(roi, px_ms)
    return m


REF = {"1": {"speed_mm_s": 490.0, "measured_px_ms": 4.6}, "2": {"speed_mm_s": 480.0, "measured_px_ms": 4.5}}


class Formula(unittest.TestCase):
    def test_the_valve_centre_reaches_the_cashew_centre_whatever_the_pulse(self):
        for pulse in (100, 200, 300, 40):
            delay = bt.delay_ms(2000.0, 0.0, 500.0, pulse, 0.0)
            self.assertAlmostEqual(delay + pulse / 2.0, 4000.0)           # centre of the pulse = 2000 mm / 500 mm/s

    def test_late_and_valve_response_are_taken_off_and_offset_moves_the_fire_in_mm(self):
        base = bt.raw_delay_ms(2000.0, 0.0, 500.0, 200, 0.0, 0.0)
        self.assertAlmostEqual(bt.raw_delay_ms(2000.0, 0.0, 500.0, 200, 63.0, 0.0), base - 63.0)
        self.assertAlmostEqual(bt.raw_delay_ms(2000.0, 0.0, 500.0, 200, 0.0, 15.0), base - 15.0)
        self.assertAlmostEqual(bt.raw_delay_ms(2000.0, 10.0, 500.0, 200, 0.0, 0.0), base + 20.0)     # +10 mm at 500 mm/s = +20 ms
        self.assertAlmostEqual(bt.raw_delay_ms(2000.0, -10.0, 500.0, 200, 0.0, 0.0), base - 20.0)

    def test_a_faster_belt_shortens_the_delay_in_proportion(self):
        slow = bt.raw_delay_ms(3000.0, 0.0, 500.0, 0, 0.0)
        fast = bt.raw_delay_ms(3000.0, 0.0, 525.0, 0, 0.0)
        self.assertAlmostEqual(fast, slow / 1.05)

    def test_never_below_zero_but_the_raw_value_is_kept(self):
        self.assertEqual(bt.delay_ms(100.0, 0.0, 500.0, 200, 300.0), 0.0)
        self.assertLess(bt.raw_delay_ms(100.0, 0.0, 500.0, 200, 300.0), 0.0)
        with self.assertRaises(ValueError):
            bt.raw_delay_ms(100.0, 0.0, 0.0, 200, 0.0)


class Speed(unittest.TestCase):
    def test_ratio_of_two_tracker_numbers_scales_the_reference(self):
        sp = bt.belt_speed(1, meter_with(4.6 * 1.04, 50), REF)
        self.assertAlmostEqual(sp.ratio, 1.04)
        self.assertAlmostEqual(sp.speed_mm_s, 490.0 * 1.04)
        self.assertEqual((sp.source, sp.n, sp.clamped), ("measured", 50, False))

    def test_a_px_per_mm_error_cancels(self):
        # the tracker reads every speed 7 % too high (px/ms are real pixels, only the mm are wrong): the ratio does not see it
        self.assertAlmostEqual(bt.belt_speed(1, meter_with(4.6, 50), REF).ratio, 1.0)

    def test_too_few_samples_use_the_reference(self):
        sp = bt.belt_speed(1, meter_with(9.9, bt.MIN_SAMPLES - 1), REF)
        self.assertEqual((sp.speed_mm_s, sp.ratio, sp.source), (490.0, 1.0, f"reference (n={bt.MIN_SAMPLES - 1})"))
        self.assertEqual(bt.belt_speed(1, belt_speed.BeltSpeedMeter(), REF).source, "reference (n=0)")
        self.assertEqual(bt.belt_speed(1, meter_with(4.6, bt.MIN_SAMPLES), REF).source, "measured")

    def test_the_ratio_is_limited_to_ten_percent_and_the_event_is_flagged(self):
        high = bt.belt_speed(1, meter_with(4.6 * 1.5, 50), REF)
        low = bt.belt_speed(1, meter_with(4.6 * 0.5, 50), REF)
        self.assertEqual((high.clamped, high.source), (True, "CLAMPED"))
        self.assertAlmostEqual(high.ratio, 1.10)
        self.assertAlmostEqual(high.raw_ratio, 1.5)
        self.assertAlmostEqual(low.ratio, 0.90)
        self.assertAlmostEqual(high.speed_mm_s, 490.0 * 1.10)

    def test_lanes_are_separate_and_a_missing_reference_is_an_error(self):
        m = belt_speed.BeltSpeedMeter()
        for _ in range(30):
            m.add(2, 4.5 * 1.02)
        self.assertAlmostEqual(bt.belt_speed(2, m, REF).speed_mm_s, 480.0 * 1.02)
        self.assertEqual(bt.belt_speed(1, m, REF).source, "reference (n=0)")
        with self.assertRaises(ValueError):
            bt.belt_speed(1, m, {})
        with self.assertRaises(ValueError):
            bt.belt_speed(1, m, {"1": {"speed_mm_s": 0, "measured_px_ms": 4.6}})


class Migration(unittest.TestCase):
    SPACING = {r: 200.0 for r in range(1, 41)}

    def test_line_distances_add_up_per_roi(self):
        d = bt.line_distances(self.SPACING)
        self.assertEqual((d[1], d[2], d[20], d[21], d[40]), (200.0, 400.0, 4000.0, 200.0, 4000.0))

    def test_the_anchor_ejector_keeps_its_old_delay_and_the_others_show_the_difference(self):
        pulse, late, old = 200.0, 63.6, {r: 0.0 for r in range(1, 41)}
        old[20], old[40] = 8127.0, 8120.0
        v1 = bt.implied_speed(4000.0, 8127.0, pulse, late)
        v2 = bt.implied_speed(4000.0, 8120.0, pulse, late)
        self.assertAlmostEqual(4000.0 / v1 * 1000.0, 8127.0 + 100.0 + 63.6)
        rows = {r["relay"]: r for r in bt.migration_rows(self.SPACING, old, pulse, late, {1: v1, 2: v2})}
        self.assertAlmostEqual(rows[20]["diff_ms"], 0.0)
        self.assertAlmostEqual(rows[40]["diff_ms"], 0.0)
        self.assertAlmostEqual(rows[20]["new_ms"], 8127.0)
        self.assertAlmostEqual(rows[1]["diff_mm"], rows[1]["diff_ms"] * v1 / 1000.0)

    def test_a_migrated_ejector_fires_where_the_old_one_did(self):
        # old: fired `delay` after the decision, which came `late` after the crossing: air centre at crossing + late + delay + pulse/2.
        # new: fires at decision + delay_new with the SAME late: air centre at crossing + late + delay_new + pulse/2. They match at ratio 1.
        pulse, late, speed, distance, old_delay = 200.0, 63.6, 493.2, 4088.7, 8127.0
        speed = bt.implied_speed(distance, old_delay, pulse, late)
        new = bt.delay_ms(distance, 0.0, speed, pulse, late)
        self.assertAlmostEqual(new, old_delay)
        for other_pulse in (100.0, 300.0):                          # a new pulse needs no re-tune: the air centre stays at the same time
            moved = bt.delay_ms(distance, 0.0, speed, other_pulse, late)
            self.assertAlmostEqual(late + moved + other_pulse / 2.0, late + old_delay + pulse / 2.0)


class Grader(unittest.TestCase):
    """SharedState config round trip and the fire plan of ProcessingThread (no camera, no PLC)."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("GSN_UI_OFFSCREEN", "1")
        import cashew_cnn_grader as g
        import lane_tracker
        cls.g, cls.lane_tracker = g, lane_tracker
        # SharedState loads and SAVES g.CFG_PATH: work on a copy, never on the owner's settings.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        copy = os.path.join(tmp.name, "pneumatic_config.json")
        shutil.copy(g.CFG_PATH, copy)
        cls.addClassCleanup(setattr, g, "CFG_PATH", g.CFG_PATH)
        g.CFG_PATH = copy

    def state(self):
        ss = self.g.SharedState(["GOOD_CASHEW"])
        ss.distances_mm = [200.0] * 40
        ss.delays_ms = [111] * 40
        ss.pulses_ms = [200] * 40
        ss.timing_reference = {"1": {"speed_mm_s": 500.0, "measured_px_ms": 5.0}, "2": {"speed_mm_s": 500.0, "measured_px_ms": 5.0}}
        ss.offset_mm = [0.0] * 40
        ss.valve_response_ms = 0.0
        ss.timing_mode = bt.MODE_DELAYS
        return ss

    def test_timing_block_round_trip_and_distance_mode_needs_a_reference(self):
        ss = self.state()
        ss.valve_response_ms, ss.offset_mm[4], ss.timing_mode = 12.5, -7.5, bt.MODE_DISTANCE
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cfg.json")
            ss.save_to_config(path)
            with open(path) as f:
                saved = json.load(f)
            self.assertEqual(saved["delays_ms"]["1"], 111)                       # the backup is saved as it was
            self.assertEqual((saved["timing"]["mode"], saved["timing"]["valve_response_ms"], saved["timing"]["offset_mm"]["5"]), ("distance", 12.5, -7.5))
            other = self.g.SharedState(["GOOD_CASHEW"])
            other.load_from_config(path)
            self.assertEqual((other.timing_mode, other.valve_response_ms, other.offset_mm[4]), ("distance", 12.5, -7.5))
            self.assertEqual(other.timing_reference["1"]["speed_mm_s"], 500.0)
            saved["timing"]["reference"] = {}
            with open(path, "w") as f:
                json.dump(saved, f)
            third = self.g.SharedState(["GOOD_CASHEW"])
            third.load_from_config(path)
            self.assertEqual(third.timing_mode, bt.MODE_DELAYS)                  # no reference: back to the old delays

    def plan_of(self, ss, meter=None, comp_ms=0.0, path=None, relay=3, pulse=200):
        me = types.SimpleNamespace(shared_state=ss, belt_meter=meter or belt_speed.BeltSpeedMeter(), _late_recent=__import__("collections").deque(maxlen=50),
                                   _note_clamp=lambda rid, sp: None)
        now_ms = time.time() * 1000.0
        # centroid crossed x = 250 (right to left) 40 ms ago, the decision frame arrived 10 ms ago
        trk = types.SimpleNamespace(path=path or [(now_ms - 60.0, 270.0, 100.0), (now_ms - 20.0, 230.0, 100.0)])
        return self.g.ProcessingThread._fire_plan(me, trk, 1, relay, "right_to_left", 250, now_ms - 10.0, 700, pulse, comp_ms, 4.6)

    def test_old_mode_is_exactly_the_old_behaviour(self):
        delay, plan = self.plan_of(self.state(), comp_ms=0.0)
        self.assertEqual(delay, 700.0)
        delay, plan = self.plan_of(self.state(), comp_ms=25.0)
        self.assertEqual((delay, plan["timing_mode"]), (675.0, "delays_ms"))

    def test_distance_mode_uses_the_formula_with_the_measured_late(self):
        ss = self.state()
        ss.timing_mode, ss.valve_response_ms = bt.MODE_DISTANCE, 15.0
        ss.offset_mm[2] = 10.0                                   # relay 3: line distance 600 mm, +10 mm
        delay, plan = self.plan_of(ss, relay=3)
        self.assertEqual((plan["timing_mode"], plan["late_from"], plan["speed_source"], plan["clamp_event"]), ("distance", "cross", "reference (n=0)", 0))
        self.assertAlmostEqual(plan["late_ms"], 40.0, delta=5.0)             # crossed x = 250 half way between the two detections: 40 ms ago
        expected = bt.raw_delay_ms(600.0, 10.0, 500.0, 200, plan["late_used_ms"], 15.0)
        self.assertAlmostEqual(delay, max(0.0, expected))
        self.assertAlmostEqual(plan["computed_delay_ms"], expected)
        self.assertEqual((plan["distance_mm"], plan["offset_mm"], plan["valve_response_ms"], plan["speed_used_mm_s"]), (600.0, 10.0, 15.0, 500.0))

    def test_pulse_change_needs_no_retune_in_the_fire_plan(self):
        ss = self.state()
        ss.timing_mode = bt.MODE_DISTANCE
        d200, p200 = self.plan_of(ss, pulse=200)
        d100, p100 = self.plan_of(ss, pulse=100)
        self.assertAlmostEqual((d100 + 100 / 2.0) - (d200 + 200 / 2.0), p100["late_used_ms"] - p200["late_used_ms"], delta=2.0)

    def test_a_clamped_speed_is_flagged_and_used_at_the_limit(self):
        ss = self.state()
        ss.timing_mode = bt.MODE_DISTANCE
        delay, plan = self.plan_of(ss, meter=meter_with(7.5, 50))                # 50 % faster than the reference
        self.assertEqual((plan["clamp_event"], plan["speed_source"]), (1, "CLAMPED"))
        self.assertAlmostEqual(plan["speed_used_mm_s"], 550.0)
        self.assertAlmostEqual(plan["raw_ratio"], 1.5)

    def test_a_cashew_first_seen_after_the_line_adds_its_way_past_the_line(self):
        ss = self.state()
        ss.timing_mode = bt.MODE_DISTANCE
        now_ms = time.time() * 1000.0
        delay, plan = self.plan_of(ss, comp_ms=30.0, path=[(now_ms - 20.0, 200.0, 100.0), (now_ms - 10.0, 150.0, 100.0)])
        self.assertEqual(plan["late_from"], "frame")
        self.assertAlmostEqual(plan["late_used_ms"], plan["late_ms"] + 30.0)

    def test_the_reference_speed_can_be_corrected_without_touching_the_measured_value(self):
        ss = self.state()
        self.assertTrue(ss.set_reference_speed(1, 480.5))
        self.assertEqual((ss.timing_reference["1"]["speed_mm_s"], ss.timing_reference["1"]["measured_px_ms"]), (480.5, 5.0))
        self.assertFalse(ss.set_reference_speed(1, 50.0))            # not a belt speed
        ss.timing_reference = {}
        self.assertFalse(ss.set_reference_speed(1, 480.0))           # no reference to correct

    def test_a_broken_distance_plan_falls_back_to_the_old_delay(self):
        ss = self.state()
        ss.timing_mode = bt.MODE_DISTANCE
        ss.timing_reference = {}
        delay, plan = self.plan_of(ss)
        self.assertEqual((delay, plan["timing_mode"]), (700.0, "delays_ms (distance mode failed)"))


if __name__ == "__main__":
    unittest.main()
