"""MACHINE card on the Home page: MANUAL / AUTO, 2 motors + 3 feeders on the REAL PLC (machine_outputs.py).

It only WATCHES the grading state (`shared_state.phase`): in AUTO, START sends SYSTEM ON to the PLC (Motor 1, Motor 2 after 10 s, then the feeders) and STOP switches
them OFF in reverse order (Feeder 3 first, Motor 1 last). In MANUAL each device has its own ON / OFF latch button. It never changes the grading.
It works only while MACHINE OUTPUTS is switched ON (PLC diagnostics page): until then the coils are ejectors and nothing is written.
Opens in MANUAL with nothing switched; a program that opens RUNNING never happens, so nothing starts by itself.
"""
import json
import logging
import tkinter as tk

import app_paths
import machine_outputs as mo
import machine_sequence as ms
import ui_theme as ui

log = logging.getLogger("machine")
MODE_PATH = app_paths.BASE_DIR / "machine_mode.json"
POLL_MS = 300


def load_mode(path=MODE_PATH):
    try:
        mode = json.loads(path.read_text()).get("mode")
        return mode if mode in (ms.MANUAL, ms.AUTO) else ms.MANUAL
    except (OSError, ValueError, AttributeError):
        return ms.MANUAL


def save_mode(mode, path=MODE_PATH):
    try:
        path.write_text(json.dumps({"mode": mode}))
    except OSError:
        log.warning("Could not save the machine mode")


class MachineCard(tk.Frame):
    def __init__(self, parent, app, outputs=None, mode_path=MODE_PATH):
        super().__init__(parent, bg=ui.PANEL, highlightthickness=1, highlightbackground=ui.BORDER)
        self.app, self.mode_path = app, mode_path
        self.mo = outputs or app.machine_outputs
        self.mode = load_mode(mode_path)
        self.note = ""
        self._was_running = app.shared_state.phase == "RUNNING"
        F = ui.FONT
        head = tk.Frame(self, bg=ui.PANEL)
        head.pack(fill=tk.X, padx=14, pady=(10, 4))
        tk.Label(head, text="MACHINE", font=(F, ui.F_SMALL, "bold"), fg=ui.MUTED, bg=ui.PANEL).pack(side=tk.LEFT)
        self.lbl_link = tk.Label(head, text="", font=(F, -11, "bold"), bg=ui.PANEL)
        self.lbl_link.pack(side=tk.LEFT, padx=12)
        self.btn_auto = ui.FlatButton(head, "AUTO", command=lambda: self._set_mode(ms.AUTO), height=28, width=84)
        self.btn_auto.pack(side=tk.RIGHT)
        self.btn_manual = ui.FlatButton(head, "MANUAL", command=lambda: self._set_mode(ms.MANUAL), height=28, width=96)
        self.btn_manual.pack(side=tk.RIGHT, padx=(0, 6))

        self.rows = {}
        grid = tk.Frame(self, bg=ui.PANEL)
        grid.pack(fill=tk.X, padx=14)
        for i, name in enumerate(mo.DEVICES):
            lamp = tk.Label(grid, text="●", font=(F, -14), fg=ui.BORDER, bg=ui.PANEL)
            lamp.grid(row=i, column=0, padx=(0, 6), pady=2)
            tk.Label(grid, text=f"{i + 1}. {name}", font=(F, -13, "bold"), fg=ui.TEXT, bg=ui.PANEL, anchor="w", width=11).grid(row=i, column=1, sticky="w")
            state = tk.Label(grid, text="OFF", font=(F, -12), fg=ui.MUTED, bg=ui.PANEL, anchor="w", width=9)
            state.grid(row=i, column=2, sticky="w")
            btn = ui.FlatButton(grid, "ON", command=lambda n=name: self._toggle(n), height=26, width=70)
            btn.grid(row=i, column=3, padx=6)
            self.rows[name] = {"lamp": lamp, "state": state, "btn": btn}

        foot = tk.Frame(self, bg=ui.PANEL)
        foot.pack(fill=tk.X, padx=14, pady=(6, 10))
        self.lbl_status = tk.Label(foot, text="", font=(F, -12, "bold"), fg=ui.MUTED, bg=ui.PANEL, anchor="w", justify="left", wraplength=420)
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ui.FlatButton(foot, "ALL SWITCH OFF", command=self._all_off, kind="danger", height=30, width=140).pack(side=tk.RIGHT)
        self._refresh()
        self.after(POLL_MS, self._poll)

    # ------------------------------------------------------------------ actions
    def _set_mode(self, mode):
        running, _ = self.mo.sequence_status()
        if running:
            self.note = "Mode can not be changed while the start sequence is running."
        else:
            self.mode, self.note = mode, ""
            save_mode(mode, self.mode_path)
            log.info("[MACHINE] mode %s", mode)
        self._refresh()

    def _toggle(self, name):
        if self.mode != ms.MANUAL:
            return
        self.note = self.mo.switch(name, not self.mo.on[name]) or ""
        self._refresh()

    def _all_off(self):
        self.note = self.mo.system_off() or "ALL SWITCHED OFF."
        self._refresh()

    # ------------------------------------------------------------------ cycle
    def _poll(self):
        try:
            running = self.app.shared_state.phase == "RUNNING"
            if running != self._was_running:                  # START / STOP of the grading changed: follow it, never lead it
                self._was_running = running
                if self.mode == ms.AUTO:
                    self._auto(running)
            self._refresh()
        except Exception:
            log.exception("[MACHINE] card cycle failed")
        self.after(POLL_MS, self._poll)

    def _auto(self, start):
        """AUTO: START sends SYSTEM ON to the PLC, STOP switches them OFF in reverse order."""
        if not self.mo.enabled:
            self.note = "AUTO did nothing: MACHINE OUTPUTS is OFF (switch it ON on the PLC diagnostics page)."
            return
        reason = self.mo.system_on() if start else self.mo.system_stop()
        self.note = ("Could not start the machine: " + reason) if (reason and start) else ("Could not switch OFF: " + reason if reason else "")
        log.info("[MACHINE] AUTO %s %s", "SYSTEM ON" if start else "SYSTEM OFF", reason)

    def _refresh(self):
        m, enabled, online = self.mo, self.mo.enabled, self.mo.is_connected()
        for name, row in self.rows.items():
            on = m.on[name]
            row["lamp"].config(fg=ui.GOOD if on else ui.BORDER)
            row["state"].config(text="ON" if on else "OFF", fg=ui.GOOD if on else ui.MUTED)
            row["btn"].set_text("OFF" if on else "ON")
            row["btn"].set_enabled(self.mode == ms.MANUAL and enabled and online)
        if not enabled:
            self.lbl_link.config(text="MACHINE OUTPUTS OFF: nothing is written (PLC diagnostics page)", fg=ui.WARN)
        else:
            self.lbl_link.config(text="REAL PLC" if online else "PLC OFFLINE", fg=ui.GOOD if online else ui.BAD)
        self.btn_auto.set_kind("primary" if self.mode == ms.AUTO else "outline")
        self.btn_manual.set_kind("primary" if self.mode == ms.MANUAL else "outline")
        mode_note = ("AUTO: START switches the motors ON, then the feeders one by one; STOP switches them OFF in reverse order." if self.mode == ms.AUTO
                     else "MANUAL: switch each device with its button; START / STOP does not touch them.")
        seq_running, seq = m.sequence_status()
        status = seq if seq_running else self.note
        self.lbl_status.config(text=f"{mode_note}\n{status}", fg=ui.WARN if seq_running else (ui.BAD if "Could not" in status else ui.MUTED))
