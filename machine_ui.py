"""MACHINE card on the Home page: MANUAL / AUTO, 2 motors + 3 feeders (machine_sequence.py, PLAN section 15).

It only WATCHES the grading state (`shared_state.phase`): when START / STOP changes it, the AUTO sequence follows. It never changes the
grading and nothing here writes to the PLC: today the devices are a SIMULATION (`FakeMachineIO`). Opens in MANUAL with everything OFF.
"""
import json
import logging
import tkinter as tk

import app_paths
import machine_sequence as ms
import ui_theme as ui

log = logging.getLogger("machine")
MODE_PATH = app_paths.BASE_DIR / "machine_mode.json"
POLL_MS = 200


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
    def __init__(self, parent, app, io=None, machine=None, mode_path=MODE_PATH):
        super().__init__(parent, bg=ui.PANEL, highlightthickness=1, highlightbackground=ui.BORDER)
        self.app, self.mode_path = app, mode_path
        self.io = io or ms.FakeMachineIO()
        self.machine = machine or ms.Machine(self.io, mode=load_mode(mode_path))
        self._was_running = app.shared_state.phase == "RUNNING"      # a program that opens RUNNING never happens; nothing starts by itself
        F = ui.FONT
        head = tk.Frame(self, bg=ui.PANEL)
        head.pack(fill=tk.X, padx=14, pady=(10, 4))
        tk.Label(head, text="MACHINE", font=(F, ui.F_SMALL, "bold"), fg=ui.MUTED, bg=ui.PANEL).pack(side=tk.LEFT)
        tk.Label(head, text="SIMULATED: not connected to the PLC yet", font=(F, -11), fg=ui.WARN, bg=ui.PANEL).pack(side=tk.LEFT, padx=12)
        self.btn_auto = ui.FlatButton(head, "AUTO", command=lambda: self._set_mode(ms.AUTO), height=28, width=84)
        self.btn_auto.pack(side=tk.RIGHT)
        self.btn_manual = ui.FlatButton(head, "MANUAL", command=lambda: self._set_mode(ms.MANUAL), height=28, width=96)
        self.btn_manual.pack(side=tk.RIGHT, padx=(0, 6))

        self.rows = {}
        grid = tk.Frame(self, bg=ui.PANEL)
        grid.pack(fill=tk.X, padx=14)
        for i, name in enumerate(self.machine.order):
            lamp = tk.Label(grid, text="●", font=(F, -14), fg=ui.BORDER, bg=ui.PANEL)
            lamp.grid(row=i, column=0, padx=(0, 6), pady=2)
            tk.Label(grid, text=f"{i + 1}. {name}", font=(F, -13, "bold"), fg=ui.TEXT, bg=ui.PANEL, anchor="w", width=11).grid(row=i, column=1, sticky="w")
            state = tk.Label(grid, text="OFF", font=(F, -12), fg=ui.MUTED, bg=ui.PANEL, anchor="w", width=9)
            state.grid(row=i, column=2, sticky="w")
            btn = ui.FlatButton(grid, "ON", command=lambda n=name: self._toggle(n), height=26, width=70)
            btn.grid(row=i, column=3, padx=6)
            fault = tk.BooleanVar(value=False)
            chk = tk.Checkbutton(grid, text="sim. fault", variable=fault, command=lambda n=name, v=fault: self._sim_fault(n, v), font=(F, -11),
                                 fg=ui.MUTED, bg=ui.PANEL, selectcolor=ui.FIELD, activebackground=ui.PANEL, activeforeground=ui.TEXT, bd=0, highlightthickness=0)
            chk.grid(row=i, column=4, sticky="w")
            err = tk.Label(grid, text="", font=(F, -11), fg=ui.BAD, bg=ui.PANEL, anchor="w")
            err.grid(row=i, column=5, sticky="w", padx=6)
            self.rows[name] = {"lamp": lamp, "state": state, "btn": btn, "err": err}

        foot = tk.Frame(self, bg=ui.PANEL)
        foot.pack(fill=tk.X, padx=14, pady=(6, 10))
        self.lbl_status = tk.Label(foot, text="", font=(F, -12, "bold"), fg=ui.MUTED, bg=ui.PANEL, anchor="w", justify="left", wraplength=420)
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ui.FlatButton(foot, "ALL SWITCH OFF", command=self._all_off, kind="danger", height=30, width=140).pack(side=tk.RIGHT)
        self._refresh()
        self.after(POLL_MS, self._poll)

    # ------------------------------------------------------------------ actions
    def _set_mode(self, mode):
        if self.machine.set_mode(mode):
            save_mode(mode, self.mode_path)
            log.info("[MACHINE] mode %s", mode)
        else:
            self.lbl_status.config(text="Mode can not be changed while a start / stop sequence is running.", fg=ui.WARN)
        self._refresh()

    def _toggle(self, name):
        self.machine.manual_switch(name, not self.machine.target[name])
        self.machine.tick()
        self._refresh()

    def _sim_fault(self, name, var):
        self.io.faults[name] = "simulated fault" if var.get() else ""

    def _all_off(self):
        self.machine.all_off()
        self._refresh()

    # ------------------------------------------------------------------ cycle
    def _poll(self):
        try:
            running = self.app.shared_state.phase == "RUNNING"
            if running != self._was_running:                  # START / STOP of the grading changed: follow it, never lead it
                (self.machine.grading_started if running else self.machine.grading_stopped)()
                self._was_running = running
            self.machine.tick()
            self._refresh()
        except Exception:
            log.exception("[MACHINE] card cycle failed")
        self.after(POLL_MS, self._poll)

    def _refresh(self):
        m, colours = self.machine, {ms.ON: ui.GOOD, ms.STARTING: ui.WARN, ms.STOPPING: ui.WARN, ms.ERROR: ui.BAD, ms.OFF: ui.BORDER}
        for name, row in self.rows.items():
            state = m.state[name]
            row["lamp"].config(fg=colours[state])
            row["state"].config(text="RUNNING" if state == ms.ON else state, fg=ui.GOOD if state == ms.ON else (ui.BAD if state == ms.ERROR else ui.MUTED))
            row["err"].config(text=("DEVICE ERROR: " + m.message[name]) if m.message[name] else "")
            row["btn"].set_text("OFF" if m.target[name] else "ON")
            row["btn"].set_enabled(m.mode == ms.MANUAL)
        self.btn_auto.set_kind("primary" if m.mode == ms.AUTO else "outline")
        self.btn_manual.set_kind("primary" if m.mode == ms.MANUAL else "outline")
        mode_note = "AUTO: START starts the devices one by one, STOP stops them in reverse." if m.mode == ms.AUTO else "MANUAL: switch each device with its button; START / STOP does not touch them."
        stopped_at = m.status.startswith("Sequence stopped")
        self.lbl_status.config(text=f"{mode_note}\n{m.status}", fg=ui.BAD if stopped_at else ui.MUTED)
