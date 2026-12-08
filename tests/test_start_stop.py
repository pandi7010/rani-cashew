import logging
import os
import tkinter as tk
import types
import unittest

import app_paths
import cashew_cnn_grader as g
import ui_theme as ui


class LogsStayOutOfTheRealFolder(unittest.TestCase):
    def test_test_run_logs_to_a_temporary_folder(self):
        real = app_paths.BASE_DIR / "logs"
        self.assertNotEqual(app_paths.LOGS_DIR, real)
        for handler in logging.getLogger().handlers:
            if isinstance(handler, logging.FileHandler):
                self.assertFalse(handler.baseFilename.startswith(str(real) + os.sep), handler.baseFilename)


class HoldToStop(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.root.withdraw()
        self.running, self.calls = False, []
        self.button = ui.EngineButton(self.root, "#ffffff", command=self.calls.append, needs_hold=lambda: self.running)
        self.button.HOLD_MS = 200
        self.event = types.SimpleNamespace(x_root=10, y_root=20)

    def tearDown(self):
        self.root.destroy()

    def wait(self, ms):
        done = tk.BooleanVar(self.root, False)
        self.root.after(ms, done.set, True)
        self.root.wait_variable(done)

    def test_click_starts(self):
        self.button._click(self.event)
        self.button._click(self.event)          # double click: still only one START
        self.button._let_go(self.event)
        self.wait(300)
        self.assertEqual(self.calls, ["mouse click at (10, 20)"])

    def test_a_click_does_not_stop(self):
        self.running = True
        self.button._click(self.event)
        self.wait(50)
        self.button._let_go(self.event)
        self.wait(300)
        self.assertEqual(self.calls, [])

    def test_leaving_the_button_cancels(self):
        self.running = True
        self.button._click(self.event)
        self.button._set_hover(False)
        self.wait(300)
        self.assertEqual(self.calls, [])

    def test_holding_stops_once(self):
        self.running = True
        self.button._click(self.event)
        self.wait(300)
        self.button._let_go(self.event)
        self.assertEqual(self.calls, ["mouse held 0.2 s at (10, 20)"])

    def test_no_keyboard(self):
        self.assertEqual(str(tk.Label.cget(self.button, "takefocus")), "0")
        for key in ("<space>", "<Return>", "<KeyPress>", "<KP_Enter>"):
            self.assertFalse(self.button.bind(key), key)


class DrawIsBlockedWhileRunning(unittest.TestCase):
    def test_phase_stays_running(self):
        state = types.SimpleNamespace(phase="RUNNING", lock=__import__("threading").Lock())
        app = types.SimpleNamespace(shared_state=state)
        asked, original = [], g.messagebox.showwarning
        g.messagebox.showwarning = lambda *a, **k: asked.append(a)
        try:
            for phase in ("ROI1_START", "ROI2_START", "LINE_SET_MODE"):
                g.App._set_phase(app, phase)
        finally:
            g.messagebox.showwarning = original
        self.assertEqual(state.phase, "RUNNING")
        self.assertEqual(len(asked), 3)


if __name__ == "__main__":
    unittest.main()
