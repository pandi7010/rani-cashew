"""MACHINE OUTPUTS (temporary): 2 motors + 3 feeders on PLC coils that are normally ejectors.

Owner, 2026-12-15: for the time being some ejector coils (default M117, M118, M119, M137, M138) drive
motors and feeders; later they go back to ejectors. While this is ENABLED those coils are reserved: relay_output refuses to pulse
them and the image engine leaves them out of its frames (see `RelayOutput.reserved_addresses`). Switching it off gives them back.

  * A device switch is a LATCH: the coil is written ON and stays ON (written ON again every `keepalive_s`, like the vendor tool does
    for manual relays) until it is switched OFF.
  * SYSTEM ON: Motor 1, Motor 2 `motor_gap_s` (10 s) later, Feeder 1 `motor_to_feeder_s` (10 s) after Motor 2, Feeder 2 and Feeder 3 each
    `feeder_gap_s` (5 s) after the one before. SYSTEM STOP (the grading STOP): reverse order Feeder 3, 2, 1, Motor 2, Motor 1, `stop_gap_s`
    apart. SYSTEM OFF / ALL SWITCH OFF: everything OFF at once. Timings are the owner's (`machine_outputs.json`).
  * Only this module writes these coils. Never the ejector path, never `innovance_plc.py` changes.
  * Every switch is logged in logs/manual_fire_*.csv.
Device -> M address default M140-M144 (owner's first mapping), editable in the card. The PLC ladder auto-resets M100-M139, so a coil in that range
needs a rewrite every `keepalive_s` and its LED blinks (REPORT 52); M140+ is written ONCE, stays ON, and is only read back every few seconds.
"""
import json
import logging
import os
import threading
import time

import app_paths

log = logging.getLogger("machine")

CONFIG_PATH = app_paths.BASE_DIR / "machine_outputs.json"
DEVICES = ("Motor 1", "Motor 2", "Feeder 1", "Feeder 2", "Feeder 3")
DEFAULT_ADDRESSES = {"Motor 1": 140, "Motor 2": 141, "Feeder 1": 142, "Feeder 2": 143, "Feeder 3": 144}     # owner's first mapping; outside the ladder reset range
DEFAULT_CONFIG = {"enabled": False, "addresses": DEFAULT_ADDRESSES, "motor_gap_s": 10.0, "motor_to_feeder_s": 10.0, "feeder_gap_s": 5.0,
                  "stop_gap_s": 5.0, "keepalive_s": 0.12}
LADDER_RESET_MAX = 139      # the PLC ladder auto-resets M100-M139 (ejector pulse timer): a coil there needs a rewrite and blinks. M140+ holds with one write.
VERIFY_S = 5.0              # a held coil outside that range is only READ this often; if it reads OFF while it should be ON it is written again
# Coils a device may be given: M100-M147 (the 48 coils of the PLC configuration). The owner changes them in the UI.
ADDRESS_MIN, ADDRESS_MAX = 100, 147


def load_config(path=CONFIG_PATH):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        data = json.loads(open(path, encoding="utf-8").read())
        for key in ("enabled", "motor_gap_s", "motor_to_feeder_s", "feeder_gap_s", "stop_gap_s", "keepalive_s"):
            if key in data:
                cfg[key] = data[key]
        cfg["addresses"].update({d: int(a) for d, a in data.get("addresses", {}).items() if d in DEVICES})
    except FileNotFoundError:
        pass                                              # first start: the defaults
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        log.warning("[MACHINE] %s could not be read (%s): the DEFAULT addresses are used", path, exc)
    cfg["enabled"] = bool(cfg["enabled"])
    return cfg


def address_problems(addresses):
    out, seen = [], {}
    for device in DEVICES:
        a = addresses.get(device)
        if not isinstance(a, int) or isinstance(a, bool):
            out.append(f"{device}: '{a}' is not an address")
            continue
        if not ADDRESS_MIN <= a <= ADDRESS_MAX:
            out.append(f"{device}: M{a} is outside M{ADDRESS_MIN}-M{ADDRESS_MAX}")
        seen.setdefault(a, []).append(device)
    out += [f"M{a} is given to {' and '.join(d)}" for a, d in seen.items() if len(d) > 1]
    return out


def schedule(cfg):
    """[(seconds after START, device)]: Motor 1, Motor 2 `motor_gap_s` later, Feeder 1 `motor_to_feeder_s` after Motor 2, then `feeder_gap_s` each."""
    m2 = float(cfg["motor_gap_s"])
    f1 = m2 + float(cfg["motor_to_feeder_s"])
    gap = float(cfg["feeder_gap_s"])
    return [(0.0, "Motor 1"), (m2, "Motor 2"), (f1, "Feeder 1"), (f1 + gap, "Feeder 2"), (f1 + 2 * gap, "Feeder 3")]


def stop_schedule(cfg):
    """[(seconds after STOP, device)] in reverse order: Feeder 3 first, Motor 1 last, `stop_gap_s` between them."""
    gap = float(cfg["stop_gap_s"])
    return [(i * gap, device) for i, device in enumerate(reversed(DEVICES))]


class MachineOutputs:
    def __init__(self, plc, relay_output, path=None, clock=time.monotonic, start_thread=True):
        path = path or CONFIG_PATH                       # looked up now, so a test can point it elsewhere
        self._plc, self._out, self.path, self._clock = plc, relay_output, path, clock
        self.cfg = load_config(path)
        log.info("[MACHINE] settings %s: enabled %s, addresses %s", path, self.cfg["enabled"], self.cfg["addresses"])
        self._lock = threading.RLock()
        self.on = {d: False for d in DEVICES}            # what the grader last commanded (the PLC is read back by the UI)
        self._plan = []                                  # [(due time, device)] of a running SYSTEM ON
        self._t0 = None
        self._last_keep = 0.0
        self._last_verify = 0.0
        self.error = ""
        self._stop = threading.Event()
        self._apply_reservation()
        self._thread = None
        if start_thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="MachineOutputs")
            self._thread.start()

    # ------------------------------------------------------------------ settings
    @property
    def enabled(self):
        return self.cfg["enabled"]

    def address(self, device):
        return int(self.cfg["addresses"][device])

    def _apply_reservation(self):
        """Tell the ejector engine which coils it must never touch."""
        self._out.reserved_addresses = {self.address(d) for d in DEVICES} if self.enabled else set()

    def _save(self):
        try:
            tmp = str(self.path) + ".tmp"                  # written whole, then renamed: a power cut never leaves a half file
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(self.cfg, indent=2))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            log.info("[MACHINE] settings saved to %s: enabled %s, addresses %s", self.path, self.cfg["enabled"], self.cfg["addresses"])
        except OSError:
            log.warning("Could not save machine_outputs.json")

    def set_enabled(self, enabled):
        """Returns "" when done, else the reason. Everything is switched OFF at the change-over, and the ejector engine must be idle."""
        enabled = bool(enabled)
        if enabled == self.enabled:
            return ""
        if self._out.busy():
            return "Ejector pulses are still running: wait a moment."
        problems = address_problems(self.cfg["addresses"])
        if enabled and problems:
            return "Addresses: " + "; ".join(problems)
        self.system_off()                                # known state at the change-over (old addresses first)
        self.cfg["enabled"] = enabled
        self._apply_reservation()
        if enabled:
            self.system_off()                            # the new coils start OFF
        self._save()
        self._log("MACHINE OUTPUTS " + ("ENABLED" if enabled else "DISABLED"), "", "SENT", "")
        return ""

    def set_addresses(self, addresses):
        """Only while disabled. Returns "" or the reason."""
        if self.enabled:
            return "Switch MACHINE OUTPUTS off first."
        merged = dict(self.cfg["addresses"])
        merged.update(addresses)
        problems = address_problems(merged)
        if problems:
            return "; ".join(problems)
        self.cfg["addresses"] = merged
        self._save()
        return ""

    # ------------------------------------------------------------------ PLC access (the only writes of this module)
    def is_connected(self):
        return self._connected()

    def _connected(self):
        try:
            return bool(self._plc.is_connected())
        except Exception:
            return False

    def _write(self, device, state):
        address = self.address(device)
        try:
            driver = self._plc.driver
            if "Coil" in str(getattr(self._plc, "register_type", "Coil")):
                return bool(driver.write_coil(address, bool(state)))
            return bool(driver.write_register(address, 1 if state else 0))
        except Exception:
            log.exception("[MACHINE] write of %s (M%s) failed", device, address)
            return False

    def read(self, device):
        """State of the coil in the PLC: True / False, or None when it cannot be read."""
        try:
            driver, address = self._plc.driver, self.address(device)
            if "Coil" in str(getattr(self._plc, "register_type", "Coil")):
                values = driver.read_coils(address, 1)
            else:
                values = driver.read_registers(address, 1)
            return None if not values else bool(values[0])
        except Exception:
            return None

    def _log(self, action, device, result, error):
        relay = ""
        if device:
            relay = f"{device} (M{self.address(device)})"
        try:
            self._out.log_manual(action, relay, "", result, error)
        except Exception:
            log.exception("[MACHINE] log failed")

    # ------------------------------------------------------------------ commands
    def switch(self, device, on, source="manual"):
        """Latch one device ON or OFF. Returns "" when done, else the reason."""
        if not self.enabled:
            return "MACHINE OUTPUTS is switched off (the coils are ejectors)."
        if device not in DEVICES:
            return "unknown device"
        if not self._connected():
            self.error = "PLC not connected"
            self._log(f"MACHINE {device} {'ON' if on else 'OFF'}", device, "PLC_OFFLINE", self.error)
            return self.error
        ok = self._write(device, on)
        with self._lock:
            if ok:
                self.on[device] = bool(on)
                self.error = ""
            else:
                self.error = f"write failed for {device}"
        self._log(f"MACHINE {device} {'ON' if on else 'OFF'} ({source})", device, "SENT" if ok else "WRITE_FAIL", "" if ok else self.error)
        return "" if ok else self.error

    def system_on(self):
        """Start the timed sequence. Returns "" or the reason."""
        if not self.enabled:
            return "MACHINE OUTPUTS is switched off."
        if not self._connected():
            return "PLC not connected"
        with self._lock:
            now = self._clock()
            self._t0 = now
            self._plan = [(now + after, device, True) for after, device in schedule(self.cfg)]
        self._log("MACHINE SYSTEM ON started", "", "SENT", "")
        self.step()
        return ""

    def system_stop(self):
        """STOP of the grading: switch OFF in reverse order (Feeder 3, 2, 1, Motor 2, Motor 1), `stop_gap_s` apart. Returns "" or the reason."""
        if not self.enabled:
            return "MACHINE OUTPUTS is switched off."
        if not self._connected():
            return "PLC not connected"
        with self._lock:
            now = self._clock()
            self._plan = [(now + after, device, False) for after, device in stop_schedule(self.cfg)]
        self._log("MACHINE SYSTEM STOP (reverse order) started", "", "SENT", "")
        self.step()
        return ""

    def system_off(self):
        """Cancel the sequence and switch every device OFF at once (all five are written, even if one fails)."""
        with self._lock:
            self._plan, self._t0 = [], None
        if not self.enabled and not any(self.on.values()):
            return ""
        bad = [d for d in DEVICES if self.switch_force_off(d)]
        self._log("MACHINE SYSTEM OFF", "", "SENT" if not bad else "WRITE_FAIL", ", ".join(bad))
        return "" if not bad else "OFF failed for " + ", ".join(bad)

    def switch_force_off(self, device):
        """Write OFF whatever the enabled flag says (used at the change-over and at exit). Returns True when it FAILED."""
        if not self._connected():
            return True
        ok = self._write(device, False)
        with self._lock:
            if ok:
                self.on[device] = False
        return not ok

    def sequence_status(self):
        """(running, text) for the card."""
        with self._lock:
            plan = list(self._plan)
        if not plan:
            return False, ""
        left = max(0.0, plan[0][0] - self._clock())
        return True, f"{'SYSTEM ON' if plan[0][2] else 'SYSTEM STOP'}: next {plan[0][1]} {'ON' if plan[0][2] else 'OFF'} in {left:.0f} s"

    # ------------------------------------------------------------------ cycle
    def step(self):
        """Switch the devices that are due; keep the ON coils ON. Called by the thread (10 times a second) or by a test."""
        now = self._clock()
        due = []
        with self._lock:
            while self._plan and self._plan[0][0] <= now:
                due.append(self._plan.pop(0)[1:])
            if not self._plan:
                self._t0 = None
        for device, want in due:
            reason = self.switch(device, want, source="system on" if want else "system stop")
            if reason and not want:                       # a failed OFF never stops the stop sequence: the others are still switched off
                log.warning("[MACHINE] SYSTEM STOP: %s not switched OFF: %s", device, reason)
            elif reason:                                  # a failed ON step stops the start sequence: later devices stay OFF
                with self._lock:
                    self._plan = []
                log.warning("[MACHINE] SYSTEM ON stopped at %s: %s", device, reason)
                return
        if self.enabled and now - self._last_keep >= float(self.cfg["keepalive_s"]):
            self._last_keep = now
            for device in DEVICES:
                if self.on[device] and self.address(device) <= LADDER_RESET_MAX and self._connected():
                    self._write(device, True)              # only coils the ladder resets; the others are never rewritten (steady LED)
        if self.enabled and now - self._last_verify >= VERIFY_S:
            self._last_verify = now
            for device in DEVICES:
                if self.on[device] and self.address(device) > LADDER_RESET_MAX and self._connected() and self.read(device) is False:
                    log.warning("[MACHINE] %s (M%s) read OFF while it should be ON: written ON again", device, self.address(device))
                    self._write(device, True)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("[MACHINE] cycle failed")
            time.sleep(0.1)

    def stop(self):
        """Exit: the devices are switched OFF (as the ejector engine does ALL-OFF) and the thread ends."""
        self._stop.set()
        try:
            with self._lock:
                self._plan = []
            if self.enabled and any(self.on.values()):
                for device in DEVICES:
                    self.switch_force_off(device)
        except Exception:
            log.exception("[MACHINE] OFF at exit failed")
