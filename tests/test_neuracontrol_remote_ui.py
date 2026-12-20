"""Remote Start / Stop on the grader's UI side, with a real Tk window and a fake grader (no camera, no PLC). Skipped without a display."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import tkinter as tk
    _probe = tk.Tk()               # only to see whether a display exists; closed at once so other Tk tests are not disturbed
    _probe.destroy()
    HAVE_TK = True
except Exception:                      # no tkinter or no display
    HAVE_TK = False

if HAVE_TK:
    import neuracontrol_ui as ncui
    from neuracontrol import configuration as cfg
    from neuracontrol import remote as rc


class FakeState:
    def __init__(self):
        self.phase = "READY"
        self.roi = True

    def get_processing_state(self):
        return {"phase": self.phase, "roi1": self.roi, "roi2": self.roi, "line_pos": 1, "line_pos2": 1}


class FakeEjector:
    def busy(self):
        return False


@unittest.skipIf(not HAVE_TK, "needs tkinter and a display")
class RemoteUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._root = tk.Tk()
        cls._root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls._root.destroy()

    def setUp(self):
        self.app = self._root
        self.app.shared_state = FakeState()
        self.app.ejector_check = FakeEjector()
        self.app.is_training = False
        self.presses = []

        def press(source="code"):
            self.presses.append(source)
            st = self.app.shared_state
            st.phase = "READY" if st.phase == "RUNNING" else "RUNNING"
        self.app._on_start_stop = press
        self.ctl = ncui.CloudController.__new__(ncui.CloudController)
        self.ctl.app, self.ctl._countdown, self.ctl.remote = self.app, None, None
        self.ctl.settings = cfg.Settings(remote_start_allowed=True)
        self.results = []

    def run_ui(self, ms):
        end = self.app.tk.call("clock", "milliseconds") + ms
        while self.app.tk.call("clock", "milliseconds") < end:
            self.app.update()

    def finish(self, status, message=""):
        self.results.append((status, message))

    def test_stop_always_works(self):
        self.ctl.settings.remote_start_allowed = False
        self.app.shared_state.phase = "RUNNING"
        self.ctl._remote_on_ui({"command": "stop", "requested_by": "a@b"}, self.finish)
        self.assertEqual(self.app.shared_state.phase, "READY")
        self.assertEqual(self.results, [(rc.DONE, "Stopped.")])
        self.assertIn("TCM Vision app (a@b)", self.presses[0])

    def test_start_refused_when_switch_off(self):
        self.ctl.settings.remote_start_allowed = False
        self.ctl._remote_on_ui({"command": "start"}, self.finish)
        self.assertEqual(self.results[0][0], rc.REFUSED)
        self.assertEqual(self.presses, [])

    def test_start_refused_when_vision_setup_incomplete(self):
        self.app.shared_state.roi = False
        self.ctl._remote_on_ui({"command": "start"}, self.finish)
        self.assertEqual(self.results[0][0], rc.REFUSED)

    def test_start_runs_only_after_countdown(self):
        rc_countdown = rc.COUNTDOWN_S
        rc.COUNTDOWN_S = 2
        try:
            self.ctl._remote_on_ui({"command": "start", "requested_by": "a@b"}, self.finish)
            self.assertIsNotNone(self.ctl._countdown)
            self.run_ui(1000)
            self.assertEqual(self.presses, [])              # still counting
            self.run_ui(2500)
        finally:
            rc.COUNTDOWN_S = rc_countdown
        self.assertEqual(self.app.shared_state.phase, "RUNNING")
        self.assertEqual(self.results[0][0], rc.DONE)
        self.assertIsNone(self.ctl._countdown)

    def test_cancel_at_machine(self):
        self.ctl._remote_on_ui({"command": "start"}, self.finish)
        self.ctl._countdown.cancel("Cancelled at the machine.")
        self.run_ui(200)
        self.assertEqual(self.presses, [])
        self.assertEqual(self.results, [(rc.CANCELLED, "Cancelled at the machine.")])

    def test_stop_during_countdown_cancels_start(self):
        self.ctl._remote_on_ui({"command": "start"}, self.finish)
        self.ctl._remote_on_ui({"command": "stop"}, self.finish)
        self.run_ui(200)
        self.assertEqual(self.presses, [])
        self.assertEqual([r[0] for r in self.results], [rc.CANCELLED, rc.DONE])

    def test_switch_off_cancels_countdown(self):
        self.ctl.settings_path = self._tmpfile()
        self.ctl._remote_on_ui({"command": "start"}, self.finish)
        self.ctl.set_remote_start(False)
        self.run_ui(200)
        self.assertEqual(self.presses, [])
        self.assertEqual(self.results[0][0], rc.CANCELLED)

    def _tmpfile(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        return os.path.join(self._tmp.name, "nc.json")


if __name__ == "__main__":
    unittest.main()
