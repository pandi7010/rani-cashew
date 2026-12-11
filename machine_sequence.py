"""Machine start / stop sequence: 2 conveyor motors and 3 feeders, MANUAL or AUTO (PLAN section 15).

Pure logic: no tkinter, no PLC, no grading code. The hardware is behind a `MachineIO` object with
    switch(device, on: bool)            send ON / OFF to one device
    read(device) -> (running, error)    its signals: "running" input and an error text ("" = no error)
Today only `FakeMachineIO` (a simulation) exists; the real PLC version comes with the owner's integration code and pins.

AUTO start (owner, 2026-12-11): a device is switched ON only when the one before it reports RUNNING (no fixed delay).
If one reports an ERROR the sequence stops there: the later devices stay OFF, the earlier ones stay ON.
AUTO stop: reverse order, each device when the one after it reports stopped. ALL SWITCH OFF: everything OFF at once.
"""
import logging
import time

log = logging.getLogger("machine")

DEVICES = ("Motor 1", "Motor 2", "Feeder 1", "Feeder 2", "Feeder 3")        # start order; stop is the reverse
MANUAL, AUTO = "MANUAL", "AUTO"
OFF, STARTING, ON, STOPPING, ERROR = "OFF", "STARTING", "ON", "STOPPING", "ERROR"


class FakeMachineIO:
    """Simulation for the UI and the tests: a device is running `run_s` after ON and stopped `stop_s` after OFF; `faults` injects errors."""

    def __init__(self, run_s=1.0, stop_s=0.5, clock=time.monotonic, devices=DEVICES):
        self.run_s, self.stop_s, self.clock = run_s, stop_s, clock
        self.faults = {d: "" for d in devices}              # device -> error text ("" = fine)
        self._want = {d: False for d in devices}
        self._since = {d: 0.0 for d in devices}
        self._running = {d: False for d in devices}
        self.writes = []                                    # (device, on): what would have been sent to the PLC

    def switch(self, device, on):
        self.writes.append((device, bool(on)))
        if self._want[device] != bool(on):
            self._want[device], self._since[device] = bool(on), self.clock()

    def read(self, device):
        waited = self.clock() - self._since[device]
        if self._want[device]:
            self._running[device] = waited >= self.run_s and not self.faults[device]
        elif waited >= self.stop_s:
            self._running[device] = False
        return self._running[device], self.faults[device]


class Machine:
    def __init__(self, io, devices=DEVICES, mode=MANUAL):
        self.io, self.order, self.mode = io, tuple(devices), mode
        self.target = {d: False for d in self.order}        # what we asked for
        self.state = {d: OFF for d in self.order}
        self.message = {d: "" for d in self.order}          # per-device error text
        self.sequence = None                                # None | "start" | "stop"
        self.status = "Machine stopped."

    # ------------------------------------------------------------------ commands
    def set_mode(self, mode):
        if mode not in (MANUAL, AUTO) or self.sequence:
            return False
        self.mode = mode
        return True

    def grading_started(self):
        """START pressed (grading RUNNING): in AUTO the devices start one by one."""
        if self.mode == AUTO:
            self.sequence, self.status = "start", "Starting: " + self.order[0] + " ..."
            log.info("[MACHINE] AUTO start sequence")

    def grading_stopped(self):
        """STOP pressed: in AUTO the devices stop in the reverse order."""
        if self.mode == AUTO:
            self.sequence, self.status = "stop", "Stopping in reverse order ..."
            log.info("[MACHINE] AUTO stop sequence (reverse)")

    def manual_switch(self, device, on):
        """MANUAL mode: one device alone. Returns False when it is not allowed."""
        if self.mode != MANUAL or device not in self.target:
            return False
        self._set_target(device, bool(on))
        return True

    def all_off(self):
        """ALL SWITCH OFF: every device OFF at once (the owner uses it while a fault is being repaired)."""
        self.sequence = None
        for d in self.order:
            self._set_target(d, False)
        self.status = "ALL SWITCHED OFF."
        log.warning("[MACHINE] ALL SWITCH OFF")

    # ------------------------------------------------------------------ cycle (call a few times per second)
    def tick(self):
        for d in self.order:
            self._refresh(d)
        if self.sequence == "start":
            self._start_step()
        elif self.sequence == "stop":
            self._stop_step()

    def _set_target(self, device, on):
        self.target[device] = on
        try:
            self.io.switch(device, on)
        except Exception as exc:
            log.exception("[MACHINE] switch %s failed", device)
            self.state[device], self.message[device] = ERROR, f"switch failed: {exc}"

    def _refresh(self, d):
        try:
            running, error = self.io.read(d)
        except Exception as exc:
            running, error = False, f"signal not readable: {exc}"
        if self.target[d]:
            new = ERROR if error else (ON if running else STARTING)
            self.message[d] = error
        else:
            new = STOPPING if running else OFF
            self.message[d] = error if (error and running) else ""
        if new != self.state[d]:
            log.info("[MACHINE] %s: %s -> %s %s", d, self.state[d], new, self.message[d])
        self.state[d] = new

    def _start_step(self):
        for d in self.order:
            if not self.target[d]:
                self._set_target(d, True)
                self.status = f"Starting {d}: waiting for its RUNNING signal ..."
                return
            if self.state[d] == ON:
                continue
            if self.state[d] == ERROR:
                self.sequence = None
                self.status = f"Sequence stopped at {d}: {self.message[d] or 'device error'}. Devices before it stay ON."
                log.warning("[MACHINE] %s", self.status)
            else:
                self.status = f"Starting {d}: waiting for its RUNNING signal ..."
            return
        self.sequence, self.status = None, "All devices running."
        log.info("[MACHINE] all running")

    def _stop_step(self):
        for d in reversed(self.order):
            if self.target[d]:
                self._set_target(d, False)
            if self.state[d] != OFF or self.target[d]:
                self.status = f"Stopping {d}: waiting for it to stop ..."
                return
        self.sequence, self.status = None, "All devices stopped."
        log.info("[MACHINE] all stopped")
