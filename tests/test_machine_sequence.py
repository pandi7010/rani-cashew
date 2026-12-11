import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import machine_sequence as ms


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def make(mode=ms.AUTO):
    clock = Clock()
    io = ms.FakeMachineIO(run_s=1.0, stop_s=0.5, clock=clock)
    return ms.Machine(io, mode=mode), io, clock


def run(m, clock, seconds, step=0.1):
    end = clock.t + seconds
    while clock.t < end:
        clock.t += step
        m.tick()


class MachineSequenceTest(unittest.TestCase):
    def test_auto_start_one_by_one_by_signal_not_by_fixed_delay(self):
        m, io, clock = make()
        m.grading_started()
        m.tick()
        self.assertEqual([w for w in io.writes], [("Motor 1", True)])        # only the first one at once
        run(m, clock, 0.5)
        self.assertEqual(len(io.writes), 1)                                  # Motor 1 is not running yet: Motor 2 waits
        run(m, clock, 0.7)
        self.assertEqual(io.writes[1], ("Motor 2", True))
        run(m, clock, 6)
        self.assertEqual([w[0] for w in io.writes], list(ms.DEVICES))
        self.assertTrue(all(s == ms.ON for s in m.state.values()))
        self.assertIsNone(m.sequence)

    def test_fault_in_the_middle_stops_the_sequence_later_devices_stay_off_earlier_stay_on(self):
        m, io, clock = make()
        io.faults["Feeder 1"] = "overload"
        m.grading_started()
        run(m, clock, 10)
        self.assertEqual(m.state["Feeder 1"], ms.ERROR)
        self.assertEqual(m.state["Feeder 2"], ms.OFF)
        self.assertEqual(m.state["Feeder 3"], ms.OFF)
        self.assertNotIn(("Feeder 3", True), io.writes)
        self.assertEqual([m.state["Motor 1"], m.state["Motor 2"]], [ms.ON, ms.ON])
        self.assertIn("Feeder 1", m.status)
        self.assertIn("overload", m.status)
        self.assertIsNone(m.sequence)

    def test_stop_goes_in_reverse_order(self):
        m, io, clock = make()
        m.grading_started()
        run(m, clock, 10)
        io.writes.clear()
        m.grading_stopped()
        run(m, clock, 10)
        self.assertEqual([w for w in io.writes], [(d, False) for d in reversed(ms.DEVICES)])
        self.assertTrue(all(s == ms.OFF for s in m.state.values()))

    def test_stop_while_starting_only_switches_off_what_was_started(self):
        m, io, clock = make()
        m.grading_started()
        run(m, clock, 1.5)
        io.writes.clear()
        m.grading_stopped()
        run(m, clock, 10)
        self.assertTrue(all(not on for _, on in io.writes))
        self.assertTrue(all(s == ms.OFF for s in m.state.values()))
        self.assertNotIn(("Feeder 3", False), io.writes)

    def test_all_switch_off_at_once_after_a_fault(self):
        m, io, clock = make()
        io.faults["Feeder 2"] = "no signal"
        m.grading_started()
        run(m, clock, 10)
        io.writes.clear()
        m.all_off()
        self.assertEqual(sorted(w[0] for w in io.writes), sorted(ms.DEVICES))
        self.assertIsNone(m.sequence)
        io.faults["Feeder 2"] = ""
        run(m, clock, 2)
        self.assertTrue(all(s == ms.OFF for s in m.state.values()))

    def test_manual_mode_switches_each_device_alone_and_start_stop_does_nothing(self):
        m, io, clock = make(ms.MANUAL)
        m.grading_started()
        m.grading_stopped()
        m.tick()
        self.assertEqual(io.writes, [])
        self.assertTrue(m.manual_switch("Feeder 3", True))                   # any device, any order
        run(m, clock, 2)
        self.assertEqual(m.state["Feeder 3"], ms.ON)
        self.assertEqual(m.state["Motor 1"], ms.OFF)
        self.assertTrue(m.manual_switch("Feeder 3", False))
        run(m, clock, 2)
        self.assertEqual(m.state["Feeder 3"], ms.OFF)

    def test_manual_switch_refused_in_auto_and_mode_locked_during_sequence(self):
        m, io, clock = make(ms.AUTO)
        self.assertFalse(m.manual_switch("Motor 1", True))
        m.grading_started()
        self.assertFalse(m.set_mode(ms.MANUAL))
        run(m, clock, 10)
        self.assertTrue(m.set_mode(ms.MANUAL))

    def test_device_error_while_running_is_shown_and_nothing_else_changes(self):
        m, io, clock = make()
        m.grading_started()
        run(m, clock, 10)
        io.faults["Motor 2"] = "motor trip"
        run(m, clock, 1)
        self.assertEqual(m.state["Motor 2"], ms.ERROR)
        self.assertEqual(m.message["Motor 2"], "motor trip")
        self.assertEqual(m.state["Feeder 3"], ms.ON)

    def test_io_that_raises_does_not_crash(self):
        class Broken(ms.FakeMachineIO):
            def read(self, device):
                raise OSError("link down")
        m = ms.Machine(Broken(), mode=ms.AUTO)
        m.grading_started()
        m.tick()
        m.tick()
        self.assertEqual(m.state["Motor 1"], ms.ERROR)
        self.assertIn("link down", m.message["Motor 1"])


if __name__ == "__main__":
    unittest.main()
