"""NeuraControl cloud reporting inside the grader: the controller that owns the worker, the Network page card and the top bar lamp.

Cloud reporting only READS the grader (phase, camera, model, fps) and listens to the cashew log; it never writes to shared_state,
the PLC or the settings, and a failure only changes the lamp. It is OFF until the owner enables it (PLAN.md section 16).
"""
import logging
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path

import app_paths
import ui_theme as ui
from neuracontrol import collector as col
from neuracontrol import configuration as cfg
from neuracontrol import keyfile
from neuracontrol import remote as rc
from neuracontrol import storage as stor
from neuracontrol.cloud_client import CloudClient
from neuracontrol.offline_queue import OfflineQueue
from neuracontrol.worker import Worker, GREEN, YELLOW, RED

log = logging.getLogger("neuracontrol")


def software_version():
    try:
        out = subprocess.run(["git", "-C", str(app_paths.BASE_DIR), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


class CloudController:
    def __init__(self, app, settings_path=None, queue_path=None):
        self.app = app
        self.settings_path = settings_path or cfg.CONFIG_PATH
        self.queue_path = queue_path or (Path(self.settings_path).parent / "neuracontrol_queue.db")
        self.settings = cfg.load(self.settings_path)
        self.version = software_version()
        self.worker = self.queue = self.collector = None
        self.remote = None
        self._countdown = None
        self.last_test = ""
        if self.settings.enabled:
            if self.settings.problems():
                self.settings.enabled = False
            else:
                self._start()

    # ------------------------------------------------------------------ the grader state, read only
    def provider(self):
        app = self.app
        cam = app.camera_thread
        try:
            model_ok = bool(app.processing_thread.cnn_classes)
        except Exception:
            model_ok = False
        try:
            fps = float(cam.fps)
        except Exception:
            fps = None
        try:
            cnn = Path(app._active_cnn_path()).name
        except Exception:
            cnn = ""
        try:
            phase = str(app.shared_state.get_processing_state()["phase"])
        except Exception:
            phase = ""
        return {"running": app.shared_state.phase == "RUNNING", "camera_ok": bool(cam.is_connected), "model_ok": model_ok, "fps": fps,
                "software_version": self.version, "ai_model_version": cnn,
                "metadata": {"remote_control": self.settings.uses_supabase(), "remote_start_enabled": bool(self.settings.remote_start_allowed),
                             "phase": phase, **self._disk_flags()}}

    def _disk_flags(self):
        d = stor.disk(app_paths.BASE_DIR, self._min_free_gb())
        return {"disk_free_gb": d.get("free_gb"), "disk_total_gb": d.get("total_gb"), "disk_min_free_gb": d.get("min_free_gb")} if d else {}

    @staticmethod
    def _min_free_gb():
        try:
            import alarms
            return float(alarms.MIN_FREE_GB)
        except Exception:
            return 20.0

    def _storage_loop(self, stop_event, client):
        """Own thread: count pictures per grade every 10 min and send it (Supabase only)."""
        while not stop_event.is_set():
            try:
                payload = stor.scan(app_paths.BASE_DIR, app_paths.PROGRAM_DIR, self._min_free_gb())
                payload["machine_id"] = self.settings.machine_id
                status, _text = client.storage(payload)
                if status != 200:
                    log.info("[NEURACONTROL] storage report not accepted (%s)", status)
            except Exception:
                log.exception("Storage report failed")
            stop_event.wait(stor.SCAN_EVERY_S)

    # ------------------------------------------------------------------ switch on / off
    def _start(self):
        Path(self.queue_path).parent.mkdir(parents=True, exist_ok=True)
        self.queue = OfflineQueue(self.queue_path)
        self.collector = col.Collector(idle_after_s=self.settings.idle_after_s)
        self.app.processing_thread.cashew_log.listeners.append(self.collector.on_row)
        self.worker = Worker(self.settings, self.collector, self.queue, CloudClient(self.settings), self.provider)
        if self.settings.uses_supabase():
            self.remote = rc.RemoteControl(CloudClient(self.settings), self._remote_command)
            self._storage_stop = threading.Event()
            threading.Thread(target=self._storage_loop, args=(self._storage_stop, CloudClient(self.settings)), daemon=True,
                             name="NeuraControlStorage").start()
        log.info("[NEURACONTROL] reporting started: %s machine %s", self.settings.url, self.settings.machine_id)

    def _stop(self):
        if getattr(self, "_storage_stop", None) is not None:
            self._storage_stop.set()
            self._storage_stop = None
        if self.remote is not None:
            self.remote.stop()
            self.remote = None
        if self.worker is not None:
            self.worker.stop()
        try:
            self.app.processing_thread.cashew_log.listeners.remove(self.collector.on_row)
        except (ValueError, AttributeError):
            pass
        if self.queue is not None:
            self.queue.close()
        self.worker = self.queue = self.collector = None
        log.info("[NEURACONTROL] reporting stopped")

    def save(self, url, machine_id, api_key):
        """Returns "" or the problem. The key is kept when `api_key` is empty (the field shows it masked)."""
        new = cfg.Settings(**{**self.settings.__dict__, "url": url.strip(), "machine_id": machine_id.strip(),
                              "api_key": api_key.strip() or self.settings.api_key})
        problems = new.problems()
        if problems:
            return "; ".join(problems)
        was = self.settings.enabled
        if was:
            self._stop()
        self.settings = new
        cfg.save(self.settings, self.settings_path)
        if was:
            self._start()
        return ""

    def load_key_file(self, path):
        """Key file from the TCM Vision app -> saved settings. Returns "" or the problem. Reporting keeps its on / off state."""
        try:
            new = keyfile.apply(self.settings, path)
        except keyfile.KeyFileError as exc:
            return str(exc)
        was = self.settings.enabled
        if was:
            self._stop()
        self.settings = new
        cfg.save(self.settings, self.settings_path)
        if was:
            self._start()
        return ""

    def set_remote_start(self, allowed):
        """REMOTE START switch (the admin password is asked by the card). Off also cancels a countdown that is running."""
        self.settings.remote_start_allowed = bool(allowed)
        cfg.save(self.settings, self.settings_path)
        if not allowed and self._countdown is not None:
            self._countdown.cancel("REMOTE START was switched off at the machine.")
        log.warning("[NEURACONTROL] remote start %s", "ALLOWED" if allowed else "OFF")

    # ------------------------------------------------------------------ remote Start / Stop (runs on the UI thread)
    def _remote_command(self, cmd, finish):
        """Called in the remote thread: everything else happens on the UI thread."""
        self.app.after(0, lambda: self._remote_on_ui(cmd, finish))

    def _phase(self):
        return str(self.app.shared_state.get_processing_state()["phase"])

    def _start_problem(self):
        app = self.app
        try:
            st = app.shared_state.get_processing_state()
            roi_ok = bool(st["roi1"] and st["roi2"] and st["line_pos"] is not None and st.get("line_pos2") is not None)
        except Exception:
            roi_ok = False
        try:
            ej_busy = bool(app.ejector_check.busy())
        except Exception:
            ej_busy = False
        return rc.start_problem(self._phase(), self.settings.remote_start_allowed, ej_busy, bool(getattr(app, "is_training", False)), roi_ok)

    def _remote_on_ui(self, cmd, finish):
        who = str(cmd.get("requested_by") or "the app")[:80]
        if cmd.get("command") == rc.STOP:
            if self._countdown is not None:
                self._countdown.cancel("Stop arrived from the app.")
            if self._phase() == "RUNNING":
                self.app._on_start_stop(source=f"TCM Vision app ({who})")
            ok = self._phase() != "RUNNING"
            finish(rc.DONE if ok else rc.REFUSED, "Stopped." if ok else "The program did not stop.")
            return
        problem = self._start_problem()
        if problem:
            finish(rc.REFUSED, problem)
            return
        if self._phase() == "RUNNING":
            finish(rc.DONE, "Already running.")
            return
        if self._countdown is not None:
            finish(rc.REFUSED, "A remote start countdown is already running.")
            return

        def go():
            self._countdown = None
            problem = self._start_problem()
            if problem:
                finish(rc.REFUSED, problem)
                return
            if self._phase() != "RUNNING":
                self.app._on_start_stop(source=f"TCM Vision app ({who})")
            ok = self._phase() == "RUNNING"
            finish(rc.DONE if ok else rc.REFUSED, f"Started after the {rc.COUNTDOWN_S} s countdown." if ok else "The program did not start.")

        def cancelled(reason):
            self._countdown = None
            finish(rc.CANCELLED, reason)

        self._countdown = StartCountdown(self.app, who, rc.COUNTDOWN_S, go, cancelled)

    def target(self):
        """Where the reports go, for the card."""
        if not self.settings.url:
            return "not set"
        return ("TCM Vision (Supabase, direct)" if self.settings.uses_supabase() else "website") + "  " + self.settings.url

    def set_enabled(self, enabled):
        if enabled == self.settings.enabled:
            return ""
        if enabled:
            problems = self.settings.problems()
            if problems:
                return "; ".join(problems)
            self.settings.enabled = True
            cfg.save(self.settings, self.settings_path)
            self._start()
        else:
            self._stop()
            self.settings.enabled = False
            cfg.save(self.settings, self.settings_path)
        return ""

    def test_connection(self, done):
        """One heartbeat in a thread; done(text, ok) is called in the UI thread."""
        settings = self.settings
        problems = settings.problems()
        if problems:
            done("; ".join(problems), False)
            return

        def run():
            status, text = CloudClient(settings).heartbeat({
                "machine_id": settings.machine_id, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "operating_status": "stopped", "software_version": self.version, "ai_model_version": "", "fps": None})
            ok = status is not None and 200 <= status < 300
            msg = "Connected: the server accepted the key." if ok else (
                "The server refused the key or machine ID." if status in (401, 403) else (f"Server answered {status}." if status else f"No connection: {text}"))
            try:
                self.app.after(0, lambda: done(msg, ok))
            except Exception:
                pass
        threading.Thread(target=run, daemon=True, name="NeuraControlTest").start()

    def stop(self):
        if self.worker is not None:
            self._stop()

    # ------------------------------------------------------------------ for the UI
    def lamp(self):
        """(text, colour) for the top bar pill."""
        if self.worker is None:
            return "OFF", ui.MUTED
        st = self.worker.status()
        return {GREEN: ("ONLINE", ui.GOOD), YELLOW: ("SYNCING", ui.WARN), RED: ("FAILED", ui.BAD)}.get(st["state"], ("OFF", ui.MUTED))


class StartCountdown:
    """Full-width warning at the machine before a remote START: big countdown, a beep each second, CANCEL (no password)."""

    def __init__(self, app, who, seconds, on_start, on_cancel):
        self.app, self.left, self.on_start, self.on_cancel, self._done = app, int(seconds), on_start, on_cancel, False
        F = ui.FONT
        self.win = tk.Toplevel(app, bg=ui.BAD)
        self.win.title("REMOTE START")
        self.win.attributes("-topmost", True)
        self.win.protocol("WM_DELETE_WINDOW", lambda: self.cancel("Cancelled at the machine."))
        w, h = 760, 380
        x = app.winfo_rootx() + max(0, (app.winfo_width() - w) // 2)
        y = app.winfo_rooty() + max(0, (app.winfo_height() - h) // 3)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        tk.Label(self.win, text="REMOTE START FROM THE APP", font=(F, ui.F_HEAD, "bold"), fg="white", bg=ui.BAD).pack(pady=(26, 4))
        tk.Label(self.win, text=f"requested by {who}.  Keep clear of the nozzles: the ejectors will fire.",
                 font=(F, ui.F_BODY), fg="white", bg=ui.BAD).pack()
        self.count = tk.Label(self.win, text=str(self.left), font=(F, -110, "bold"), fg="white", bg=ui.BAD)
        self.count.pack(pady=4)
        btn = tk.Button(self.win, text="CANCEL", font=(F, ui.F_HEAD, "bold"), fg=ui.BAD, bg="white", activebackground="#FFE5E5",
                        relief="flat", padx=60, pady=12, cursor="hand2", command=lambda: self.cancel("Cancelled at the machine."))
        btn.pack(pady=(0, 20))
        self.win.lift()
        btn.focus_set()
        log.warning("[NEURACONTROL] remote START countdown (%d s) requested by %s", self.left, who)
        self._tick()

    def _tick(self):
        if self._done:
            return
        if self.left <= 0:
            self._done = True
            self._close()
            self.on_start()
            return
        self.count.config(text=str(self.left))
        try:
            self.app.bell()
        except Exception:
            pass
        self.left -= 1
        self.app.after(1000, self._tick)

    def cancel(self, reason):
        if self._done:
            return
        self._done = True
        self._close()
        log.warning("[NEURACONTROL] remote START cancelled: %s", reason)
        self.on_cancel(reason)

    def _close(self):
        try:
            self.win.destroy()
        except Exception:
            pass


def build_card(app, parent, net_card, net_field):
    """The NEURACONTROL card of the Network page."""
    F, ctl = ui.FONT, app.cloud
    body = net_card("NEURACONTROL", "cloud reports: counts every 60 s, heartbeat every 20 s. Off until enabled. Grading is never affected.")
    fields = tk.Frame(body, bg=ui.PANEL)
    fields.pack(fill=tk.X)
    app.nc_url_var = tk.StringVar(value=ctl.settings.url)
    app.nc_machine_var = tk.StringVar(value=ctl.settings.machine_id)
    app.nc_key_var = tk.StringVar(value="")
    net_field(fields, 0, 0, "Server address (https://...)", app.nc_url_var, 34)
    net_field(fields, 1, 0, "Machine ID", app.nc_machine_var, 24)
    net_field(fields, 2, 0, "API key (kept hidden)", app.nc_key_var, 34)
    for child in fields.winfo_children():
        if isinstance(child, tk.Entry) and child.cget("textvariable") == str(app.nc_key_var):
            child.config(show="*")
    app.nc_key_hint = tk.Label(fields, text="", font=(F, -11), fg=ui.MUTED, bg=ui.PANEL)
    app.nc_key_hint.grid(row=2, column=2, sticky="w")
    app.nc_status = tk.Label(body, text="", font=(F, ui.F_BODY, "bold"), fg=ui.MUTED, bg=ui.PANEL, anchor="w", justify="left", wraplength=900)
    app.nc_status.pack(fill=tk.X, pady=(8, 0))
    app.nc_detail = tk.Label(body, text="", font=(F, ui.F_SMALL), fg=ui.MUTED, bg=ui.PANEL, anchor="w", justify="left")
    app.nc_detail.pack(fill=tk.X)
    row = tk.Frame(body, bg=ui.PANEL)
    row.pack(fill=tk.X, pady=(12, 0))

    def say(text, colour=ui.MUTED):
        app.nc_status.config(text=text, fg=colour)

    def save():
        if not app._ask_admin_password("Save NeuraControl settings"):
            return
        problem = ctl.save(app.nc_url_var.get(), app.nc_machine_var.get(), app.nc_key_var.get())
        app.nc_key_var.set("")
        say(problem or "Saved.", ui.BAD if problem else ui.GOOD)

    def test():
        say("Testing ...", ui.WARN)
        typed = (app.nc_url_var.get().strip(), app.nc_machine_var.get().strip(), app.nc_key_var.get().strip())
        if typed[2] or typed[0] != ctl.settings.url or typed[1] != ctl.settings.machine_id:
            say("Save the new values first (the test uses the saved settings).", ui.WARN)
            return
        ctl.test_connection(lambda text, ok: say(text, ui.GOOD if ok else ui.BAD))

    def load_file():
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=app, title="Machine key file from the TCM Vision app",
                                          filetypes=[("Key file", "*.json"), ("All files", "*")], initialdir=str(Path.home()))
        if not path:
            return
        if not app._ask_admin_password("Load NeuraControl key file"):
            return
        problem = ctl.load_key_file(path)
        app.nc_url_var.set(ctl.settings.url)
        app.nc_machine_var.set(ctl.settings.machine_id)
        app.nc_key_var.set("")
        say(problem or "Key file loaded and saved. Press TEST CONNECTION, then ENABLE.", ui.BAD if problem else ui.GOOD)

    def toggle():
        if not app._ask_admin_password("NeuraControl reporting"):
            return
        problem = ctl.set_enabled(not ctl.settings.enabled)
        say(problem or ("Reporting ENABLED." if ctl.settings.enabled else "Reporting DISABLED."), ui.BAD if problem else ui.GOOD)

    ui.FlatButton(row, "LOAD KEY FILE", load_file, kind="primary", height=38, width=170).pack(side=tk.LEFT, padx=(0, 10))
    ui.FlatButton(row, "SAVE", save, kind="primary", height=38, width=120).pack(side=tk.LEFT)
    ui.FlatButton(row, "TEST CONNECTION", test, height=38, width=190).pack(side=tk.LEFT, padx=10)
    app.nc_toggle = ui.FlatButton(row, "ENABLE", toggle, kind="outline", height=38, width=140)
    app.nc_toggle.pack(side=tk.LEFT)

    def remote_toggle():
        turning_on = not ctl.settings.remote_start_allowed
        if turning_on and not ctl.settings.uses_supabase():
            say("Remote start needs the TCM Vision key file (LOAD KEY FILE).", ui.BAD)
            return
        if not app._ask_admin_password("Remote START from the app " + ("ON" if turning_on else "OFF")):
            return
        ctl.set_remote_start(turning_on)
        say("REMOTE START is ON: the app can start the machine after a 10 s countdown here (CANCEL stops it)." if turning_on
            else "REMOTE START is OFF: the app can only STOP the machine.", ui.WARN if turning_on else ui.GOOD)

    app.nc_remote = ui.FlatButton(row, "REMOTE START: OFF", remote_toggle, kind="danger", height=38, width=220)
    app.nc_remote.pack(side=tk.LEFT, padx=10)


def refresh_card(app):
    """Called with the other status refreshes: the card's lamp text and counters."""
    ctl = app.cloud
    if not hasattr(app, "nc_status"):
        return
    app.nc_toggle.set_text("DISABLE" if ctl.settings.enabled else "ENABLE")
    if hasattr(app, "nc_remote"):
        app.nc_remote.set_text("REMOTE START: ON" if ctl.settings.remote_start_allowed else "REMOTE START: OFF")
    app.nc_key_hint.config(text=("saved key: " + ctl.settings.masked_key()) if ctl.settings.api_key else "no key saved")
    if ctl.worker is None:
        app.nc_detail.config(text=f"Reporting is OFF. Nothing is sent.   target {ctl.target()}")
        return
    st = ctl.worker.status()
    fmt = lambda t: "never" if not t else time.strftime("%H:%M:%S", time.localtime(t))
    app.nc_detail.config(text=f"last upload {fmt(st['last_upload'])}   last heartbeat {fmt(st['last_heartbeat'])}   waiting records {st['pending']}"
                              f"   set aside {st['rejected']}\ntarget {ctl.target()}" + remote_line(ctl) + (f"\n{st['error']}" if st["error"] else ""),
                         fg=ui.BAD if st["error"] else ui.MUTED)


def remote_line(ctl):
    """Card text about remote Start / Stop."""
    if ctl.remote is None:
        return ""
    text = "   app control: STOP always, START " + ("ON (10 s countdown)" if ctl.settings.remote_start_allowed else "OFF")
    last = ctl.remote.last_command
    if last:
        text += f"   last: {last[0].upper()} {last[1]} {time.strftime('%H:%M:%S', time.localtime(last[3]))}"
    return text
