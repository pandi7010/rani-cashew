"""Coil-image ejector output: the timing path never waits for Modbus.   (config: relay_engine = "image", the default)

relay_output.RelayOutput (relay_engine = "legacy") writes every coil itself: ON, then ON again every 50 ms, then OFF, one blocking
Modbus request each, in the same thread that starts the next pulse, and fire() even asks the driver (driver.lock) whether the PLC is
connected, a lock that a running write holds until its reply comes. Several pulses at once mean a queue of blocking writes.

Here the work is split in two, and they only meet through a small shared state (`_lock`, never held while talking to the PLC):

  PULSE ENGINE (step(), every 2 ms)   pulses wait in a heap ordered by DUE TIME. When one is due the engine sets its bit in the
                                      COIL IMAGE (a dict relay -> bool) and later clears it. It never does any I/O.
  SENDER (send_step(), own thread)    "latest state wins": when the image differs from what was sent last, ONE FC15 (Write Multiple
                                      Coils) carries the whole image (one frame per contiguous run of ejector addresses, normally one).
                                      No queue: a write that is in flight is simply followed by one more with the newest image.
                                      While any valve is ON the image is sent again every `keepalive_s` (50 ms, the same rate as the
                                      old per-relay refresh, but ONE frame whatever the number of open valves).

Pulse length: the pulse ends `pulse_s` after the FC15 that carried its ON was SENT (not after it entered the image), and the engine
never clears a bit whose ON has not been sent, so a pulse is neither lost nor shortened when the sender is busy.
Two pulses on one ejector that overlap are one longer pulse (both are reported, neither is dropped).

Link errors (timeout, refused, not connected), all handled in the sender: the link is marked down, every pulse that is ON or waiting
for its OFF is DROPPED (not fired late), pulses that fall due while the link is down are DROPPED too, the connection is re-opened and
the first frame after it is ALL-OFF (all ejector coils 0). Only pulses that fall due afterwards fire. ALL-OFF is also sent at start,
on STOP (the image is cleared at once), and at exit. If the PLC refuses FC15 (exception 1, illegal function) the sender falls back to
single coil writes of the CHANGED bits (still only in the sender thread) and logs it.

Only ejector addresses of relays 1-40 are ever written, in runs of consecutive addresses; M140 (conveyor) and M141 (feeder) are never
inside a run (an ejector mapped to them is refused in relay_output._refusal).
"""
import heapq
import itertools
import logging
import threading
import time
from collections import deque

import relay_output as ro
from relay_output import RelayOutput, FIRST_EJECTOR, LAST_EJECTOR

log = logging.getLogger("relay")

KEEPALIVE_S = 0.05          # the image is sent again this often while any valve is ON (config relay_keepalive_ms)
RECONNECT_EVERY_S = 0.5     # a lost link is re-opened at most this often
LINK_WATCH_S = 0.5          # idle: the connection is checked this often


class ImageRelayOutput(RelayOutput):
    ENGINE = "image"

    def __init__(self, plc, is_running=None, clock=time.time, start_thread=True, mono=time.monotonic, keepalive_s=KEEPALIVE_S):
        """clock: wall clock (event times shown to the owner). mono: monotonic clock for everything that is scheduled or measured.
        start_thread=False: the tests call step() and send_step() themselves."""
        super().__init__(plc, is_running=is_running, clock=clock, start_thread=False)
        self._mono = mono
        self.keepalive_s = max(0.02, float(keepalive_s))
        self._image = {r: False for r in range(FIRST_EJECTOR, LAST_EJECTOR + 1)}
        self._version = 0               # +1 at every change of the image
        self._sent_version = 0          # newest version a successful FC15 carried
        self._last_send_start = -1e9
        self._last_link_check = -1e9
        self._last_reconnect_try = -1e9
        self._link_ok = False           # cached; read by fire() without any I/O. Set by the sender only.
        self._need_all_off = True       # first frame after (re)connect: all ejector coils OFF
        self._was_up = False
        self._reopen_needed = False     # the last write failed: close and open the connection again before the next try
        self._all_off_done = threading.Event()
        self._off_waiting = []          # finished pulses whose OFF is in the image but not yet confirmed
        self._fc15_ok = True            # False after the PLC refused FC15: single coil writes of the changed bits
        self._last_sent = None          # bits of the last frame (for the FC05 fallback)
        self._sends = deque(maxlen=4000)
        self.send_count = self.send_errors = self.reconnects = self.dropped_total = 0
        self.not_sent[ro.DROPPED] = 0
        self._wake = threading.Event()
        self._sender = None
        if start_thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="RelayEngine")
            self._thread.start()
            self._sender = threading.Thread(target=self._run_sender, daemon=True, name="RelaySender")
            self._sender.start()

    # ------------------------------------------------------------------ status (no I/O)
    def is_connected(self) -> bool:
        return self._link_ok

    def writes_last_second(self, now=None):
        now = self._mono() if now is None else now
        return sum(1 for t in list(self._sends) if now - 1.0 <= t <= now)

    def stats(self):
        return {"engine": self.ENGINE, "sends": self.send_count, "errors": self.send_errors, "reconnects": self.reconnects,
                "dropped": self.dropped_total, "fc15": self._fc15_ok, "writes_per_s": self.writes_last_second()}

    # ------------------------------------------------------------------ scheduling (fire path: no I/O, no driver lock)
    def _schedule(self, relay, delay_ms, pulse_ms, source, manual, action, on_done, meta=None):
        refusal = self._refusal(relay)
        if ro.is_ejector(relay):
            with self._lock:
                self.wanted[relay] += 1
        if refusal:
            self._record(relay, delay_ms, pulse_ms, refusal[0], source, refusal[1])
            if manual:
                self.log_manual(action, relay, pulse_ms, refusal[0], refusal[1])
            if on_done:
                on_done(relay, refusal[0], refusal[1])
            if meta is not None:
                self._report_timing({"relay": relay, "pulse_ms": pulse_ms, "delay_ms": max(0.0, float(delay_ms)), "meta": meta}, refusal[0], refusal[1])
            return refusal[0]
        pulse = {"relay": relay, "delay_ms": max(0.0, float(delay_ms)), "pulse_s": max(0.005, float(pulse_ms) / 1000.0), "pulse_ms": pulse_ms,
                 "source": source, "manual": manual, "action": action, "on_done": on_done, "ok": True, "error": "", "meta": meta}
        due = self._mono() + pulse["delay_ms"] / 1000.0
        pulse["due_mono"] = due
        with self._lock:
            pulse["pending"] = len(self._queue)
            heapq.heappush(self._queue, (due, next(self._count), pulse))        # ordered by DUE TIME, never by arrival
        return ro.SCHEDULED

    def busy(self) -> bool:
        with self._lock:
            return bool(self._queue or self._active or self._off_waiting)

    # ------------------------------------------------------------------ pulse engine (never does I/O)
    @staticmethod
    def _chain(pulse):
        return [pulse] + list(pulse.get("also", []))

    def _t_off(self, pulse):
        """When the valve of this (merged) pulse must close, or None while an ON has not been sent yet."""
        end = None
        for p in self._chain(pulse):
            on = p.get("on_eff")
            if on is None:
                return None
            end = max(end or 0.0, on + p["pulse_s"])
        return end

    def step(self):
        """Start the pulses that are due (set their bit in the image) and clear the bits of finished ones. Instant."""
        now = self._mono()
        with self._lock:
            due = []
            while self._queue and self._queue[0][0] <= now:
                due.append(heapq.heappop(self._queue)[2])
        woke = False
        for pulse in due:
            if not pulse["manual"] and not self.is_running():          # STOP came while it was waiting
                self._record(pulse["relay"], pulse["delay_ms"], pulse["pulse_ms"], ro.CANCELLED, pulse["source"])
                self._report_timing(pulse, ro.CANCELLED)
                continue
            if not self._link_ok:                                       # never fired late after an outage
                self._drop(pulse, "PLC link down: the pulse time had passed, not fired late")
                continue
            woke |= self._start(pulse, now)
        with self._lock:
            for relay in [r for r, p in self._active.items() if (self._t_off(p) or 1e18) <= now]:
                pulse = self._active.pop(relay)
                self._image[relay] = False
                self._version += 1
                pulse["off_version"], pulse["image_off_at"] = self._version, now
                self._off_waiting.append(pulse)
                woke = True
        if woke:
            self._wake.set()

    def _start(self, pulse, now):
        """The pulse is due: its ON goes into the image (or joins the pulse that is already ON on this ejector). True = image changed."""
        relay = pulse["relay"]
        with self._lock:
            running = self._active.get(relay)
            pulse["image_at"] = now
            if running is not None:                                     # overlap: one longer pulse, both reported
                pulse["merged"] = True
                pulse["also"] = [running] + list(running.pop("also", []))
                pulse["on_version"] = running["on_version"]
                if running.get("on_eff") is not None:                   # the valve is open already
                    pulse["on_eff"], pulse["on_start"] = now, now
                self._active[relay] = pulse
                return False
            self._image[relay] = True
            self._version += 1
            pulse["on_version"], pulse["on_eff"] = self._version, None
            self._active[relay] = pulse
            return True

    # ------------------------------------------------------------------ sender (the only code that talks to the PLC)
    def _runs(self, bits):
        """[(first address, [states])] of consecutive ejector coil addresses, from the mapping."""
        by_address = {}
        for relay, state in bits.items():
            address = self.address_of(relay)
            if address is not None and address not in self.reserved_addresses:      # lent to machine_outputs.py: never in a frame
                by_address[address] = by_address.get(address, False) or bool(state)
        runs = []
        for address in sorted(by_address):
            if runs and address == runs[-1][0] + len(runs[-1][1]):
                runs[-1][1].append(by_address[address])
            else:
                runs.append((address, [by_address[address]]))
        return runs

    def _write_frames(self, bits):
        """Send `bits` to the PLC: one FC15 (or FC16 for holding registers) per run. True when the PLC acknowledged all of them."""
        plc = self._plc
        driver = getattr(plc, "driver", None)
        coil = "Coil" in str(getattr(plc, "register_type", "Coil"))
        try:
            if driver is not None and self._fc15_ok:
                for start, states in self._runs(bits):
                    done = driver.write_coils(start, states) if coil else driver.write_registers(start, [1 if x else 0 for x in states])
                    if not done:
                        client = getattr(driver, "client", None)
                        if coil and getattr(client, "last_except", 0) == 1 and self._plc_connected():       # illegal function
                            self._fc15_ok = False
                            log.warning("[PLC] The PLC refused FC15 (Write Multiple Coils): single coil writes of the changed bits are used from now on.")
                            return self._write_frames(bits)
                        return False
                return True
            changed = [r for r in bits if self.address_of(r) not in self.reserved_addresses and self._last_sent is None or self._last_sent.get(r) != bits[r] or bits[r]]
            return all(plc._write_relay(r, bits[r]) for r in changed)          # fallback: only the sender thread, only changed / ON bits
        except Exception:
            log.exception("PLC write failed")
            return False

    def _plc_connected(self):
        try:
            return bool(self._plc.is_connected())
        except Exception:
            return False

    def send_step(self):
        """One round of the sender. Returns True when a frame was written. Blocks only here, in the sender thread."""
        now = self._mono()
        if not self._link_ok or self._need_all_off:
            return self._link_up(now)
        with self._lock:
            version, bits = self._version, dict(self._image)
        dirty = version != self._sent_version
        keep = any(bits.values()) and now - self._last_send_start >= self.keepalive_s
        if not (dirty or keep):
            if now - self._last_link_check >= LINK_WATCH_S:
                self._last_link_check = now
                if not self._plc_connected():
                    self._link_lost("connection closed")
            return False
        t0 = self._mono()
        ok = self._write_frames(bits)
        t1 = self._mono()
        self._after_send(ok, version, bits, t0, t1)
        return True

    def _after_send(self, ok, version, bits, t0, t1):
        finished = []
        with self._lock:
            self.send_count += 1
            self._sends.append(t0)
            self._last_send_start = t0
            if not ok:
                self.send_errors += 1
            else:
                self._sent_version = max(self._sent_version, version)
                self._last_sent = bits
                per_s = self.writes_last_second(t0)
                for pulse in self._active.values():
                    for p in self._chain(pulse):
                        p["refresh_max_ms"] = max(p.get("refresh_max_ms") or 0.0, (t1 - t0) * 1000.0)
                        if p.get("on_eff") is None and p.get("on_version", 1 << 60) <= version:
                            p["on_eff"] = max(t0, p.get("image_at", t0))
                            p["on_start"], p["sent_end"], p["on_write_ms"], p["writes_per_s"] = t0, t1, (t1 - t0) * 1000.0, per_s
                for pulse in list(self._off_waiting):
                    if pulse["off_version"] <= version:
                        self._off_waiting.remove(pulse)
                        finished.append((pulse, t0, t1))
        if not ok:
            self._link_lost("write failed or timed out")
            return
        for pulse, a, b in finished:
            for p in self._chain(pulse):
                p["off_start"], p["off_write_ms"] = a, (b - a) * 1000.0
                self._finish_pulse(p, b)

    def _finish_pulse(self, p, off_reply):
        due, image_at = p.get("due_mono"), p.get("image_at")
        on, sent_end = p.get("on_start"), p.get("sent_end")
        ms = lambda t: None if t is None else t * 1000.0
        p["extra"] = {"engine": self.ENGINE, "image_on_ms": ms(image_at), "reply_on_ms": ms(sent_end), "image_off_ms": ms(p.get("image_off_at")),
                      "reply_off_ms": ms(off_reply), "engine_late_ms": None if (due is None or image_at is None) else (image_at - due) * 1000.0,
                      "sender_wait_ms": None if (on is None or image_at is None) else (on - image_at) * 1000.0,
                      "writes_per_s": p.get("writes_per_s"), "reconnects": self.reconnects, "dropped_total": self.dropped_total}
        self._finish(p, True, "")

    # ------------------------------------------------------------------ link loss and (re)connect
    def _drop(self, pulse, reason):
        """The pulse will not be fired (link lost, time passed): counted, logged, reported."""
        self.dropped_total += 1
        pulse["extra"] = {"engine": self.ENGINE, "reconnects": self.reconnects, "dropped_total": self.dropped_total,
                          "image_on_ms": None if pulse.get("image_at") is None else pulse["image_at"] * 1000.0}
        self._record(pulse["relay"], pulse["delay_ms"], pulse["pulse_ms"], ro.DROPPED, pulse["source"], reason)
        self._report_timing(pulse, ro.DROPPED, reason)
        if pulse.get("manual"):
            self.log_manual(pulse.get("action", ""), pulse["relay"], pulse["pulse_ms"], ro.DROPPED, reason)
        if pulse.get("on_done"):
            try:
                pulse["on_done"](pulse["relay"], ro.DROPPED, reason)
            except Exception:
                log.exception("on_done of a pulse failed")

    def _link_lost(self, reason):
        """Sender thread. Everything that is ON or waiting for its OFF is dropped (never fired late); ALL-OFF goes first after the reconnect."""
        with self._lock:
            if not self._link_ok and self._need_all_off:
                return
            self._link_ok, self._need_all_off = False, True
            self._reopen_needed = True
            self._all_off_done.clear()
            victims = []
            for pulse in list(self._active.values()):
                victims += self._chain(pulse)
            for pulse in self._off_waiting:
                victims += self._chain(pulse)
            self._active.clear()
            self._off_waiting = []
            for relay in self._image:
                self._image[relay] = False
            self._version += 1
            self._last_sent = None
        log.warning("[PLC] Link lost (%s): %d pulse(s) dropped, not fired late. ALL-OFF is sent first after the reconnect.", reason, len(victims))
        for pulse in victims:
            self._drop(pulse, f"PLC link lost ({reason})")

    def _reopen(self):
        """Close and open the Modbus connection again (a timed-out socket can still look open). Sender thread only."""
        driver = getattr(self._plc, "driver", None)
        if driver is not None and hasattr(driver, "connect"):
            try:
                driver.disconnect()
                driver.connect()
            except Exception:
                log.debug("PLC reconnect attempt failed", exc_info=True)

    def _link_up(self, now):
        """Sender thread: (re)open the connection if the link is down, then send ALL-OFF. Only after that does the engine start pulses."""
        was_down = not self._link_ok
        if was_down and now - self._last_reconnect_try < RECONNECT_EVERY_S:
            return False
        if was_down:
            self._last_reconnect_try = now
            if self._reopen_needed or not self._plc_connected():
                self._reopen()
                self._reopen_needed = False
            if not self._plc_connected():
                return False
        with self._lock:
            version = self._version
        t0 = self._mono()
        ok = self._write_frames({r: False for r in self._image})
        t1 = self._mono()
        with self._lock:
            self._sends.append(t0)
            self.send_count += 1
            self._last_send_start = t0
            if not ok:
                self.send_errors += 1
            else:
                self._link_ok, self._need_all_off = True, False
                self._sent_version = max(self._sent_version, version)
                self._last_sent = {r: False for r in self._image}
                if was_down and self._was_up:
                    self.reconnects += 1
        if not ok:
            self._reopen_needed = True
            if not was_down:
                self._link_lost("ALL-OFF write failed")
            return True
        if was_down:
            log.info("[PLC] %s: ALL-OFF sent in %.1f ms.", "Link back" if self._was_up else "Connected", (t1 - t0) * 1000.0)
        self._was_up = True
        self._all_off_done.set()
        return True

    def _run_sender(self):
        while not self._stop.is_set():
            try:
                busy = self.send_step()
            except Exception:
                log.exception("Relay sender step failed")
                busy = False
            if not busy:
                self._wake.wait(timeout=min(self.keepalive_s, 0.02))
                self._wake.clear()

    # ------------------------------------------------------------------ STOP, all off, exit
    def cancel_pending(self, switch_off=True):
        """STOP: forget every waiting pulse and clear every bit at once; the sender then sends the empty image. Returns the number cancelled."""
        with self._lock:
            waiting, self._queue = [p for _, _, p in self._queue], []
            active = []
            for pulse in list(self._active.values()):
                active += self._chain(pulse)
            self._active.clear()
            if switch_off and any(self._image.values()):
                for relay in self._image:
                    self._image[relay] = False
                self._version += 1
        for pulse in waiting + (active if switch_off else []):
            self._record(pulse["relay"], pulse["delay_ms"], pulse["pulse_ms"], ro.CANCELLED, pulse["source"])
            self._report_timing(pulse, ro.CANCELLED)
        self._wake.set()
        return len(waiting) + (len(active) if switch_off else 0)

    def all_ejectors_off(self, wait_s=1.0):
        """ALL RELAYS OFF NOW: cancels every pulse, and the sender writes the all-OFF frame. Returns (ejectors switched off, error text)."""
        self.cancel_pending(switch_off=True)
        self._all_off_done.clear()
        self._need_all_off = True
        self._wake.set()
        if wait_s and not self._all_off_done.wait(wait_s):
            self.log_manual("ALL RELAYS OFF", "1-40", "", ro.PLC_OFFLINE, "PLC did not confirm")
            return 0, "PLC not connected or no answer: ALL-OFF is sent as soon as the link is back"
        if not wait_s:
            return 0, ""
        log.warning("ALL RELAYS OFF: all ejector coils written OFF in one frame")
        self.log_manual("ALL RELAYS OFF", "1-40", "", ro.SENT, "")
        return LAST_EJECTOR - FIRST_EJECTOR + 1, ""

    def stop(self):
        """Exit: clear the image, send ALL-OFF (waits at most 0.5 s), stop the threads."""
        try:
            self.cancel_pending(switch_off=True)
            self._all_off_done.clear()
            self._need_all_off = True
            self._wake.set()
            if self._sender is not None:
                self._all_off_done.wait(0.5)
            elif self._plc_connected():
                self.send_step()
        except Exception:
            log.exception("ALL-OFF at exit failed")
        self._stop.set()
        self._wake.set()

    # ------------------------------------------------------------------ ejector check: pulse with read-back (blocking, STOPPED only)
    def _set_bit(self, relay, state):
        with self._lock:
            self._image[relay] = state
            self._version += 1
            version = self._version
        self._wake.set()
        return version

    def _wait_sent(self, version, timeout=1.0, sleep=time.sleep):
        end = self._mono() + timeout
        while self._mono() < end:
            if self._sent_version >= version:
                return True
            if not self._link_ok:
                return False
            sleep(0.002)
        return self._sent_version >= version

    def check_pulse(self, relay, pulse_ms, wait=time.sleep, action="EJECTOR CHECK"):
        """One checked pulse through the image: ON frame, read the coil back, keep it ON for the pulse, OFF frame, read it back.
        Returns (result, error text) like RelayOutput.check_pulse."""
        error = ""
        if self.is_running():
            result, error = ro.NOT_STOPPED, "machine is RUNNING"
        else:
            refusal = self._refusal(relay)
            if refusal:
                result, error = refusal
            else:
                result = ro.SENT
                try:
                    if not self._wait_sent(self._set_bit(relay, True)):
                        result, error = ro.WRITE_FAIL, "write ON failed"
                    else:
                        seen = self.read_back(relay)
                        if seen is not True:
                            result = ro.READBACK_FAIL
                            error = "no answer when reading the coil after ON" if seen is None else "coil reads OFF after ON was written"
                        left = pulse_ms / 1000.0
                        while left > 0:
                            part = min(ro.REFRESH_S, left)
                            wait(part)
                            left -= part
                finally:
                    if not self._wait_sent(self._set_bit(relay, False)):
                        result, error = ro.WRITE_FAIL, (error + "; " if error else "") + "write OFF failed"
                    else:
                        seen = self.read_back(relay)
                        if seen is not False and result == ro.SENT:
                            result = ro.READBACK_FAIL
                            error = "no answer when reading the coil after OFF" if seen is None else "coil still reads ON after OFF was written"
                if not self._link_ok:
                    result, error = ro.PLC_OFFLINE, "PLC connection lost during the pulse"
        if ro.is_ejector(relay):
            with self._lock:
                self.wanted[relay] += 1
        self._record(relay, 0, pulse_ms, result, f"manual: {action}", error)
        self.log_manual(action, relay, pulse_ms, result, error)
        return result, error
