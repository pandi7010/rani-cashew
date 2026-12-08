"""The coil-image engine (relay_image_output.py): timing, order, merge, link loss, and that the fire path never waits for Modbus.
A simulated clock and a fake PLC with coil memory and a Modbus round trip time; no real PLC is touched."""
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import relay_output as ro
from relay_image_output import ImageRelayOutput
from relay_output import RelayOutput
from test_ejector_check import FakeCheckPLC, FakeDriver

T0 = 1000.0


class ImgDriver(FakeDriver):
    def __init__(self, plc):
        super().__init__(plc)
        self.client = type("Client", (), {"last_except": 0})()

    def write_coils(self, start, states):
        p = self.plc
        sim = p.sim
        t0 = sim.t[0] if sim else time.monotonic()
        if sim:
            sim.t[0] += p.latency                              # the Modbus round trip: the sender is busy, the engine cannot run (pessimistic)
        elif p.latency:
            time.sleep(p.latency)
        if not p.connected_flag or p.fail_fc15:
            return False
        p.frames.append((t0, start, list(states)))
        for i, state in enumerate(states):
            if p.coils.get(start + i, False) != state:
                p.coil_log.append((t0 + p.latency / 2.0, start + i, state))
            p.coils[start + i] = state
        return True


class ImagePLC(FakeCheckPLC):
    def __init__(self, sim=None, latency=0.003):
        super().__init__()
        self.sim, self.latency, self.fail_fc15 = sim, latency, False
        self.frames, self.coil_log = [], []
        self.driver = ImgDriver(self)

    def _write_relay(self, relay, state):                       # single coil write (the FC05 fallback, the legacy engine)
        before = self.coils.get(self.get_relay_address(relay), False)
        ok = FakeCheckPLC._write_relay(self, relay, state)
        if ok and before != state:
            self.coil_log.append((self.sim.t[0] if self.sim else time.monotonic(), self.get_relay_address(relay), state))
        return ok


class Sim:
    def __init__(self, latency=0.003, keepalive=0.05):
        self.t = [T0]
        self.running = [True]
        self.plc = ImagePLC(self, latency)
        self.out = ImageRelayOutput(self.plc, is_running=lambda: self.running[0], clock=lambda: self.t[0], mono=lambda: self.t[0],
                                    start_thread=False, keepalive_s=keepalive)
        self.rows = []
        self.out.timing_sink = self.rows.append
        self.max_overdue = 0
        self.out.send_step()                                     # connect: ALL-OFF first
        assert self.out.is_connected()

    def rel(self, t):
        return t - T0

    def run(self, until, events=(), step=0.001):
        events = sorted(events, key=lambda e: e[0])
        while self.t[0] - T0 < until:
            while events and events[0][0] <= self.t[0] - T0 + 1e-9:
                events.pop(0)[1]()
            self.out.step()
            self.out.send_step()
            with self.out._lock:
                overdue = [d for d, _, _ in self.out._queue if d <= self.t[0] - 0.015]
            self.max_overdue = max(self.max_overdue, len(overdue))
            self.t[0] += step

    def on_times(self, relay):
        a = self.plc.get_relay_address(relay)
        return [self.rel(t) for t, addr, state in self.plc.coil_log if addr == a and state]

    def off_times(self, relay):
        a = self.plc.get_relay_address(relay)
        return [self.rel(t) for t, addr, state in self.plc.coil_log if addr == a and not state]

    def fire(self, relay, delay_ms, pulse_ms=200, name=None):
        return self.out.fire(relay, delay_ms, pulse_ms, source=name or f"A{relay}", timing={"id": name or f"A{relay}", "due_hint": delay_ms})


class Startup(unittest.TestCase):
    def test_the_first_frame_after_connect_is_all_off_and_only_ejector_addresses_are_written(self):
        sim = Sim()
        first = sim.plc.frames[0]
        self.assertEqual((first[1], len(first[2]), any(first[2])), (100, 40, False))
        self.sim = sim
        sim.fire(5, 0)
        sim.run(0.5)
        addresses = {a for _, start, states in sim.plc.frames for a in range(start, start + len(states))}
        self.assertEqual((min(addresses), max(addresses)), (100, 139))      # never M140 (conveyor) / M141 (feeder)

    def test_a_pulse_is_sent_as_one_frame_not_one_write_per_coil(self):
        sim = Sim()
        sim.fire(5, 0, 200)
        sim.run(0.6)
        self.assertEqual(sim.plc.writes, [])                                # no single coil writes at all
        self.assertTrue(all(len(states) == 40 for _, _, states in sim.plc.frames))
        self.assertEqual(len(sim.on_times(5)), 1)
        self.assertEqual(len(sim.off_times(5)), 1)
        self.assertAlmostEqual(sim.off_times(5)[0] - sim.on_times(5)[0], 0.2, delta=0.01)       # pulse length at the valve


class Load(unittest.TestCase):
    def test_eight_fires_per_second_on_two_rois_with_overlapping_pulses(self):
        sim = Sim(latency=0.004)
        events = []
        for k in range(24):                                                  # 8 per second for 3 s, alternating ROI 1 / ROI 2
            relay = (2 + k % 9) if k % 2 == 0 else (22 + k % 9)
            events.append((k * 0.125, lambda r=relay, n=k: sim.fire(r, 300, 200, f"c{n}")))
        sim.run(5.0, events)
        rows = [r for r in sim.rows if r["result"] == ro.SENT]
        self.assertEqual(len(rows), 24)
        errors = [r["start_error_ms"] for r in rows]
        self.assertLess(max(errors), 15.0, errors)
        self.assertEqual(sim.max_overdue, 0)                                 # no pulse ever waited longer than 15 ms past its due time
        self.assertEqual(len(sim.out._queue), 0)
        self.assertEqual(sim.out.dropped_total, 0)
        per_second = [sum(1 for t, _, _ in sim.plc.frames if s <= t - T0 < s + 1) for s in range(5)]
        self.assertLess(max(per_second), 60, per_second)                     # frames per second: bounded (changes + keep-alive), no backlog
        self.assertTrue(all(not v for v in sim.plc.coils.values()))          # everything OFF at the end
        self.assertTrue(all(r["writes_per_s"] is not None for r in rows))

    def test_the_second_upw_fires_at_its_own_due_time_not_after_the_long_delay(self):
        sim = Sim()
        events = [(0.0, lambda: sim.fire(3, 1505, 200, "UPW-1")),           # UPW, short delay (A03)
                  (0.25, lambda: sim.fire(16, 6860, 200, "W450")),          # W450, long delay (A16)
                  (0.5, lambda: sim.fire(3, 1505, 200, "UPW-2"))]           # UPW again
        sim.run(8.0, events)
        upw = sim.on_times(3)
        w450 = sim.on_times(16)
        self.assertEqual((len(upw), len(w450)), (2, 1))
        self.assertAlmostEqual(upw[0], 1.505, delta=0.015)
        self.assertAlmostEqual(upw[1], 0.5 + 1.505, delta=0.015)             # its own due time
        self.assertAlmostEqual(w450[0], 0.25 + 6.860, delta=0.015)
        self.assertLess(upw[1], w450[0])                                     # NOT after the W450
        self.assertEqual([r["id"] for r in sim.rows if r["result"] == ro.SENT], ["UPW-1", "UPW-2", "W450"])

    def test_pulses_are_ordered_by_due_time_whatever_the_order_they_were_asked_for(self):
        sim = Sim()
        sim.fire(7, 900, 100, "late")
        sim.fire(8, 100, 100, "early")
        sim.fire(9, 500, 100, "middle")
        sim.run(1.5)
        self.assertEqual([r["id"] for r in sim.rows], ["early", "middle", "late"])


class Merge(unittest.TestCase):
    def test_two_cashews_on_one_ejector_within_a_pulse_window_are_one_longer_pulse(self):
        sim = Sim()
        sim.fire(5, 100, 200, "first")
        sim.fire(5, 160, 200, "second")
        sim.run(1.0)
        self.assertEqual(len(sim.on_times(5)), 1)                            # one ON ...
        self.assertEqual(len(sim.off_times(5)), 1)                           # ... one OFF, no gap in between
        self.assertAlmostEqual(sim.on_times(5)[0], 0.10, delta=0.015)
        self.assertAlmostEqual(sim.off_times(5)[0], 0.36, delta=0.015)       # 0.16 + 0.2: neither pulse is cut short
        rows = {r["id"]: r for r in sim.rows}
        self.assertEqual({k: v["result"] for k, v in rows.items()}, {"first": ro.SENT, "second": ro.SENT})
        self.assertEqual((rows["first"]["merged"], rows["second"]["merged"]), (0, 1))
        self.assertEqual(sim.out.sent[5], 2)

    def test_three_overlapping_pulses_are_all_reported(self):
        sim = Sim()
        for k, delay in enumerate((100, 150, 220)):
            sim.fire(6, delay, 200, f"p{k}")
        sim.run(1.0)
        self.assertEqual(len(sim.on_times(6)), 1)
        self.assertEqual(sim.out.sent[6], 3)
        self.assertAlmostEqual(sim.off_times(6)[0], 0.42, delta=0.015)


class LinkLoss(unittest.TestCase):
    def test_disconnect_during_an_active_pulse(self):
        sim = Sim()
        events = [(0.0, lambda: sim.fire(7, 100, 400, "active")),            # ON 0.10 - 0.50
                  (0.0, lambda: sim.fire(8, 700, 200, "due-while-down")),
                  (0.25, lambda: setattr(sim.plc, "connected_flag", False)),
                  (1.0, lambda: setattr(sim.plc, "connected_flag", True)),
                  (1.5, lambda: sim.fire(9, 0, 200, "after"))]
        sim.run(2.5, events)
        results = {r["id"]: r["result"] for r in sim.rows}
        self.assertEqual(results, {"active": ro.DROPPED, "due-while-down": ro.DROPPED, "after": ro.SENT})
        self.assertEqual(sim.on_times(8), [])                                # the expired pulse was NOT fired late
        self.assertEqual(len(sim.on_times(7)), 1)                            # it was ON once, never again
        self.assertTrue(sim.off_times(7))                                    # ... and ALL-OFF switched it off after the reconnect
        self.assertFalse(sim.plc.coils.get(106, False))
        first_after = [f for f in sim.plc.frames if f[0] - T0 >= 1.0][0]
        self.assertFalse(any(first_after[2]), "the first frame after the reconnect must be ALL-OFF")
        self.assertAlmostEqual(sim.on_times(9)[0] - 1.5, 0.0, delta=0.015)   # new pulses fire normally again
        self.assertEqual((sim.out.reconnects, sim.out.dropped_total), (1, 2))
        self.assertEqual(sim.out.not_sent[ro.DROPPED], 2)
        self.assertTrue(all(v is False for v in sim.plc.coils.values()))

    def test_a_pulse_asked_for_while_the_link_is_down_is_refused_at_once(self):
        sim = Sim()
        sim.plc.connected_flag = False
        sim.run(0.2)                                                         # the sender notices
        self.assertFalse(sim.out.is_connected())
        self.assertEqual(sim.fire(4, 100), ro.PLC_OFFLINE)

    def test_a_write_error_re_opens_the_link_and_sends_all_off_first(self):
        sim = Sim()
        sim.fire(11, 0, 300, "x")
        events = [(0.1, lambda: setattr(sim.plc, "fail_fc15", True)), (0.4, lambda: setattr(sim.plc, "fail_fc15", False))]
        sim.run(1.5, events)
        self.assertEqual({r["id"]: r["result"] for r in sim.rows}, {"x": ro.DROPPED})
        self.assertTrue(all(v is False for v in sim.plc.coils.values()))
        self.assertGreaterEqual(sim.out.send_errors, 1)
        self.assertEqual(sim.out.reconnects, 1)


class StopAndExit(unittest.TestCase):
    def test_stop_clears_the_image_and_cancels_waiting_pulses(self):
        sim = Sim()
        sim.fire(5, 0, 400, "on")
        sim.fire(6, 2000, 200, "waiting")
        sim.run(0.2)
        self.assertTrue(sim.plc.coils.get(104))
        sim.running[0] = False
        cancelled = sim.out.cancel_pending()
        sim.run(0.4)
        self.assertEqual(cancelled, 2)
        self.assertFalse(sim.plc.coils.get(104))                             # ALL-OFF frame went out
        self.assertEqual(sim.out.not_sent[ro.CANCELLED], 2)
        self.assertEqual(sim.on_times(6), [])

    def test_exit_sends_all_off(self):
        sim = Sim()
        sim.fire(5, 0, 1000, "on")
        sim.run(0.2)
        self.assertTrue(sim.plc.coils.get(104))
        sim.out.stop()
        self.assertFalse(sim.plc.coils.get(104))

    def test_all_relays_off_now(self):
        sim = Sim()
        sim.fire(5, 0, 1000, "on")
        sim.run(0.2)
        self.assertEqual(sim.out.all_ejectors_off(wait_s=0), (0, ""))
        sim.run(0.4)
        self.assertTrue(all(v is False for v in sim.plc.coils.values()))


class Fallback(unittest.TestCase):
    def test_a_plc_that_refuses_fc15_gets_single_coil_writes_of_the_changed_bits(self):
        sim = Sim()
        sim.plc.driver.write_coils = lambda start, states: (setattr(sim.plc.driver.client, "last_except", 1), False)[1]
        sim.fire(5, 0, 200, "x")
        sim.run(0.8)
        self.assertFalse(sim.out._fc15_ok)
        self.assertEqual(len(sim.on_times(5)), 1)
        self.assertEqual({r["result"] for r in sim.rows}, {ro.SENT})


class NeverWaits(unittest.TestCase):
    """Threads and real clocks: a Modbus write that takes 0.3 s while it holds the driver lock."""

    class SlowPLC(ImagePLC):
        def __init__(self):
            super().__init__(sim=None, latency=0.3)
            self.lock = threading.Lock()
            self.driver = SlowDriver(self)

        def _write_relay(self, relay, state):   # like InovanceModbusDriver.write_coil: the whole round trip under the driver lock
            with self.lock:
                time.sleep(self.latency)
                return ImagePLC._write_relay(self, relay, state)

        def is_connected(self):                 # like InovanceModbusDriver.is_connected: takes the same lock a write holds
            with self.lock:
                return True

    def test_fire_returns_at_once_while_a_write_is_in_flight(self):
        plc = self.SlowPLC()
        out = ImageRelayOutput(plc, is_running=lambda: True)
        try:
            end = time.time() + 3.0
            while not out.is_connected() and time.time() < end:
                time.sleep(0.01)
            self.assertTrue(out.is_connected())
            self.assertEqual(out.fire(5, 0, 100), ro.SCHEDULED)              # starts a 0.3 s write that holds the lock
            time.sleep(0.1)
            worst = 0.0
            for k in range(60):
                t = time.perf_counter()
                out.fire(6 + k % 10, 500, 100)
                worst = max(worst, time.perf_counter() - t)
            self.assertLess(worst, 0.02, f"fire() took {worst * 1000:.0f} ms")
        finally:
            out.stop()

    def test_the_old_engine_does_wait_there(self):                           # documents the problem this engine removes
        plc = self.SlowPLC()
        out = RelayOutput(plc, is_running=lambda: True)
        try:
            out.fire(5, 0, 100)
            time.sleep(0.1)                                                  # the engine thread is inside the 0.3 s write now
            t = time.perf_counter()
            out.fire(6, 500, 100)
            self.assertGreater(time.perf_counter() - t, 0.1)
        finally:
            out.stop()

    def test_a_threaded_engine_fires_and_the_ejector_check_pulse_works(self):
        plc = ImagePLC(sim=None, latency=0.0)
        out = ImageRelayOutput(plc, is_running=lambda: False)
        try:
            end = time.time() + 3.0
            while not out.is_connected() and time.time() < end:
                time.sleep(0.01)
            self.assertEqual(out.manual_pulse(12, 60), ro.SCHEDULED)
            end = time.time() + 2.0
            while 12 not in out.last_result and time.time() < end:
                time.sleep(0.005)
            self.assertEqual(out.last_result[12][1], ro.SENT)
            self.assertEqual(out.check_pulse(13, 40), (ro.SENT, ""))
            self.assertFalse(any(plc.coils.values()))
        finally:
            out.stop()


class SlowDriver(ImgDriver):
    def write_coils(self, start, states):
        with self.plc.lock:
            return ImgDriver.write_coils(self, start, states)


class HoldTest(unittest.TestCase):
    """tools/plc_hold_test.py against a fake PLC whose ladder timer resets a coil 120 ms after it was written ON."""

    def test_the_hold_time_is_measured_without_any_refresh(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import plc_hold_test

        class ResettingPLC(ImagePLC):
            def __init__(self):
                super().__init__(sim=None, latency=0.0)
                self.on_at = {}
                self.driver = ResettingDriver(self)

        class ResettingDriver(ImgDriver):
            def write_coils(self, start, states):
                ok = ImgDriver.write_coils(self, start, states)
                for i, state in enumerate(states):
                    self.plc.on_at.setdefault(start + i, time.monotonic()) if state else self.plc.on_at.pop(start + i, None)
                return ok

            def read_coils(self, address, count):
                for a, t in list(self.plc.on_at.items()):          # the ladder timer
                    if time.monotonic() - t >= 0.12:
                        self.plc.coils[a] = False
                return ImgDriver.read_coils(self, address, count)

        plc = ResettingPLC()
        out = ImageRelayOutput(plc, is_running=lambda: False, keepalive_s=1e6)
        try:
            end = time.time() + 3.0
            while not out.is_connected() and time.time() < end:
                time.sleep(0.01)
            held, reads, error = plc_hold_test.measure_hold(out, 5, 1.0)
            self.assertEqual(error, "")
            self.assertTrue(100.0 <= held <= 200.0, held)
            self.assertFalse(any(plc.coils.values()))
        finally:
            out.stop()


if __name__ == "__main__":
    unittest.main()
