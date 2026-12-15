import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import machine_outputs as mo
import relay_output as ro
import relay_image_output as rio


class Driver:
    def __init__(self):
        self.coils, self.writes, self.frames = {}, [], []

    def write_coil(self, a, s):
        self.coils[a] = s
        self.writes.append((a, s))
        return True

    def write_coils(self, start, states):
        self.frames.append((start, list(states)))
        for i, s in enumerate(states):
            self.coils[start + i] = s
        return True

    def read_coils(self, a, n):
        return [self.coils.get(a, False)]


class Plc:
    register_type = "Coil (FC01/05/15)"

    def __init__(self):
        self.driver, self.online = Driver(), True

    def is_connected(self):
        return self.online

    def get_relay_address(self, r):
        return 100 + r - 1

    def _write_relay(self, r, s):
        return self.driver.write_coil(self.get_relay_address(r), s)


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plc, self.t = Plc(), [0.0]
        self.out = ro.RelayOutput(self.plc, is_running=lambda: False, start_thread=False)
        self.out.manual_log_dir = self.tmp.name
        self.m = mo.MachineOutputs(self.plc, self.out, path=Path(self.tmp.name) / "mo.json", clock=lambda: self.t[0], start_thread=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_disabled_by_default_writes_nothing(self):
        self.assertFalse(self.m.enabled)
        self.assertTrue(self.m.switch("Motor 1", True))
        self.assertEqual(self.plc.driver.writes, [])
        self.assertEqual(self.out.reserved_addresses, set())

    def test_enable_reserves_and_switches_off(self):
        self.assertEqual(self.m.set_enabled(True), "")
        self.assertEqual(self.out.reserved_addresses, {140, 141, 142, 143, 144})
        self.assertEqual({a for a, s in self.plc.driver.writes if not s}, {140, 141, 142, 143, 144})
        self.assertTrue(json.loads((Path(self.tmp.name) / "mo.json").read_text())["enabled"])
        self.m.set_enabled(False)
        self.assertEqual(self.m.set_addresses({"Motor 2": 118}), "")           # M118 is ejector 19
        self.m.set_enabled(True)
        res = self.out.manual_pulse(19, 100)                   # relay 19 = M118: refused, nothing written
        self.assertEqual(res, ro.REFUSED)

    def test_no_rewrite_outside_the_ladder_range_but_verify(self):
        self.m.set_enabled(True)
        self.m.switch("Motor 1", True)                          # M140: written once
        self.plc.driver.writes.clear()
        for sec in (0.5, 1.0, 2.0, 3.0, 4.0):
            self.t[0] = sec
            self.m.step()
        self.assertEqual([w for w in self.plc.driver.writes if w[0] == 140], [])      # no keep-alive: the LED stays steady
        self.plc.driver.coils[140] = False                      # something switched it OFF behind our back
        self.t[0] = 20.0
        self.m.step()
        self.assertTrue(self.plc.driver.coils[140])             # the slow read-back wrote it again

    def test_latch_and_keepalive(self):
        self.m.set_enabled(True)
        self.m.set_enabled(False)
        self.assertEqual(self.m.set_addresses({"Motor 1": 117}), "")      # a coil in the ladder reset range: rewritten
        self.m.set_enabled(True)
        self.assertEqual(self.m.switch("Motor 1", True), "")
        self.assertTrue(self.plc.driver.coils[117])
        n = len(self.plc.driver.writes)
        self.t[0] += 1.0
        self.m.step()
        self.assertGreater(len(self.plc.driver.writes), n)      # written ON again
        self.assertTrue(self.plc.driver.coils[117])
        self.m.switch("Motor 1", False)
        self.t[0] += 1.0
        self.m.step()
        self.assertFalse(self.plc.driver.coils[117])

    def test_system_on_timing_and_off(self):
        self.m.set_enabled(True)
        self.plc.driver.writes.clear()
        self.m.system_on()
        self.assertEqual([d for d in mo.DEVICES if self.m.on[d]], ["Motor 1"])
        for sec, expect in ((9.9, 1), (10.0, 2), (19.9, 2), (20.0, 3), (24.9, 3), (25.0, 4), (29.9, 4), (30.0, 5)):
            self.t[0] = sec
            self.m.step()
            self.assertEqual(sum(self.m.on.values()), expect, sec)
        self.m.system_off()
        self.assertFalse(any(self.m.on.values()))
        self.assertFalse(any(self.plc.driver.coils[a] for a in (140, 141, 142, 143, 144)))

    def test_stop_is_reverse_order(self):
        self.m.set_enabled(True)
        for d in mo.DEVICES:
            self.m.switch(d, True)
        self.plc.driver.writes.clear()
        self.assertEqual(self.m.system_stop(), "")
        order = [d for d in mo.DEVICES if not self.m.on[d]]
        self.assertEqual(order, ["Feeder 3"])
        for sec, off in ((4.9, 1), (5.0, 2), (10.0, 3), (15.0, 4), (20.0, 5)):
            self.t[0] = sec
            self.m.step()
            self.assertEqual(sum(not v for v in self.m.on.values()), off, sec)
        offs = [a for a, s in self.plc.driver.writes if not s]
        self.assertEqual(offs, [144, 143, 142, 141, 140])
        self.assertEqual(self.m.sequence_status()[0], False)

    def test_system_off_cancels_sequence(self):
        self.m.set_enabled(True)
        self.m.system_on()
        self.m.system_off()
        self.t[0] = 30.0
        self.m.step()
        self.assertFalse(any(self.m.on.values()))

    def test_plc_offline_refuses(self):
        self.m.set_enabled(True)
        self.plc.online = False
        self.assertTrue(self.m.switch("Motor 1", True))
        self.assertTrue(self.m.system_on())

    def test_disable_switches_off_and_releases(self):
        self.m.set_enabled(True)
        self.m.switch("Feeder 1", True)
        self.m.set_enabled(False)
        self.assertFalse(self.plc.driver.coils[142])
        self.assertEqual(self.out.reserved_addresses, set())

    def test_address_rules(self):
        self.assertTrue(mo.address_problems({**mo.DEFAULT_ADDRESSES, "Motor 2": 140}))
        self.assertTrue(mo.address_problems({**mo.DEFAULT_ADDRESSES, "Motor 2": 99}))
        self.assertTrue(mo.address_problems({**mo.DEFAULT_ADDRESSES, "Motor 2": 148}))
        self.assertFalse(mo.address_problems({**mo.DEFAULT_ADDRESSES, "Motor 2": 147}))
        self.assertFalse(mo.address_problems(mo.DEFAULT_ADDRESSES))
        self.m.set_enabled(True)
        self.assertTrue(self.m.set_addresses({"Motor 1": 129}))          # not while enabled

    def test_all_ejectors_off_skips_reserved(self):
        self.m.set_enabled(True)
        self.m.switch("Motor 1", True)
        self.plc.driver.writes.clear()
        self.out.all_ejectors_off()
        self.assertNotIn(140, [a for a, _ in self.plc.driver.writes])
        self.assertTrue(self.plc.driver.coils[140])

    def test_image_engine_never_frames_reserved(self):
        out = rio.ImageRelayOutput(self.plc, is_running=lambda: False, start_thread=False)
        out.reserved_addresses = {140, 141, 142, 143, 144}
        runs = out._runs({r: False for r in range(1, 41)})
        written = {s + i for s, st in runs for i in range(len(st))}
        self.assertFalse(written & {140, 141, 142, 143, 144})
        self.assertIn(120, written)


if __name__ == "__main__":
    unittest.main()
